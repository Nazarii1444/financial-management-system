"""
Create a separate PostgreSQL database for load tests and fill it with a large
volume of data from many "background" users.

    python -m loadtest.bulk_db                                  # financialdb_bench, 1 000 000 transactions
    python -m loadtest.bulk_db --transactions 500000 --users 100
    python -m loadtest.bulk_db --recreate                       # drop the bench DB and build it again
    python -m loadtest.bulk_db --db mybench --scale 2           # other tables ×2
    python -m loadtest.bulk_db --drop                           # delete the bench DB

Your working database (DB_NAME from src/.env) is never touched: the script
creates --db next to it (same server and credentials), applies the migrations
with alembic and inserts rows with `INSERT … SELECT generate_series(…)`, which
takes about a minute for a million transactions.

Background users cannot log in (their password hash is not a valid bcrypt hash);
they only make the tables big, as in production with many users. The load-test
user itself is still created through the API by `loadtest.seed`, so it keeps its
fixed dataset of 2000 transactions.

Then measure against this database:

    python -m loadtest.stages --db financialdb_bench --reset-seed
    python -m loadtest.summary

Per background user the defaults give (×--scale): 10 recurring payments,
10 templates, 5 goals, 3 budgets (+ members), 50 trash entries, 200 security
events, 50 sent notifications, notification preferences; plus receipts for
2 % of all transactions.
"""
import argparse
import asyncio
import os
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND))

from loadtest.seed import EXPENSES, INCOMES  # noqa: E402  (names/categories/amounts as in the main dataset)

EMAIL_DOMAIN = "bulk.loadtest"  # background users: bulk_00001@bulk.loadtest …
RATES = {"USD": 1.0, "UAH": 41.5, "EUR": 0.92, "GBP": 0.79, "PLN": 3.95, "JPY": 150.0,
         "CHF": 0.88, "SEK": 10.6, "NOK": 10.8, "AUD": 1.52}
NOTES = ["", "", "", "з друзями", "терміново", "знижка", "на вихідних", "повернути пізніше"]


def _dsn(database: str) -> str:
    from src.config import DB_HOST, DB_PORT, POSTGRES_PASSWORD, POSTGRES_USER
    return f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{DB_HOST}:{DB_PORT}/{database}"


