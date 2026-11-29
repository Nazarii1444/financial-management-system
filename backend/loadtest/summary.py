"""
One table with every route for the three code versions (from `loadtest.stages` runs).

    python -m loadtest.summary                 # files labelled bench_<v>_r<n>
    python -m loadtest.summary --tag mytest    # files from `loadtest.stages --tag mytest`

Reads loadtest/results/*_<tag>_v[0-2]_r*.json, takes the median of the rounds
for every request and writes:
    results/<tag>_summary.md   — overview table (RPS per stage) + one table per stage
    results/<tag>_summary.csv  — every number, one row per operation; opens in Excel
                                 (UTF-8, ';' separator, decimal comma)
"""
import argparse
import csv
import json
import re
import statistics
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
STAGES = ("v0", "v1", "v2")
STAGE_TITLES = {
    "v0": "До оптимізацій",
    "v1": "Після перших оптимізацій (Python: кешування, стовпці замість ORM)",
    "v2": "Після других оптимізацій (двокроковий запит, індекс (user_id, date))",
}
SHORT = {"v0": "До", "v1": "Перші", "v2": "Другі"}

# route column of the thesis tables; default = the request name Locust records
ROUTE_OVERRIDES = {
    "tx_list_filtered": "GET /api/transactions",
    "tx_search_text": "GET /api/transactions/search?q=",
    "tx_search_filtered": "GET /api/transactions/search",
    "mixed": "усі маршрути з вагами",
}


def route(key) -> str:
    return ROUTE_OVERRIDES.get(key[0]) or key[1]

# (endpoint task, request) -> name in the thesis; requests not listed here are skipped
# (template_use also deletes the created transaction — those rows repeat tx_create_delete)
NAMES = {
    ("health", "GET /health/"): "Перевірка стану сервера",
    ("users_me", "GET /api/users/me"): "Профіль поточного користувача",
    ("settings_profile", "GET /api/settings/profile"): "Налаштування профілю",
    ("settings_notifications", "GET /api/settings/notifications"): "Налаштування сповіщень",
    ("settings_subscription", "GET /api/settings/subscription"): "Підписка",
    ("currencies_list", "GET /api/currencies"): "Курси валют",
    ("tx_categories", "GET /api/transactions/categories/list"): "Список категорій",
    ("tx_list", "GET /api/transactions"): "Список транзакцій",
    ("tx_list_filtered", "GET /api/transactions?kind&category&date_from"): "Список транзакцій із фільтрами (тип, категорія, дата)",
    ("tx_get", "GET /api/transactions/{id}"): "Транзакція за ідентифікатором",
    ("tx_search_text", "GET /api/transactions/search?q"): "Текстовий пошук",
    ("tx_search_filtered", "GET /api/transactions/search?filters"): "Пошук із фільтрами (тип, сума, дата)",
    ("trash_list", "GET /api/transactions/trash"): "Кошик",
    ("recurring_list", "GET /api/transactions/recurring"): "Регулярні платежі",
    ("templates_list", "GET /api/templates"): "Шаблони",
    ("templates_suggestions", "GET /api/templates/suggestions"): "Підказки шаблонів",
    ("goals_list", "GET /api/goals"): "Фінансові цілі",
    ("budgets_list", "GET /api/budgets"): "Бюджети",
    ("analytics_overview", "GET /api/analytics/overview"): "Загальний огляд",
    ("analytics_trends_monthly", "GET /api/analytics/trends/monthly"): "Місячні тренди",
    ("analytics_trends_yearly", "GET /api/analytics/trends/yearly"): "Річні тренди",
    ("analytics_comparison", "GET /api/analytics/comparison/period"): "Порівняння періодів",
    ("analytics_categories", "GET /api/analytics/breakdown/categories"): "Розбивка за категоріями",
    ("analytics_tags", "GET /api/analytics/breakdown/tags"): "Розбивка за тегами",
    ("analytics_safe_to_spend", "GET /api/analytics/safe-to-spend"): "Safe-to-Spend",
    ("analytics_budget", "GET /api/analytics/budgets/{id}"): "Порівняння з бюджетом",
    ("export_recurring_json", "GET /api/exports/reports/recurring"): "Звіт про регулярні платежі (JSON)",
    ("export_csv", "GET /api/exports/transactions.csv"): "Експорт у CSV",
    ("calendar_ics", "GET /api/calendar/recurring.ics"): "Календар .ics",
    ("tx_create_delete", "POST /api/transactions"): "Створення транзакції",
    ("tx_create_delete", "DELETE /api/transactions/{id}"): "Переміщення транзакції в кошик",
    ("tx_create_delete", "DELETE /api/transactions/trash/{id}"): "Остаточне видалення з кошика",
    ("tx_update", "PATCH /api/transactions/{id}"): "Редагування транзакції",
    ("recurring_create_delete", "POST /api/transactions/recurring"): "Створення регулярного платежу",
    ("recurring_create_delete", "DELETE /api/transactions/recurring/{id}"): "Видалення регулярного платежу",
    ("template_create_delete", "POST /api/templates"): "Створення шаблону",
    ("template_create_delete", "DELETE /api/templates/{id}"): "Видалення шаблону",
    ("template_use", "POST /api/templates/{id}/use"): "Створення транзакції за шаблоном",
    ("goal_create_delete", "POST /api/goals"): "Створення цілі",
    ("goal_create_delete", "DELETE /api/goals/{id}"): "Видалення цілі",
    ("goal_deposit_withdraw", "POST /api/goals/{id}/deposit"): "Поповнення цілі",
    ("goal_deposit_withdraw", "POST /api/goals/{id}/withdraw"): "Зняття коштів із цілі",
    ("budget_create_delete", "POST /api/budgets"): "Створення бюджету",
    ("budget_create_delete", "DELETE /api/budgets/{id}"): "Видалення бюджету",
    ("mixed", "total"): "Змішаний сценарій (усього)",
}
METRICS = (("rps", "rps"), ("p50", "p50_ms"), ("p95", "p95_ms"), ("p99", "p99_ms"), ("err", "error_pct"))


