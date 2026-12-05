"""Turn raw API rows into the `awards` table, link sources, and assign departments."""
import json
import re

import fetch_nih
import fetch_nsf
import fetch_usaspending

AWARD_COLUMNS = [
    "award_key", "source", "source_award_id", "link_key", "award_category",
    "recipient_name", "recipient_uei", "agency", "sub_agency", "amount",
    "start_date", "end_date", "fiscal_year", "title", "pi_name", "program", "nih_dept_type",
]


def build_awards(conn):
    """Rebuild `awards` from scratch out of the raw tables (cheap, and always consistent)."""
    conn.execute("DELETE FROM award_departments")
    conn.execute("DELETE FROM award_links")
    conn.execute("DELETE FROM awards")

    rows = []
    for internal_id, category, raw in conn.execute("SELECT internal_id, award_category, json FROM raw_usaspending"):
        rows.append(fetch_usaspending.to_award(internal_id, category, json.loads(raw)))
    for (raw,) in conn.execute("SELECT json FROM raw_nsf"):
        rows.append(fetch_nsf.to_award(json.loads(raw)))
    for (raw,) in conn.execute("SELECT json FROM raw_nih"):
        rows.append(fetch_nih.to_award(json.loads(raw)))

    placeholders = ", ".join("?" for _ in AWARD_COLUMNS)
    conn.executemany(
        f"INSERT INTO awards ({', '.join(AWARD_COLUMNS)}) VALUES ({placeholders})",
        [[r[c] for c in AWARD_COLUMNS] for r in rows],
    )
    conn.commit()
    counts = dict(conn.execute("SELECT source, COUNT(*) FROM awards GROUP BY source").fetchall())
    print(f"Awards table: {counts}")


def link_sources(conn):
    """Join each USAspending grant to the NSF / NIH records with the same FAIN."""
    conn.execute("DELETE FROM award_links")
    conn.execute("""
        INSERT OR IGNORE INTO award_links (usaspending_key, other_key)
        SELECT u.award_key, o.award_key
        FROM awards u
        JOIN awards o ON o.link_key = u.link_key AND o.source IN ('nsf', 'nih')
        WHERE u.source = 'usaspending' AND u.link_key IS NOT NULL
    """)
    conn.commit()
    n = conn.execute("SELECT COUNT(DISTINCT usaspending_key) FROM award_links").fetchone()[0]
    print(f"Linked {n} USAspending awards to NSF/NIH records")


def assign_departments(conn):
    """Best-guess KU department for each award.

    1. NIH records carry NIH's own department category (dept_type): use it.
       A USAspending award linked to an NIH project inherits it.
    2. Otherwise match dept_rules keywords against the title / description
       (plus linked NSF titles and programs). Lowest priority number wins.
    3. Otherwise 'Unclassified'. Keep an eye on how big that bucket is.
    """
    rules = [(re.compile(r["pattern"], re.I), r["department"], r["rule_id"])
             for r in conn.execute("SELECT * FROM dept_rules ORDER BY priority, rule_id")]

    awards = conn.execute("""
        SELECT a.award_key, a.title, a.program, a.nih_dept_type,
               (SELECT o.nih_dept_type FROM award_links l JOIN awards o ON o.award_key = l.other_key
                 WHERE l.usaspending_key = a.award_key AND o.nih_dept_type IS NOT NULL LIMIT 1) AS linked_dept,
               (SELECT GROUP_CONCAT(o.title || ' ' || COALESCE(o.program, ''), ' ')
                  FROM award_links l JOIN awards o ON o.award_key = l.other_key
                 WHERE l.usaspending_key = a.award_key) AS linked_text
        FROM awards a
    """).fetchall()

    out = []
    for a in awards:
        dept = a["nih_dept_type"] or a["linked_dept"]
        if dept:
            out.append((a["award_key"], dept.title(), "nih_dept_type", "NIH dept_type"))
            continue
        text = " ".join(filter(None, [a["title"], a["program"], a["linked_text"]]))
        for pattern, department, rule_id in rules:
            if pattern.search(text):
                out.append((a["award_key"], department, "keyword", f"rule {rule_id}: {pattern.pattern}"))
                break
        else:
            out.append((a["award_key"], "Unclassified", "unclassified", None))

    conn.execute("DELETE FROM award_departments")
    conn.executemany(
        "INSERT INTO award_departments (award_key, department, method, evidence) VALUES (?, ?, ?, ?)", out)
    conn.commit()
    by_method = dict(conn.execute("SELECT method, COUNT(*) FROM award_departments GROUP BY method").fetchall())
    print(f"Departments assigned: {by_method}")