async def drop_database(name: str) -> None:
    import asyncpg
    from src.config import DB_NAME
    if name == DB_NAME:
        raise SystemExit(f"--db {name} is your working database (DB_NAME in src/.env); refusing to drop it")
    conn = await asyncpg.connect(_dsn("postgres"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        print(f"== dropped database {name}")
    finally:
        await conn.close()


async def create_database(name: str, recreate: bool) -> bool:
    import asyncpg
    from src.config import DB_NAME
    if name == DB_NAME:
        raise SystemExit(f"--db {name} is your working database (DB_NAME in src/.env); pick another name")
    conn = await asyncpg.connect(_dsn("postgres"))
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name)
        if exists and recreate:
            print(f"== dropping database {name}")
            await conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
            exists = False
        if not exists:
            print(f"== creating database {name}")
            await conn.execute(f'CREATE DATABASE "{name}"')
        return not exists
    finally:
        await conn.close()


def migrate(name: str) -> None:
    print("== alembic upgrade head")
    env = {**os.environ, "DB_NAME": name}
    env.pop("DATABASE_URL", None)
    res = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        print(res.stdout[-3000:], res.stderr[-3000:])
        raise SystemExit("alembic failed")


async def step(conn, title: str, sql: str, *args) -> None:
    t = time.time()
    status = await conn.execute(sql, *args)
    print(f"   {title:<28} {status.split()[-1]:>10} rows  {time.time() - t:6.1f} s")


async def fill(name: str, users: int, transactions: int, scale: float, days: int, seed: int) -> None:
    import asyncpg
    conn = await asyncpg.connect(_dsn(name))
    try:
        already = await conn.fetchval("SELECT count(*) FROM users WHERE email LIKE $1", f"%@{EMAIL_DOMAIN}")
        if already:
            raise SystemExit(f"{name} already has {already} background users; use --recreate to start over")

        rng = random.Random(seed)
        specs = [(n, c, t, lo, hi, w, "EXPENSE") for n, c, t, lo, hi, w in EXPENSES] + \
                [(n, c, t, lo, hi, 1, "INCOME") for n, c, t, lo, hi, _ in INCOMES]
        # weighted pick table: ~1000 slots (0-based spec indexes) filled proportionally to the weights
        total_w = sum(s[5] for s in specs)
        slots = []
        for i, s in enumerate(specs):
            slots += [i] * max(1, round(1000 * s[5] / total_w))
        names = [s[0] for s in specs]
        cats = [s[1] for s in specs]
        tags = ["|".join(s[2]) for s in specs]
        lo = [float(s[3]) for s in specs]
        hi = [float(s[4]) for s in specs]
        kinds = [s[6] for s in specs]
        per = lambda n: max(1, round(n * scale))  # noqa: E731

        print(f"== filling {name}: {users} users, {transactions:,} transactions, scale {scale}")
        await conn.execute("SELECT setseed($1)", rng.random() * 2 - 1)
        await step(conn, "currencies", """
            INSERT INTO currencies (name, rate) SELECT * FROM unnest($1::text[], $2::float8[])
            ON CONFLICT (name) DO NOTHING""", list(RATES), list(RATES.values()))
        await step(conn, "users", f"""
            INSERT INTO users (username, email, hashed_password, default_currency, capital, role, twofa_enabled)
            SELECT 'bulk_' || lpad(g::text, 5, '0'), 'bulk_' || lpad(g::text, 5, '0') || '@{EMAIL_DOMAIN}',
                   '!bulk-no-login', CASE WHEN g % 5 = 0 THEN 'USD' ELSE 'UAH' END,
                   round((random() * 100000)::numeric, 2), 'USER', false
            FROM generate_series(1, $1) g""", users)
        await conn.execute(f"""
            CREATE TEMP TABLE bulk_users AS
            SELECT row_number() OVER (ORDER BY id_) AS n, id_ FROM users WHERE email LIKE '%@{EMAIL_DOMAIN}'""")

        # transactions in batches so progress is visible
        batch = 200_000
        done = 0
        while done < transactions:
            n = min(batch, transactions - done)
            await step(conn, f"transactions {done + n:,}", """
                WITH g AS (
                    SELECT 1 + floor(random() * $8)::int AS u,
                           1 + ($9::int[])[1 + floor(random() * cardinality($9::int[]))::int] AS s,
                           now() - random() * make_interval(days => $10) AS d, random() AS r
                    FROM generate_series(1, $1)
                )
                INSERT INTO transactions (user_id, amount, name, kind, category_name, currency, tags, note, date, counts_in_balance)
                SELECT bu.id_,
                       round(((($5::float8[])[s] + random() * (($6::float8[])[s] - ($5::float8[])[s]))
                              / CASE WHEN r < 0.05 THEN 41.5 ELSE 1 END)::numeric, 2),
                       ($2::text[])[s], ($7::text[])[s]::transactionkind, ($3::text[])[s],
                       CASE WHEN r < 0.03 THEN 'USD' WHEN r < 0.05 THEN 'EUR' ELSE 'UAH' END,
                       string_to_array(($4::text[])[s], '|') || CASE WHEN extract(isodow FROM d) >= 6 THEN ARRAY['weekend'] ELSE ARRAY[]::text[] END,
                       NULLIF(($11::text[])[1 + floor(random() * cardinality($11::text[]))::int], ''),
                       d, true
                FROM g JOIN bulk_users bu ON bu.n = g.u""",
                n, names, cats, tags, lo, hi, kinds, users, slots, days, NOTES)
            done += n

        await step(conn, "receipts (2 % of tx)", """
            INSERT INTO receipts (user_id, transaction_id, original_filename, stored_filename, file_path, content_type, file_size)
            SELECT t.user_id, t.id_, 'receipt.jpg', md5(t.id_::text) || '.jpg', 'bulk/' || md5(t.id_::text) || '.jpg', 'image/jpeg', 150000
            FROM transactions t JOIN bulk_users bu ON bu.id_ = t.user_id WHERE random() < 0.02""")
        await step(conn, "recurring_transactions", """
            INSERT INTO recurring_transactions (user_id, name, amount, kind, category_name, currency, tags, note, frequency, next_run, is_active)
            SELECT bu.id_, (ARRAY['Netflix','Оренда','Спортзал','Київстар','Spotify','Страховка','Інтернет','Підписка iCloud','Зарплата','Кредит'])[1 + k % 10],
                   round((100 + random() * 15000)::numeric, 2), CASE WHEN k % 10 = 8 THEN 'INCOME' ELSE 'EXPENSE' END::transactionkind,
                   (ARRAY['entertainment','housing','sports','phone','entertainment','car','utilities','entertainment','salary','other'])[1 + k % 10],
                   'UAH', ARRAY['bulk'], NULL,
                   (ARRAY['MONTHLY','MONTHLY','WEEKLY','MONTHLY','MONTHLY','YEARLY','MONTHLY','MONTHLY','MONTHLY','BIWEEKLY'])[1 + k % 10]::recurringfrequency,
                   now() + random() * interval '30 days', random() < 0.9
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k""", per(10))
        await step(conn, "transaction_templates", """
            INSERT INTO transaction_templates (user_id, name, amount, kind, category_name, currency, tags, note, use_count, last_used_at)
            SELECT bu.id_, 'Шаблон ' || k, round((50 + random() * 2000)::numeric, 2), 'EXPENSE', 'food', 'UAH',
                   ARRAY['template'], NULL, floor(random() * 50)::int, now() - random() * interval '60 days'
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k""", per(10))
        await step(conn, "goals", """
            INSERT INTO goals (user_id, name, target_amount, saved_amount, currency, description, deadline, is_completed)
            SELECT bu.id_, 'Ціль ' || k, t, round((random() * t)::numeric, 2), 'UAH', NULL, now() + random() * interval '365 days', false
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k
            CROSS JOIN LATERAL (SELECT round((5000 + random() * 200000)::numeric, 2) AS t) x""", per(5))
        await step(conn, "budgets", """
            INSERT INTO budgets (owner_user_id, name, type, currency, limit_amount)
            SELECT bu.id_, 'Бюджет ' || k, (ARRAY['PERSONAL','FAMILY','BUSINESS'])[1 + k % 3]::budgettype, 'UAH',
                   round((5000 + random() * 50000)::numeric, 2)
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k""", per(3))
        await step(conn, "budget_members", f"""
            INSERT INTO budget_members (budget_id, user_id, role)
            SELECT b.id_, b.owner_user_id, 'OWNER' FROM budgets b JOIN bulk_users bu ON bu.id_ = b.owner_user_id""")
        await step(conn, "transaction_trash", """
            INSERT INTO transaction_trash (user_id, transaction_id, data, receipt_ids, capital_effect, capital_currency, deleted_at, expires_at)
            SELECT bu.id_, 900000000 + bu.n * 1000 + k,
                   json_build_object('name', 'Видалена ' || k, 'amount', '100.00', 'kind', 'EXPENSE', 'category_name', 'food',
                                     'currency', 'UAH', 'tags', json_build_array(), 'note', NULL, 'date', now()::text),
                   '[]'::json, 100, 'UAH', d, d + interval '30 days'
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k
            CROSS JOIN LATERAL (SELECT now() - random() * interval '25 days' AS d) x""", per(50))
        await step(conn, "security_events", """
            INSERT INTO security_events (user_id, event_type, success, method, ip, user_agent, details, created_at)
            SELECT bu.id_, (ARRAY['login','login','login','logout','password_change','export'])[1 + k % 6], random() < 0.95,
                   'password', '10.0.' || (k % 255) || '.' || (bu.n % 255), 'Mozilla/5.0 (bulk)', NULL,
                   now() - random() * interval '365 days'
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k""", per(200))
        await step(conn, "sent_notifications", """
            INSERT INTO sent_notifications (user_id, kind, key, created_at)
            SELECT bu.id_, (ARRAY['recurring_reminder','budget_alert','goal_milestone','monthly_summary'])[1 + k % 4],
                   'bulk-' || k, now() - random() * interval '365 days'
            FROM bulk_users bu CROSS JOIN generate_series(1, $1) k""", per(50))
        await step(conn, "notification_preferences", """
            INSERT INTO notification_preferences (user_id) SELECT id_ FROM bulk_users ON CONFLICT DO NOTHING""")

        t = time.time()
        await conn.execute("ANALYZE")
        print(f"   {'ANALYZE':<28} {'':>10}       {time.time() - t:6.1f} s")
        sizes = await conn.fetch("""
            SELECT c.relname, c.reltuples::bigint FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
            WHERE ns.nspname = 'public' AND c.relkind = 'r' AND c.reltuples > 0 ORDER BY c.reltuples DESC""")
        print("== rows per table: " + ", ".join(f"{r[0]} {r[1]:,}" for r in sizes))
        size = await conn.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
        print(f"== database size {size}")
    finally:
        await conn.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="financialdb_bench", help="database to create (never your working DB)")
    p.add_argument("--transactions", type=int, default=1_000_000, help="transactions of background users")
    p.add_argument("--users", type=int, default=200, help="background users")
    p.add_argument("--scale", type=float, default=1.0, help="multiplier for the other tables")
    p.add_argument("--days", type=int, default=365, help="spread transaction dates over this many days")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--recreate", action="store_true", help="drop --db first")
    p.add_argument("--drop", action="store_true", help="only drop --db and exit")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.drop:
        asyncio.run(drop_database(args.db))
        return 0

    started = time.time()
    asyncio.run(create_database(args.db, args.recreate))
    migrate(args.db)
    asyncio.run(fill(args.db, args.users, args.transactions, args.scale, args.days, args.seed))
    print(f"== done in {time.time() - started:.0f} s")
    print(f"   next: python -m loadtest.stages --db {args.db} --reset-seed   then   python -m loadtest.summary")
    return 0


if __name__ == "__main__":
    sys.exit(main())
