"""KU research funding tracker: command-line entry point.

    python main.py init                          create ku_funding.db
    python main.py fetch --years 2020-2025       pull USAspending, NSF and NIH (add --source nih to pick one)
    python main.py build                         clean, resolve names, link sources, assign departments
    python main.py ask --list                    list canned questions
    python main.py ask defense_energy_departments
    python main.py sql "SELECT ... FROM v_ku_dollars ..."
    python main.py review-export review.csv      names that need a human decision
    python main.py review-import review.csv      apply your decisions, then run build again
    python main.py demo                          run everything offline on bundled sample data

Use --db path/to/file.db with any command to work on a different database.
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

import build
import db
import fetch_nih
import fetch_nsf
import fetch_usaspending
import resolve

HERE = Path(__file__).parent


# ---------------------------------------------------------------- helpers
def parse_years(text):
    """'2020-2025' -> [2020, ..., 2025];  '2019,2022' -> [2019, 2022]"""
    years = []
    for part in text.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            years.extend(range(int(lo), int(hi) + 1))
        else:
            years.append(int(part))
    return years


def load_queries():
    """Read queries.sql into {name: (description, sql)}."""
    queries = {}
    for block in re.split(r"^-- name: ", (HERE / "queries.sql").read_text(), flags=re.M)[1:]:
        name, _, rest = block.partition("\n")
        lines = rest.splitlines()
        description = lines[0].lstrip("- ").strip() if lines else ""
        queries[name.strip()] = (description, "\n".join(lines[1:]).strip())
    return queries


def print_rows(cursor, max_width=60):
    rows = cursor.fetchall()
    if not rows:
        print("(no rows)")
        return
    headers = [d[0] for d in cursor.description]

    def fmt(v):
        if v is None:
            return ""
        if isinstance(v, float):
            return f"{v:,.0f}" if abs(v) >= 100 else f"{v:g}"
        if isinstance(v, int) and abs(v) >= 10000 and not (1900 < v < 2100):
            return f"{v:,}"
        s = str(v)
        return s if len(s) <= max_width else s[: max_width - 1] + "…"

    table = [[fmt(v) for v in row] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in table)) for i, h in enumerate(headers)]
    numeric = [all(re.fullmatch(r"-?[\d,.]*", r[i]) for r in table) for i in range(len(headers))]
    line = lambda cells: "  ".join(c.rjust(w) if n else c.ljust(w) for c, w, n in zip(cells, widths, numeric))
    print(line(headers))
    print("  ".join("-" * w for w in widths))
    for r in table:
        print(line(r))
    print(f"({len(rows)} rows)")


# ---------------------------------------------------------------- commands
def cmd_init(conn, args):
    db.init_db(conn)
    print(f"Database ready: {args.db}")


def cmd_fetch(conn, args):
    db.init_db(conn)
    years = parse_years(args.years)
    sources = ["usaspending", "nsf", "nih"] if args.source == "all" else [args.source]
    for source in sources:
        print(f"Fetching {source} for FY {years[0]}–{years[-1]} ...")
        {"usaspending": fetch_usaspending, "nsf": fetch_nsf, "nih": fetch_nih}[source].fetch(conn, years)
    print("Done. Now run: python main.py build")


def cmd_build(conn, args):
    db.init_db(conn)
    build.build_awards(conn)
    resolve.resolve_all(conn)
    build.link_sources(conn)
    build.assign_departments(conn)
    review = conn.execute("SELECT COUNT(*) FROM name_matches WHERE needs_review = 1").fetchone()[0]
    if review:
        print(f"\n{review} names need review: python main.py ask review_queue")


def cmd_ask(conn, args):
    queries = load_queries()
    if args.list or not args.name:
        for name, (desc, _) in queries.items():
            print(f"  {name:28s} {desc}")
        return
    if args.name not in queries:
        sys.exit(f"Unknown question '{args.name}'. Try: python main.py ask --list")
    desc, sql = queries[args.name]
    print(f"# {desc}\n")
    cursor = conn.execute(sql)
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([d[0] for d in cursor.description])
            writer.writerows(cursor.fetchall())
        print(f"Saved to {args.csv}")
    else:
        print_rows(cursor)


def cmd_sql(conn, args):
    print_rows(conn.execute(args.query))


def cmd_review_export(conn, args):
    rows = conn.execute("""
        SELECT m.raw_name, m.normalized, m.entity_id AS current_entity, m.method, m.score, m.note,
               COUNT(a.award_key) AS awards, ROUND(SUM(a.amount)) AS dollars
        FROM name_matches m JOIN awards a ON a.recipient_name = m.raw_name
        WHERE m.needs_review = 1
           OR (m.entity_id IS NULL AND m.normalized LIKE '%KANSAS%' AND m.note IS NULL)
        GROUP BY m.raw_name ORDER BY dollars DESC""").fetchall()
    with open(args.path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["raw_name", "normalized", "current_entity", "method", "score", "note",
                         "awards", "dollars", "decision"])
        for r in rows:
            writer.writerow(list(r) + [""])
    ids = ", ".join(r[0] for r in conn.execute("SELECT entity_id FROM entities"))
    print(f"Wrote {len(rows)} names to {args.path}.")
    print(f"Fill the 'decision' column with an entity_id ({ids}) or NOT_KU, leave blank to skip,")
    print(f"then run: python main.py review-import {args.path}")


def cmd_review_import(conn, args):
    valid = {r[0] for r in conn.execute("SELECT entity_id FROM entities")}
    applied = 0
    with open(args.path, newline="") as f:
        for row in csv.DictReader(f):
            decision = (row.get("decision") or "").strip()
            if not decision:
                continue
            entity = None if decision.upper() == "NOT_KU" else decision
            if entity is not None and entity not in valid:
                print(f"  skipping '{row['raw_name']}': unknown entity '{decision}'")
                continue
            conn.execute("""
                INSERT OR REPLACE INTO name_matches (raw_name, normalized, entity_id, method, score, needs_review, note)
                VALUES (?, ?, ?, 'manual', NULL, 0, 'reviewed by hand')""",
                (row["raw_name"], resolve.normalize(row["raw_name"]), entity))
            applied += 1
    conn.commit()
    print(f"Applied {applied} decisions. Run 'python main.py build' to refresh links and departments.")


def cmd_demo(conn, args):
    """Load the bundled sample responses (no network) and run the full pipeline."""
    db.init_db(conn)
    fixtures = HERE / "sample_data"
    usa = json.loads((fixtures / "usaspending_sample.json").read_text())
    for category in ("grant", "contract"):
        fetch_usaspending.store(conn, usa[category]["results"], category)
    fetch_nsf.store(conn, json.loads((fixtures / "nsf_sample.json").read_text())["response"]["award"])
    fetch_nih.store(conn, json.loads((fixtures / "nih_sample.json").read_text())["results"])
    print("Loaded sample data (synthetic records shaped like the real API replies).\n")
    cmd_build(conn, args)
    for name in ("name_variants", "lookalikes", "defense_energy_departments"):
        print()
        args.name, args.list, args.csv = name, False, None
        cmd_ask(conn, args)


def main(argv=None):
    parser = argparse.ArgumentParser(description="KU research funding tracker")
    parser.add_argument("--db", default=str(db.DEFAULT_DB), help="SQLite file (default: ku_funding.db)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init").set_defaults(func=cmd_init)

    p = sub.add_parser("fetch")
    p.add_argument("--years", default="2020-2025", help="federal fiscal years, e.g. 2020-2025 or 2019,2023")
    p.add_argument("--source", default="all", choices=["all", "usaspending", "nsf", "nih"])
    p.set_defaults(func=cmd_fetch)

    sub.add_parser("build").set_defaults(func=cmd_build)

    p = sub.add_parser("ask")
    p.add_argument("name", nargs="?")
    p.add_argument("--list", action="store_true")
    p.add_argument("--csv", help="save the answer to a CSV file instead of printing")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("sql")
    p.add_argument("query")
    p.set_defaults(func=cmd_sql)

    p = sub.add_parser("review-export")
    p.add_argument("path")
    p.set_defaults(func=cmd_review_export)

    p = sub.add_parser("review-import")
    p.add_argument("path")
    p.set_defaults(func=cmd_review_import)

    p = sub.add_parser("demo")
    p.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    if args.command == "demo" and args.db == str(db.DEFAULT_DB):
        args.db = str(HERE / "demo.db")
        Path(args.db).unlink(missing_ok=True)
    conn = db.connect(args.db)
    try:
        args.func(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
