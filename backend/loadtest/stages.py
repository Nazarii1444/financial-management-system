"""
Measure the thesis routes for the three versions of the code:

    v0  «до»                      — original search (ORM entities, no caching), no (user_id, date) index
    v1  «після перших оптимізацій» — Python side: cached fuzzy matching, column rows, one score per text
    v2  «після других оптимізацій» — DB side: two-step GROUP BY query + (user_id, date) index (= code in src)

    python -m loadtest.stages --db financialdb_bench --reset-seed     # full series, ~30 min
    python -m loadtest.stages --db financialdb_bench --rounds 1       # one round, ~10 min
    python -m loadtest.stages --versions v0,v2 --only tx_search_text,export_csv

For every round the versions are interleaved (v0 v1 v2, v0 v1 v2, …) so slow
drift of the machine affects them equally. For each version the script copies
loadtest/versions/<v>/*.py over the app files (v2: the original files), sets the
matching indexes, starts its own uvicorn and runs `loadtest.fastrun` (all routes
in one Locust process). At the end — also after Ctrl+C or an error — the current
code and the final indexes are restored.

Then: python -m loadtest.summary --tag <tag>
"""
import argparse
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
SERVICES = BACKEND / "src" / "transactions" / "services"
FILES = ("fuzzy.py", "search_service.py")
VERSIONS = ("v0", "v1", "v2")
SETTLE_S = 5


# ---------------------------------------------------------------- indexes
async def _set_indexes(final: bool) -> list:
    import asyncpg
    sys.path.insert(0, str(BACKEND))
    from src.config import DB_HOST, DB_NAME, DB_PORT, POSTGRES_PASSWORD, POSTGRES_USER

    conn = await asyncpg.connect(f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}")
    try:
        if final:  # migration b9c0d1e2f3a4
            await conn.execute("CREATE INDEX IF NOT EXISTS ix_transactions_user_id_date ON transactions (user_id, date)")
            await conn.execute("DROP INDEX IF EXISTS ix_transactions_id_")
        else:      # before it: duplicate PK index, nothing on user_id
            await conn.execute("CREATE INDEX IF NOT EXISTS ix_transactions_id_ ON transactions (id_)")
            await conn.execute("DROP INDEX IF EXISTS ix_transactions_user_id_date")
        await conn.execute("ANALYZE transactions")
        # flush the index build to disk now, not in the first seconds of the measurement
        await conn.execute("CHECKPOINT")
        rows = await conn.fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'transactions' ORDER BY 1")
        return [r[0] for r in rows]
    finally:
        await conn.close()


def set_indexes(final: bool) -> None:
    print(f"    indexes: {', '.join(asyncio.run(_set_indexes(final)))}")


# ---------------------------------------------------------------- code
def use_version(version: str, originals: dict) -> None:
    for name in FILES:
        if version == "v2":
            (SERVICES / name).write_bytes(originals[name])
        else:
            shutil.copyfile(HERE / "versions" / version / name, SERVICES / name)
    set_indexes(final=(version == "v2"))


# ---------------------------------------------------------------- server
def start_server(port: int, workers: int) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "uvicorn", "src.app:app", "--host", "127.0.0.1", "--port", str(port),
           "--workers", str(workers), "--log-level", "warning", "--no-access-log"]
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    (HERE / "results").mkdir(exist_ok=True)
    log = open(HERE / "results" / "server.log", "ab")
    # The hourly notification job runs at start-up in every worker and recomputes all budgets
    # (hundreds of scans of the transactions table without the index) — background load that
    # would hit v0/v1 far harder than v2 and blur the comparison of the routes themselves.
    env = {**os.environ, "NOTIFICATIONS_ENABLED": "false"}
    proc = subprocess.Popen(cmd, cwd=BACKEND, stdout=log, stderr=log, env=env, **kw)
    url = f"http://127.0.0.1:{port}/health/"
    for _ in range(180):
        if proc.poll() is not None:
            raise SystemExit(f"server exited (code {proc.returncode}), see loadtest/results/server.log")
        try:
            urllib.request.urlopen(url, timeout=2)
            time.sleep(SETTLE_S)  # start-up jobs (currency refresh, recurring cron) finish before measuring
            return proc
        except OSError:
            time.sleep(0.5)
    stop_server(proc)
    raise SystemExit("server did not answer /health/ in 90 s")


def stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        if os.name == "nt":  # kill the whole tree: uvicorn spawns one process per worker
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
    time.sleep(1)  # let the port free up


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=None, help="database name instead of DB_NAME from src/.env "
                                              "(e.g. financialdb_bench from `python -m loadtest.bulk_db`)")
    p.add_argument("--versions", default=",".join(VERSIONS), help="comma list of v0,v1,v2")
    p.add_argument("--rounds", type=int, default=3, help="runs per version; the summary takes the median")
    p.add_argument("--duration", type=float, default=5, help="measured seconds per route")
    p.add_argument("--min-requests", type=int, default=20, help="slow routes measure until this many requests")
    p.add_argument("--max-duration", type=float, default=20, help="cap per route, s")
    p.add_argument("--mixed-duration", type=float, default=10, help="mixed scenario, s (0 = skip)")
    p.add_argument("--users", type=int, default=20)
    p.add_argument("--workers", type=int, default=4, help="uvicorn workers, keep it the same between series")
    p.add_argument("--port", type=int, default=8002)
    p.add_argument("--only", default="", help="comma list of route task names (default: the thesis routes)")
    p.add_argument("--tag", default="bench", help="label prefix; `summary --tag` groups files by it")
    p.add_argument("--reset-seed", action="store_true", help="re-create the load-test user and data first")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.db:  # the server, the seed and set_indexes all read DB_NAME from the environment first
        os.environ["DB_NAME"] = args.db
        os.environ.pop("DATABASE_URL", None)
    print(f"== database: {os.environ.get('DB_NAME') or 'DB_NAME from src/.env'}")

    versions = [v.strip() for v in args.versions.split(",") if v.strip()]
    unknown = [v for v in versions if v not in VERSIONS]
    if unknown:
        p.error(f"unknown version(s): {', '.join(unknown)}")

    originals = {name: (SERVICES / name).read_bytes() for name in FILES}
    host = f"http://127.0.0.1:{args.port}"

    # Guards: a swapped-in version left in src (an interrupted run) would be measured — and
    # restored — as "v2"; two runs at once would swap each other's code and share the port.
    if any(b"reconstructed for load testing" in data for data in originals.values()):
        raise SystemExit("src/transactions/services holds a reconstructed version (an earlier run was interrupted).\n"
                         "Restore it first:  git checkout -- src/transactions/services/fuzzy.py "
                         "src/transactions/services/search_service.py")
    try:
        urllib.request.urlopen(f"{host}/health/", timeout=2)
        raise SystemExit(f"port {args.port} is busy — another server or another `loadtest.stages` run is active")
    except OSError:
        pass
    lock = HERE / "results" / ".stages.lock"
    (HERE / "results").mkdir(exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        raise SystemExit(f"{lock} exists — another run is active. If it is not, delete the file and retry.")
    try:
        return _series(args, versions, originals, host)
    finally:
        lock.unlink(missing_ok=True)


def _series(args, versions, originals, host) -> int:
    started = time.time()
    done = 0
    total = args.rounds * len(versions)
    try:
        if args.reset_seed:
            print("== seeding the load-test user (v2 code)")
            use_version("v2", originals)
            proc = start_server(args.port, args.workers)
            try:
                subprocess.run([sys.executable, "-m", "loadtest.seed", "--reset", "--host", host], cwd=BACKEND, check=True)
            finally:
                stop_server(proc)

        for rnd in range(1, args.rounds + 1):
            for version in versions:
                eta = ""
                if done:
                    left = (time.time() - started) / done * (total - done)
                    eta = f"  (~{left / 60:.0f} min left)"
                print(f"== {time.strftime('%H:%M:%S')}  round {rnd}/{args.rounds}  version {version}{eta}")
                use_version(version, originals)
                proc = start_server(args.port, args.workers)
                try:
                    cmd = [sys.executable, "-m", "loadtest.fastrun", "--host", host, "--users", str(args.users),
                           "--duration", str(args.duration), "--ramp", "1", "--min-requests", str(args.min_requests),
                           "--max-duration", str(args.max_duration), "--mixed-duration", str(args.mixed_duration),
                           "--label", f"{args.tag}_{version}_r{rnd}"]
                    if args.only:
                        cmd += ["--only", args.only]
                    subprocess.run(cmd, cwd=BACKEND, check=True)
                finally:
                    stop_server(proc)
                done += 1
    finally:
        print("== restoring the current search code and indexes")
        for name, data in originals.items():
            (SERVICES / name).write_bytes(data)
        set_indexes(final=True)

    print(f"== done in {(time.time() - started) / 60:.1f} min. Table: python -m loadtest.summary --tag {args.tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
