"""Pull Kansas projects from NIH RePORTER (API v2).

API docs: https://api.reporter.nih.gov/
No API key needed. Up to 500 results per request; offset can't go past
14,999, so we query one fiscal year at a time. NIH asks for at most one
request per second (http_util waits for you).

Each RePORTER record is one project in one fiscal year, and award_amount is
that year's money, so a 5-year R01 shows up as 5 rows.
"""
import json
import re
from datetime import datetime, timezone

from http_util import request_json

URL = "https://api.reporter.nih.gov/v2/projects/search"
PAGE_SIZE = 500
MAX_OFFSET = 14999


def store(conn, records):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [(r["appl_id"], now, json.dumps(r)) for r in records if r.get("appl_id")]
    conn.executemany("INSERT OR REPLACE INTO raw_nih (appl_id, fetched_at, json) VALUES (?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def fetch(conn, years, state="KS"):
    total = 0
    for fy in years:
        offset = 0
        while True:
            # No include_fields: we get every field, which keeps this robust
            # if NIH renames one. 500 rows is still a small download.
            payload = {
                "criteria": {"org_states": [state], "fiscal_years": [fy]},
                "offset": offset,
                "limit": PAGE_SIZE,
            }
            reply = request_json(URL, payload=payload)
            results = reply.get("results", [])
            expected = reply.get("meta", {}).get("total", 0)
            total += store(conn, results)
            print(f"  NIH FY{fy} offset {offset}: {len(results)} of {expected}")
            offset += PAGE_SIZE
            if len(results) < PAGE_SIZE or offset >= expected:
                break
            if offset > MAX_OFFSET:
                print("  ! hit NIH's 15,000-record limit; split this year further (e.g. by agency)")
                break
    print(f"NIH: saved {total} rows")


CORE_PROJECT = re.compile(r"^\d?([A-Z][A-Z0-9]{2}[A-Z]{2}\d{6})")


def core_project_num(record):
    """'5R01CA123456-05' -> 'R01CA123456'. USAspending uses this as the FAIN."""
    if record.get("core_project_num"):
        return record["core_project_num"].upper()
    match = CORE_PROJECT.match((record.get("project_num") or "").upper())
    return match.group(1) if match else None


def to_award(record):
    org = record.get("organization") or {}
    ic = record.get("agency_ic_admin") or {}
    pis = record.get("principal_investigators") or []
    contact = next((p for p in pis if p.get("is_contact_pi")), pis[0] if pis else {})
    ueis = org.get("org_ueis") or []
    dept = (org.get("dept_type") or "").strip()
    return {
        "award_key": f"nih:{record['appl_id']}",
        "source": "nih",
        "source_award_id": record.get("project_num") or str(record["appl_id"]),
        "link_key": core_project_num(record),
        "award_category": "grant",
        "recipient_name": org.get("org_name"),
        "recipient_uei": org.get("primary_uei") or (ueis[0] if ueis else None),
        "agency": "Department of Health and Human Services",
        "sub_agency": ic.get("name") or ic.get("abbreviation"),
        "amount": record.get("award_amount"),         # this fiscal year only
        "start_date": (record.get("project_start_date") or "")[:10] or None,
        "end_date": (record.get("project_end_date") or "")[:10] or None,
        "fiscal_year": record.get("fiscal_year"),
        "title": record.get("project_title"),
        "pi_name": contact.get("full_name"),
        "program": record.get("activity_code"),
        "nih_dept_type": dept if dept and dept.upper() not in ("NONE", "NULL") else None,
    }
