import argparse
import asyncio
import json
import resource
import subprocess
import time
from decimal import Decimal
from pathlib import Path

CGROUP_DIR = Path("/sys/fs/cgroup")


def read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def read_kv(path: Path) -> dict[str, int]:
    data: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                data[parts[0]] = int(parts[1])
    except OSError:
        pass
    return data


def read_cgroup_snapshot() -> dict:
    mem_stat = read_kv(CGROUP_DIR / "memory.stat")
    cpu_stat = read_kv(CGROUP_DIR / "cpu.stat")

    def read_text(name: str) -> str | None:
        try:
            return (CGROUP_DIR / name).read_text(encoding="utf-8").strip()
        except OSError:
            return None

    return {
        "memory_current": read_int(CGROUP_DIR / "memory.current"),
        "memory_peak": read_int(CGROUP_DIR / "memory.peak"),
        "anon": mem_stat.get("anon"),
        "file": mem_stat.get("file"),
        "usage_usec": cpu_stat.get("usage_usec"),
        "nr_throttled": cpu_stat.get("nr_throttled"),
        "throttled_usec": cpu_stat.get("throttled_usec"),
        "memory_max": read_text("memory.max"),
        "cpu_max": read_text("cpu.max"),
    }


def mb(val: int | None) -> float | None:
    return round(val / (1024 * 1024), 2) if val is not None else None


def summarize_cgroup(
    label: str, before: dict, after: dict, wall_ms: int, exit_code: int
) -> dict:
    cpu_delta_usec = (
        after["usage_usec"] - before["usage_usec"]
        if before["usage_usec"] is not None and after["usage_usec"] is not None
        else None
    )
    cpu_pct = (
        round((cpu_delta_usec / (wall_ms * 1000)) * 100, 1)
        if cpu_delta_usec is not None and wall_ms > 0
        else None
    )
    nr_throttled = (
        after["nr_throttled"] - before["nr_throttled"]
        if before["nr_throttled"] is not None and after["nr_throttled"] is not None
        else None
    )
    throttled_ms = (
        round((after["throttled_usec"] - before["throttled_usec"]) / 1000, 2)
        if before["throttled_usec"] is not None and after["throttled_usec"] is not None
        else None
    )
    return {
        "label": label,
        "exit_code": exit_code,
        "wall_ms": wall_ms,
        "cpu_pct_of_1_core": cpu_pct,
        "cgroup_peak_mb": mb(after["memory_peak"]),
        "cgroup_end_mb": mb(after["memory_current"]),
        "cgroup_end_anon_mb": mb(after["anon"]),
        "cgroup_end_file_mb": mb(after["file"]),
        "nr_throttled": nr_throttled,
        "throttled_ms": throttled_ms,
        "memory_max": after["memory_max"],
        "cpu_max": after["cpu_max"],
    }


def cmd_cgroup_run(label: str, cmd: list[str]) -> None:
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise SystemExit("Pass a command after --")
    before = read_cgroup_snapshot()
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, check=False)
    wall_ms = int((time.perf_counter() - t0) * 1000)
    after = read_cgroup_snapshot()
    print(json.dumps(summarize_cgroup(label, before, after, wall_ms, proc.returncode), indent=2))


async def _run_sweep(concurrency: int, total_requests: int, target_keys: list[str]) -> dict:
    import httpx
    from src.db import connect
    from src.ingestion.fetch_apis import USER_AGENT

    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT source_key, url, timeout_sec
            FROM dim_source
            WHERE source_key = ANY(%s)
            ORDER BY source_key;
            """,
            (target_keys,),
        )
        sources = cur.fetchall()
    if not sources:
        raise SystemExit(f"No matching sources found for {target_keys}")

    plan = [sources[i % len(sources)] for i in range(total_requests)]
    sem = asyncio.Semaphore(concurrency)

    async def hit(client: httpx.AsyncClient, key: str, url: str, timeout_sec: int) -> tuple[str, int, int]:
        async with sem:
            t_req = time.perf_counter()
            try:
                resp = await client.get(url, timeout=timeout_sec)
                status = resp.status_code
            except httpx.RequestError:
                status = 0
            return (key, status, int((time.perf_counter() - t_req) * 1000))

    before = read_cgroup_snapshot()
    t0 = time.perf_counter()
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
        outcomes = await asyncio.gather(*(hit(client, k, u, t) for k, u, t in plan))
    wall_ms = int((time.perf_counter() - t0) * 1000)
    after = read_cgroup_snapshot()

    latencies = [ms for _, _, ms in outcomes]
    sum_ms = sum(latencies)
    statuses: dict[str, int] = {}
    for _, code, _ in outcomes:
        statuses[str(code)] = statuses.get(str(code), 0) + 1

    summary = summarize_cgroup(f"sweep_c{concurrency}_n{total_requests}", before, after, wall_ms, 0)
    summary.update(
        {
            "concurrency": concurrency,
            "total_requests": total_requests,
            "ok_200": statuses.get("200", 0),
            "statuses": statuses,
            "avg_req_ms": round(sum_ms / total_requests, 1),
            "sum_req_ms": sum_ms,
            "speedup_vs_serial_sum": round(sum_ms / wall_ms, 2) if wall_ms > 0 else None,
            "py_ru_maxrss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
        }
    )
    return summary


def cmd_exp3_bug() -> None:
    from src.db import connect
    from src.transform.load_dw import latest_file, load_source_rows, parse_nbp_gold

    raw_path = latest_file("nbp_gold", "*.json")
    if raw_path is None:
        raise SystemExit("No raw nbp_gold snapshot found. Run fetch_apis or pipeline first.")
    rows = parse_nbp_gold(raw_path)
    buggy_rows = [
        (d, code, atype, name, base, val * Decimal("10"))
        for d, code, atype, name, base, val in rows
    ]
    with connect() as conn:
        load_source_rows(conn, "nbp_gold", raw_path, buggy_rows)
    print(f"Injected 10x parser bug into {len(buggy_rows)} XAU row(s) from {raw_path.name}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Module 6 container & ELT benchmarks")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_cg = sub.add_parser("cgroup-run", help="Run any command and print cgroup v2 CPU/RAM stats")
    p_cg.add_argument("--label", required=True)
    p_cg.add_argument("cmd", nargs=argparse.REMAINDER)

    p_sw = sub.add_parser("exp2-sweep", help="Async concurrency sweep against safe keyless APIs")
    p_sw.add_argument("--concurrency", type=int, required=True)
    p_sw.add_argument("--requests", type=int, default=8)
    p_sw.add_argument("--sources", default="nbp_fx,nbp_gold,frankfurter")

    sub.add_parser("exp3-bug", help="Simulate 10x XAU parser bug in fact_rate")

    args = parser.parse_args()
    if args.mode == "cgroup-run":
        cmd_cgroup_run(args.label, args.cmd)
    elif args.mode == "exp2-sweep":
        keys = [k.strip() for k in args.sources.split(",") if k.strip()]
        print(json.dumps(asyncio.run(_run_sweep(args.concurrency, args.requests, keys)), indent=2))
    elif args.mode == "exp3-bug":
        cmd_exp3_bug()


if __name__ == "__main__":
    main()