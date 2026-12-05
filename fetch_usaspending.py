"""Pull KU grants and contracts from USAspending.gov.

API docs: https://api.usaspending.gov/  (endpoint /api/v2/search/spending_by_award/)
No API key needed.

Strategy: search broadly (several name variants, each federal fiscal year,
grants and contracts separately), save every hit as raw JSON, and let
resolve.py decide later which recipients are really KU. Pulling too much
here is fine; deciding too early is what loses data.
"""
import json
from datetime import datetime, timezone

from http_util import request_json

URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"

# Each string is searched separately against recipient name / UEI.
SEARCH_TERMS = [
    "University of Kansas",
    "Kansas University",
    "Univ of Kansas",
    "KU Medical Center",
    "KU Center for Research",
]

# The API refuses to mix contract and grant codes in one request.
AWARD_GROUPS = {
    "contract": ["A", "B", "C", "D"],          # definitive contracts, POs, delivery orders, BPA calls
    "grant":    ["02", "03", "04", "05"],      # block, formula, project grants; cooperative agreements
}

COMMON_FIELDS = [
    "Award ID", "Recipient Name", "Recipient UEI", "Award Amount",
    "Awarding Agency", "Awarding Sub Agency", "Funding Agency",
    "Start Date", "End Date", "Description", "generated_internal_id",
]
EXTRA_FIELDS = {
    "contract": ["Contract Award Type"],
    "grant":    ["Award Type", "CFDA Number"],
}

PAGE_SIZE = 100


def fiscal_year_bounds(fy):
    """Federal FY 2024 runs 2023-10-01 through 2024-09-30."""
    return f"{fy - 1}-10-01", f"{fy}-09-30"


def store(conn, records, category):
    """Save raw API rows. Re-running is safe: same award = same primary key."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [(r["generated_internal_id"], category, now, json.dumps(r)) for r in records if r.get("generated_internal_id")]
    conn.executemany(
        "INSERT OR REPLACE INTO raw_usaspending (internal_id, award_category, fetched_at, json) VALUES (?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    return len(rows)


def fetch(conn, years, terms=SEARCH_TERMS):
    total = 0
    for fy in years:
        start, end = fiscal_year_bounds(fy)
        for category, codes in AWARD_GROUPS.items():
            for term in terms:
                page = 1
                while True:
                    payload = {
                        "filters": {
                            "award_type_codes": codes,
                            "recipient_search_text": [term],
                            "time_period": [{"start_date": start, "end_date": end}],
                        },
                        "fields": COMMON_FIELDS + EXTRA_FIELDS[category],
                        "page": page,
                        "limit": PAGE_SIZE,
                        "sort": "Award Amount",
                        "order": "desc",
                    }
                    reply = request_json(URL, payload=payload)
                    results = reply.get("results", [])
                    total += store(conn, results, category)
                    print(f"  USAspending FY{fy} {category:8s} '{term}' page {page}: {len(results)} rows")
                    if not reply.get("page_metadata", {}).get("hasNext"):
                        break
                    page += 1
                    if page > 100:
                        print("  ! stopped after 100 pages; narrow the search (e.g. fewer years per run)")
                        break
    print(f"USAspending: saved {total} rows (duplicates across searches collapse to one)")


def to_award(internal_id, category, record):
    """Turn one raw row into the columns of the `awards` table."""
    award_id = (record.get("Award ID") or "").strip()
    start = record.get("Start Date")
    # For grants the Award ID is the FAIN. For NSF it's the 7-digit NSF award number;
    # for NIH it's the core project number (e.g. R01CA123456). That lets us link sources.
    link_key = award_id.replace("-", "").replace(" ", "").upper() if category == "grant" and award_id else None
    return {
        "award_key": f"usaspending:{internal_id}",
        "source": "usaspending",
        "source_award_id": award_id or internal_id,
        "link_key": link_key,
        "award_category": category,
        "recipient_name": record.get("Recipient Name"),
        "recipient_uei": record.get("Recipient UEI"),
        "agency": record.get("Awarding Agency"),
        "sub_agency": record.get("Awarding Sub Agency"),
        "amount": record.get("Award Amount"),
        "start_date": start,
        "end_date": record.get("End Date"),
        "fiscal_year": fiscal_year_of(start),
        "title": record.get("Description"),
        "pi_name": None,                     # USAspending doesn't report PIs
        "program": record.get("CFDA Number") or record.get("Contract Award Type"),
        "nih_dept_type": None,
    }


def fiscal_year_of(iso_date):
    """'2023-11-15' -> 2024 (October starts the next federal fiscal year)."""
    if not iso_date:
        return None
    year, month = int(iso_date[:4]), int(iso_date[5:7])
    return year + 1 if month >= 10 else year
