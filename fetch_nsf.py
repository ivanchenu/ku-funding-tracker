"""Pull Kansas awards from the NSF Award Search API.

API docs: https://resources.research.gov/common/webapi/awardapisearch-v1.htm
No API key needed. Max 25 results per page; `offset` is 1-based.

We ask for every NSF award to an organization in Kansas, one fiscal year at
a time, and let resolve.py pick out the KU ones. That way a misspelled KU
name still gets pulled in instead of silently missed.
"""
import json
from datetime import datetime, timezone

from http_util import request_json
from fetch_usaspending import fiscal_year_of

URL = "https://api.nsf.gov/services/v1/awards.json"
PAGE_SIZE = 25

PRINT_FIELDS = ",".join([
    "id", "title", "agency", "awardeeName", "awardeeStateCode", "awardeeCity",
    "ueiNumber", "fundsObligatedAmt", "estimatedTotalAmt",
    "date", "startDate", "expDate",
    "piFirstName", "piLastName", "fundProgramName", "primaryProgram",
])


def us_date_to_iso(value):
    """NSF uses mm/dd/yyyy; convert to yyyy-mm-dd so dates sort properly."""
    if not value:
        return None
    month, day, year = value.split("/")
    return f"{year}-{int(month):02d}-{int(day):02d}"


def store(conn, records):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [(r["id"], now, json.dumps(r)) for r in records if r.get("id")]
    conn.executemany("INSERT OR REPLACE INTO raw_nsf (award_id, fetched_at, json) VALUES (?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def fetch(conn, years, state="KS"):
    total = 0
    for fy in years:
        offset = 1
        while True:
            params = {
                "awardeeStateCode": state,
                "dateStart": f"10/01/{fy - 1}",   # award date within the fiscal year
                "dateEnd": f"09/30/{fy}",
                "printFields": PRINT_FIELDS,
                "rpp": PAGE_SIZE,
                "offset": offset,
            }
            reply = request_json(URL, params=params)
            body = reply.get("response", {})
            if body.get("serviceNotification"):
                raise RuntimeError(f"NSF API error: {body['serviceNotification']}")
            awards = body.get("award", [])
            total += store(conn, awards)
            print(f"  NSF FY{fy} offset {offset}: {len(awards)} rows")
            if len(awards) < PAGE_SIZE:
                break
            offset += PAGE_SIZE
    print(f"NSF: saved {total} rows")


def to_award(record):
    start = us_date_to_iso(record.get("startDate"))
    pi = " ".join(p for p in [record.get("piFirstName"), record.get("piLastName")] if p) or None
    amount = record.get("fundsObligatedAmt")
    return {
        "award_key": f"nsf:{record['id']}",
        "source": "nsf",
        "source_award_id": record["id"],
        "link_key": record["id"],            # same number USAspending uses as the FAIN
        "award_category": "grant",
        "recipient_name": record.get("awardeeName"),
        "recipient_uei": record.get("ueiNumber"),
        "agency": "National Science Foundation",
        "sub_agency": "National Science Foundation",
        "amount": float(amount) if amount else None,   # obligated to date
        "start_date": start,
        "end_date": us_date_to_iso(record.get("expDate")),
        "fiscal_year": fiscal_year_of(start),
        "title": record.get("title"),
        "pi_name": pi,
        "program": record.get("fundProgramName") or record.get("primaryProgram"),
        "nih_dept_type": None,
    }