def load(tag: str) -> dict:
    """{stage: {(endpoint, request): {metric: median, 'runs': n}}}"""
    pattern = re.compile(rf"_{re.escape(tag)}_(v[0-2])_r\d+\.json$")
    raw: dict = {}
    files: dict = {}
    for path in sorted(RESULTS.glob("*.json")):
        m = pattern.search(path.name)
        if not m:
            continue
        stage = m.group(1)
        files.setdefault(stage, []).append(path.name)
        data = json.loads(path.read_text(encoding="utf-8"))
        for ep in data["endpoints"]:
            for row in ep["rows"]:
                if row["name"] != "Aggregated":
                    raw.setdefault(stage, {}).setdefault((ep["endpoint"], row["name"]), []).append(row)
        mixed = data.get("mixed") or {}
        total = [r for r in mixed.get("rows", []) if r["name"] in ("Aggregated", "total")]
        if total:
            raw.setdefault(stage, {}).setdefault(("mixed", "total"), []).append(total[0])
    out = {}
    for stage, reqs in raw.items():
        out[stage] = {}
        for key, rows in reqs.items():
            med = {k: statistics.median(r[src] for r in rows) for k, src in METRICS}
            med["err"] = max(r["error_pct"] for r in rows)
            med["runs"] = len(rows)
            out[stage][key] = med
    return out, files


def num(v, dec=0, sep=","):
    s = f"{v:,.{dec}f}".replace(",", " ")
    return s.replace(".", sep) if sep != "." else s


def change(new, old):
    if not old:
        return ""
    ratio = new / old
    return f"×{num(ratio, 2)}" if ratio >= 1.995 else f"{(ratio - 1) * 100:+.0f} %"


def build(tag: str):
    data, files = load(tag)
    stages = [s for s in STAGES if s in data]
    if not stages:
        raise SystemExit(f"no results/*_{tag}_v?_r*.json — run `python -m loadtest.stages` first")
    keys = [k for k in NAMES if any(k in data[s] for s in stages)]

    md = [f"# Результати за етапами оптимізації (`{tag}`)", ""]
    md.append("Медіана прогонів; RPS — запитів за секунду (більше — краще); "
              "p50 / p95 / p99 — час, за який отримали відповідь 50 / 95 / 99 % запитів, мс (менше — краще).")
    md.append("")
    for s in stages:
        md.append(f"- {STAGE_TITLES[s]}: {len(files[s])} прогін(и) — " + ", ".join(f"`{f}`" for f in files[s]))
    md += ["", "## Огляд: RPS і p95", ""]
    md.append("| Операція | Маршрут | " + " | ".join(f"{SHORT[s]} RPS | {SHORT[s]} p95, мс" for s in stages) + " |")
    md.append("|---|---|" + "---:|---:|" * len(stages))
    for k in keys:
        cells = []
        for s in stages:
            r = data[s].get(k)
            cells += [num(r["rps"], 1), num(r["p95"])] if r else ["–", "–"]
        md.append(f"| {NAMES[k]} | `{route(k)}` | " + " | ".join(cells) + " |")

    for i, s in enumerate(stages):
        prev = stages[i - 1] if i else None
        md += ["", f"## {STAGE_TITLES[s]}", ""]
        head = "| Операція | Маршрут | RPS | p50, мс | p95, мс | p99, мс | Помилки, % |"
        sep = "|---|---|---:|---:|---:|---:|---:|"
        if prev:
            head += f" RPS відносно «{SHORT[prev]}» |"
            sep += "---:|"
        md += [head, sep]
        for k in keys:
            r = data[s].get(k)
            if not r:
                continue
            line = (f"| {NAMES[k]} | `{route(k)}` | {num(r['rps'], 1)} | {num(r['p50'])} | {num(r['p95'])} | "
                    f"{num(r['p99'])} | {num(r['err'], 1)} |")
            if prev:
                p = data[prev].get(k)
                line += f" {change(r['rps'], p['rps']) if p else '–'} |"
            md.append(line)

    md_path = RESULTS / f"{tag}_summary.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    csv_path = RESULTS / f"{tag}_summary.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Операція", "Маршрут"] + [f"{SHORT[s]} {m}" for s in stages
                                              for m in ("RPS", "p50, мс", "p95, мс", "p99, мс", "помилки, %")])
        for k in keys:
            row = [NAMES[k], route(k)]
            for s in stages:
                r = data[s].get(k)
                row += ([num(r["rps"], 1, ",").replace(" ", ""), num(r["p50"]).replace(" ", ""),
                         num(r["p95"]).replace(" ", ""), num(r["p99"]).replace(" ", ""), num(r["err"], 1, ",")]
                        if r else [""] * 5)
            w.writerow(row)
    return md_path, csv_path, data, stages, keys


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tag", default="bench")
    args = p.parse_args(argv)
    md_path, csv_path, data, stages, keys = build(args.tag)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(f"{'Операція':36}" + "".join(f"{SHORT[s] + ' RPS':>12}{'p95':>7}" for s in stages))
    for k in keys:
        cells = "".join(f"{data[s][k]['rps']:12.1f}{data[s][k]['p95']:7.0f}" if k in data[s] else f"{'–':>12}{'–':>7}"
                        for s in stages)
        print(f"{NAMES[k][:35]:36}{cells}")
    print(f"\nSaved {md_path}\n      {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
