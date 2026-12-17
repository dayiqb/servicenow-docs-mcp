"""Measure the hosted (Streamable HTTP) server: cold start, memory, search latency.

    uv run --frozen python scripts/load_http.py --launch [--home DIR] [--port 8765]
    uv run --frozen python scripts/load_http.py --url https://docs.example.com/mcp

--launch starts `snow-docs-mcp --http` itself and also reports the cold start (launch to the
first answered search) and the server's resident memory (after warm-up, and the most seen
under load). Its data folder is --home (default: the server's usual one); update checks are
off, so it downloads nothing that is already there. Against --url only latencies are
measured, and every client comes from this one address: raise SNOW_DOCS_RATE_LIMIT on that
server first, or the rate limit is what you measure.

Then: --searches searches one after another from one client, and the same from each of
--clients clients at once. Prints the numbers, then one JSON line with all of them.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

QUERIES = [
    "how is incident priority calculated from impact and urgency",
    "create an email account for inbound email",
    "configure an SLA definition with a pause condition",
    "what does the itil role allow",
    "GlideRecord addQuery method",
    "set up a catalog item with variables",
    "flow designer approval action",
    "discovery schedule for a subnet",
    "knowledge base article workflow",
    "change advisory board approval of normal changes",
    "assignment rules for incidents",
    "business rule before and after insert",
    "ACL for a table field",
    "configure an inbound REST API",
    "CMDB identification and reconciliation rules",
    "HR case creation from the employee center",
    "major incident management process",
    "scheduled job runs a script",
    "notification when an incident is assigned",
    "upgrade preview of skipped records",
]


def percentile(samples: list[float], pct: float) -> float | None:
    """The pct-th percentile with linear interpolation; None for no samples."""
    if not samples:
        return None
    ordered = sorted(samples)
    rank = (len(ordered) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize(latencies: list[float], failures: int, wall_seconds: float) -> dict:
    def r(x):
        return None if x is None else round(x, 3)

    return {
        "ok": len(latencies),
        "failed": failures,
        "p50_s": r(percentile(latencies, 50)),
        "p95_s": r(percentile(latencies, 95)),
        "max_s": r(max(latencies) if latencies else None),
        "wall_s": round(wall_seconds, 2),
        "searches_per_hour": round(len(latencies) / wall_seconds * 3600) if wall_seconds else 0,
    }


def rss_mib(pid: int) -> float:
    """Resident memory of a process in MiB (ps works on macOS and Linux)."""
    out = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return int(out.stdout.strip() or 0) / 1024


async def _search(client, query: str) -> tuple[bool, float, str]:
    started = time.perf_counter()
    result = await client.call_tool("snow_docs_search", {"query": query, "limit": 5})
    took = time.perf_counter() - started
    data = result.structured_content or {}
    return bool(data.get("ok")), took, str(data.get("message", ""))[:120]


async def _one_client(url: str, offset: int, searches: int, latencies, failures) -> None:
    from mcp import Client

    async with Client(url) as client:
        for n in range(searches):
            ok, took, message = await _search(client, QUERIES[(offset + n) % len(QUERIES)])
            if ok:
                latencies.append(took)
            else:
                failures.append(message)


def run_clients(url: str, clients: int, searches: int) -> dict:
    import anyio

    latencies: list[float] = []
    failures: list[str] = []

    async def go():
        async with anyio.create_task_group() as tg:
            for c in range(clients):
                tg.start_soon(_one_client, url, c * 3, searches, latencies, failures)

    started = time.perf_counter()
    anyio.run(go)
    out = summarize(latencies, len(failures), time.perf_counter() - started)
    out["clients"] = clients
    if failures:
        out["failure_example"] = failures[0]
    return out


def _first_answer(url: str, timeout_s: float) -> float:
    """Seconds until a search is answered with passages, polling twice a second."""
    import anyio
    from mcp import Client

    async def once() -> bool:
        async with Client(url) as client:
            return (await _search(client, QUERIES[0]))[0]

    started = time.perf_counter()
    while time.perf_counter() - started < timeout_s:
        try:
            if anyio.run(once):
                return time.perf_counter() - started
        except Exception:  # noqa: BLE001, S110 - not listening yet
            pass
        time.sleep(0.5)
    raise TimeoutError(f"no search answered within {timeout_s:.0f} s")


class _PeakRss(threading.Thread):
    def __init__(self, pid: int) -> None:
        super().__init__(daemon=True)
        self.pid, self.peak, self.stop = pid, 0.0, threading.Event()

    def run(self) -> None:
        while not self.stop.wait(0.2):
            self.peak = max(self.peak, rss_mib(self.pid))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--url", help="the server's /mcp address (instead of --launch)")
    ap.add_argument("--launch", action="store_true", help="start the server and measure it")
    ap.add_argument("--home", help="data folder for --launch (SNOW_DOCS_HOME)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--clients", type=int, default=10)
    ap.add_argument("--searches", type=int, default=20, help="searches per client")
    args = ap.parse_args()
    if bool(args.url) == args.launch:
        ap.error("give exactly one of --url and --launch")

    report: dict = {}
    proc = None
    url = args.url
    try:
        if args.launch:
            exe = Path(sys.executable).parent / (
                "snow-docs-mcp.exe" if os.name == "nt" else "snow-docs-mcp"
            )
            env = {
                **os.environ,
                "SNOW_DOCS_LATEST_URL": "off",
                "SNOW_DOCS_RATE_LIMIT": "1000000",  # every client here is one address
                "SNOW_DOCS_LOG_LEVEL": "WARNING",
            }
            if args.home:
                env["SNOW_DOCS_HOME"] = args.home
            url = f"http://127.0.0.1:{args.port}/mcp"
            launched = time.perf_counter()
            proc = subprocess.Popen([str(exe), "--http", "--port", str(args.port)], env=env)
            _first_answer(url, timeout_s=900)
            report["cold_start_s"] = round(time.perf_counter() - launched, 2)
            time.sleep(2)  # let the warm-up search finish too
            report["rss_after_warm_up_mib"] = round(rss_mib(proc.pid))
            print(f"cold start to first answered search: {report['cold_start_s']} s")
            print(f"resident memory after warm-up: {report['rss_after_warm_up_mib']} MiB")

        peak = _PeakRss(proc.pid) if proc else None
        if peak:
            peak.start()
        for clients in (1, args.clients):
            numbers = run_clients(url, clients, args.searches)
            report[f"clients_{clients}"] = numbers
            print(
                f"{clients} client(s) x {args.searches} searches: p50 {numbers['p50_s']} s, "
                f"p95 {numbers['p95_s']} s, max {numbers['max_s']} s, failed {numbers['failed']}, "
                f"{numbers['searches_per_hour']} searches/hour"
            )
        if peak:
            peak.stop.set()
            report["rss_peak_under_load_mib"] = round(peak.peak)
            print(f"resident memory, most seen under load: {report['rss_peak_under_load_mib']} MiB")
    finally:
        if proc:
            proc.terminate()
            proc.wait(30)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
