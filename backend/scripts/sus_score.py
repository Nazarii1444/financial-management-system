"""
System Usability Scale (SUS) score from a Google Forms CSV export.

    python -m scripts.sus_score responses.csv
    python -m scripts.sus_score responses.csv --first-col 2      # SUS answers start in column 2 (1-based)

The form has the 10 standard SUS statements in their original order (answers 1–5),
optionally followed by extra 1–5 questions (decision support) — they are averaged
separately. By default the SUS block starts at the first column whose answers are
all numbers 1–5 (Google Forms puts the timestamp first).

SUS per respondent: odd items (x − 1), even items (5 − x), sum × 2.5 → 0..100.
A score above 68 is above average (Sauro, 2011).
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path


def _is_likert(values) -> bool:
    try:
        return all(1 <= int(float(v)) <= 5 for v in values if v.strip())
    except ValueError:
        return False


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("csv", type=Path)
    p.add_argument("--first-col", type=int, default=None, help="1-based column of SUS statement 1")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    with args.csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    header, data = rows[0], [r for r in rows[1:] if any(c.strip() for c in r)]
    if not data:
        raise SystemExit("no responses in the file")

    columns = list(zip(*data))
    if args.first_col:
        first = args.first_col - 1
    else:
        first = next(i for i, col in enumerate(columns) if _is_likert(col))
    sus_cols = list(range(first, first + 10))
    extra_cols = [i for i in range(first + 10, len(columns)) if _is_likert(columns[i])]

    scores = []
    for r in data:
        answers = [int(float(r[i])) for i in sus_cols]
        total = sum((a - 1) if n % 2 == 0 else (5 - a) for n, a in enumerate(answers))
        scores.append(total * 2.5)

    print(f"Respondents: {len(scores)}")
    print("SUS per respondent: " + ", ".join(f"{s:.1f}" for s in scores))
    print(f"SUS mean {statistics.mean(scores):.1f}, median {statistics.median(scores):.1f}"
          + (f", SD {statistics.stdev(scores):.1f}" if len(scores) > 1 else "")
          + f", min {min(scores):.1f}, max {max(scores):.1f}")
    for n, i in enumerate(sus_cols, 1):
        vals = [int(float(r[i])) for r in data]
        print(f"  S{n:<2} mean {statistics.mean(vals):.2f}  {header[i][:70]}")
    if extra_cols:
        print("Extra questions (1–5):")
        for i in extra_cols:
            vals = [int(float(r[i])) for r in data if r[i].strip()]
            print(f"  mean {statistics.mean(vals):.2f}  {header[i][:80]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
