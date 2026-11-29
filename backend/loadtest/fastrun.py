"""
All routes in one Locust process (in-process runner), so there is no per-route
process start-up: each route costs its measuring window plus ~0.5 s of ramp-up.

    python -m loadtest.fastrun --host http://127.0.0.1:8002 --label v0_r1
    python -m loadtest.fastrun --duration 3 --mixed-duration 10 --min-requests 20

For each route: 20 virtual users start at once (closed loop, no think time),
after --ramp seconds the stats are reset, then requests are counted for
--duration seconds. Slow routes keep measuring until at least --min-requests
requests completed (capped at --max-duration), so p95/p99 are never computed
from a handful of samples. RPS = completed requests / measured seconds.

The result file has the same format as `loadtest.run` (results/<date>_<sha>_<label>.json/.md),
so `loadtest.summary` and `loadtest.compare` read it.
Usually started by `loadtest.stages`, which also switches the code versions.
"""
import argparse
import json
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

import gevent
from locust.env import Environment
from locust.event import Events

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import loadtest.locustfile as lf  # noqa: E402
from loadtest.run import RESULTS, _git, to_markdown  # noqa: E402

# Routes of the thesis tables (task names from locustfile.py), in table order.
READ_ROUTES = [
    "health", "users_me", "tx_categories", "tx_list", "tx_list_filtered", "tx_get",
    "tx_search_text", "tx_search_filtered", "trash_list", "recurring_list", "templates_list",
    "templates_suggestions", "goals_list", "budgets_list", "analytics_overview",
    "analytics_trends_monthly", "analytics_comparison", "analytics_categories", "analytics_budget",
    "analytics_safe_to_spend", "export_csv", "calendar_ics",
]
WRITE_ROUTES = ["tx_create_delete", "tx_update", "template_use", "recurring_create_delete", "goal_deposit_withdraw"]
ROUTES = READ_ROUTES + WRITE_ROUTES


def _rows(env: Environment, elapsed: float) -> list[dict]:
    out = []
    entries = list(env.stats.entries.values()) + [env.stats.total]
    for e in entries:
        n = e.num_requests
        name = "Aggregated" if e is env.stats.total else f"{e.method} {e.name}"
        out.append({
            "name": name, "requests": n, "failures": e.num_failures,
            "error_pct": round(100 * e.num_failures / n, 2) if n else 0.0,
            "rps": round(n / elapsed, 1) if elapsed else 0.0,
            "avg_ms": round(e.avg_response_time, 1),
            "p50_ms": float(e.get_response_time_percentile(0.5) or 0),
            "p95_ms": float(e.get_response_time_percentile(0.95) or 0),
            "p99_ms": float(e.get_response_time_percentile(0.99) or 0),
            "max_ms": float(e.max_response_time or 0),
        })
    return out


def measure(user_class, host: str, users: int, ramp: float, duration: float,
            min_requests: int, max_duration: float, label: str) -> tuple[list[dict], float]:
    env = Environment(user_classes=[user_class], host=host, events=Events(), stop_timeout=10)
    runner = env.create_local_runner()
    print(f"  [{label}] ...", end=" ", flush=True)
    runner.start(users, spawn_rate=users)
    gevent.sleep(ramp)
    env.stats.reset_all()
    start = time.perf_counter()
    while True:
        gevent.sleep(0.25)
        elapsed = time.perf_counter() - start
        if elapsed >= max_duration:
            break
        if elapsed >= duration and env.stats.total.num_requests >= min_requests:
            break
    rows = _rows(env, elapsed)
    runner.stop()   # graceful: write pairs (create → delete) finish within stop_timeout
    runner.quit()
    total = rows[-1]
    print(f"{total['rps']} rps, p95 {total['p95_ms']:.0f} ms, {total['requests']} req in {elapsed:.1f} s, "
          f"errors {total['error_pct']}%")
    return rows, elapsed


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="http://127.0.0.1:8002")
    p.add_argument("--users", type=int, default=20)
    p.add_argument("--duration", type=float, default=5, help="measured seconds per route")
    p.add_argument("--ramp", type=float, default=1.0, help="seconds before the stats are reset")
    p.add_argument("--min-requests", type=int, default=20, help="keep measuring a slow route until this many")
    p.add_argument("--max-duration", type=float, default=20, help="hard cap per route, s")
    p.add_argument("--mixed-duration", type=float, default=10, help="0 = skip the mixed scenario")
    p.add_argument("--only", default="", help="comma list of route task names (default: the thesis routes)")
    p.add_argument("--label", default="")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    routes = [r.strip() for r in args.only.split(",") if r.strip()] or ROUTES
    unknown = [r for r in routes if r not in lf.ENDPOINTS]
    if unknown:
        p.error(f"unknown route task(s): {', '.join(unknown)}")

    started = datetime.now()
    lf._prepare(type("E", (), {"host": args.host})())   # login + seeded ids, once
    endpoints = []
    for name in routes:
        ep = lf.ENDPOINTS[name]
        cls = type(f"U_{name}", (lf._Base,), {"tasks": [lf._as_task(ep)], "host": args.host})
        rows, _ = measure(cls, args.host, args.users, args.ramp, args.duration,
                          args.min_requests, args.max_duration, name)
        endpoints.append({"endpoint": name, "group": ep.group, "rows": rows})

    mixed = None
    if args.mixed_duration > 0:
        cls = type("U_mixed", (lf.MixedUser,), {"host": args.host})
        rows, _ = measure(cls, args.host, args.users, args.ramp, args.mixed_duration, 0,
                          args.mixed_duration + 1, "mixed")
        mixed = {"users": args.users, "duration_s": args.mixed_duration, "rows": rows}

    sha = _git("rev-parse", "--short", "HEAD") or "nogit"
    result = {
        "meta": {
            "started_at": started.isoformat(timespec="seconds"), "git_sha": sha,
            "git_dirty": bool(_git("status", "--porcelain")), "host": args.host, "users": args.users,
            "duration_s": args.duration, "wait_s": 0.0, "runner": "fastrun",
            "min_requests": args.min_requests, "max_duration_s": args.max_duration,
            "machine": f"{platform.system()} {platform.release()}, Python {platform.python_version()}",
        },
        "endpoints": endpoints, "mixed": mixed, "max_rps": [],
    }
    RESULTS.mkdir(exist_ok=True)
    stem = f"{started:%Y-%m-%d_%H%M}_{sha}" + (f"_{args.label}" if args.label else "")
    (RESULTS / f"{stem}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (RESULTS / f"{stem}.md").write_text(to_markdown(result), encoding="utf-8")
    print(f"Saved {RESULTS / stem}.json and .md ({(datetime.now() - started).total_seconds():.0f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
