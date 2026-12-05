"""Entity resolution: decide which recipient names are really KU.

Every distinct recipient name goes through these steps, strongest evidence first:

  1. manual  - you already decided it (from review-import). Never overwritten.
  2. uei     - every award under this name carries a UEI we already know is KU.
  3. rule    - after normalizing, the name matches a hand-written pattern.
  4. fuzzy   - close to a known KU name (catches typos). High scores are
               accepted; middling scores go to the review queue, uncounted.
  5. no_match

Two guards keep look-alikes out:
  * blocking: rules and fuzzy only run on names that contain the word KANSAS.
    "UNIVERSITY OF ARKANSAS" scores ~0.95 against "UNIVERSITY OF KANSAS" in
    difflib, so without this block fuzzy matching would happily accept it.
  * negatives: Kansas State, UMKC, Kansas City University, etc. are rejected
    by name before any positive rule runs.
"""
import re
from difflib import SequenceMatcher

# ---------------------------------------------------------------- normalization
TOKEN_MAP = {
    "UNIV": "UNIVERSITY", "UNIVERSTY": "UNIVERSITY", "UNIVERISTY": "UNIVERSITY", "UNV": "UNIVERSITY", "U": "UNIVERSITY",
    "CTR": "CENTER", "CNTR": "CENTER", "CENTRE": "CENTER",
    "MED": "MEDICAL", "MEDL": "MEDICAL",
    "RES": "RESEARCH", "RSRCH": "RESEARCH",
    "INST": "INSTITUTE", "INSTIT": "INSTITUTE",
    "HOSP": "HOSPITAL",
    "ASSN": "ASSOCIATION", "ASSOC": "ASSOCIATION",
    "KS": "KANSAS", "KAN": "KANSAS", "KANS": "KANSAS",
    "KU": "UNIVERSITY OF KANSAS",
    "KUMC": "UNIVERSITY OF KANSAS MEDICAL CENTER",
    "KUCR": "UNIVERSITY OF KANSAS CENTER FOR RESEARCH",
    "KUMCRI": "UNIVERSITY OF KANSAS MEDICAL CENTER RESEARCH INSTITUTE",
}
DROP_TOKENS = {"INC", "INCORPORATED", "THE", "CORP", "CORPORATION", "LLC"}

# Word-order fixes applied after token mapping, in this order.
PHRASE_FIXES = [
    (r"\bKANSAS UNIVERSITY OF\b", "UNIVERSITY OF KANSAS"),   # "Kansas, University of"
    (r"\bKANSAS UNIVERSITY\b",    "UNIVERSITY OF KANSAS"),   # "Kansas University Medical Center"
    (r"\bUNIVERSITY KANSAS\b",    "UNIVERSITY OF KANSAS"),   # "Univ Kansas"
]


def normalize(name):
    """'Univ. of Kansas Med Ctr, Inc.' -> 'UNIVERSITY OF KANSAS MEDICAL CENTER'"""
    s = (name or "").upper().replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    tokens = [TOKEN_MAP.get(t, t) for t in s.split() if t not in DROP_TOKENS]
    s = " ".join(tokens)
    for pattern, replacement in PHRASE_FIXES:
        s = re.sub(pattern, replacement, s)
    s = re.sub(r"\b(OF )+", "OF ", s)          # "UNIVERSITY OF OF KANSAS" from "U of KU"-style inputs
    return " ".join(s.split())


# ---------------------------------------------------------------- rules
NOT_KU = [
    (r"\bKANSAS STATE\b",            "Kansas State University"),
    (r"\bMISSOURI\b",                "University of Missouri system (incl. UMKC)"),
    (r"\bKANSAS CITY UNIVERSITY\b",  "Kansas City University (osteopathic medicine)"),
    (r"\bWICHITA STATE\b",           "Wichita State University"),
    (r"\bPITTSBURG STATE\b",         "Pittsburg State University"),
    (r"\bEMPORIA STATE\b",           "Emporia State University"),
    (r"\bFORT HAYS\b",               "Fort Hays State University"),
    (r"\bWASHBURN\b",                "Washburn University"),
    (r"\bKANSAS WESLEYAN\b",         "Kansas Wesleyan University"),
    (r"\bCOMMUNITY COLLEGE\b",       "a community college"),
    (r"\bSTATE OF KANSAS\b|\bKANSAS DEPARTMENT\b", "a Kansas state agency"),
]

# Normalized "official" name for each entity; also the targets for fuzzy matching.
CANONICAL = {
    "kucr":         "UNIVERSITY OF KANSAS CENTER FOR RESEARCH",
    "ku":           "UNIVERSITY OF KANSAS",
    "kumcri":       "UNIVERSITY OF KANSAS MEDICAL CENTER RESEARCH INSTITUTE",
    "kumc":         "UNIVERSITY OF KANSAS MEDICAL CENTER",
    "ku_endowment": "UNIVERSITY OF KANSAS ENDOWMENT ASSOCIATION",
    "ku_hospital":  "UNIVERSITY OF KANSAS HOSPITAL AUTHORITY",
}

FUZZY_ACCEPT = 0.93   # at or above: accept automatically
FUZZY_REVIEW = 0.80   # between REVIEW and ACCEPT: send to the review queue

LAWRENCE_SUFFIXES = {"", "LAWRENCE", "MAIN CAMPUS", "LAWRENCE CAMPUS"}


def similarity(a, b):
    """0..1. Takes the better of a plain comparison and a sorted-words comparison,
    so 'KANSAS UNIVESITY MEDICAL CENTER' still scores well against
    'UNIVERSITY OF KANSAS MEDICAL CENTER' despite the typo AND the word order."""
    plain = SequenceMatcher(None, a, b).ratio()
    sorted_words = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    return max(plain, sorted_words)


def classify_name(normalized):
    """Return (entity_id or None, method, score, needs_review, note)."""
    s = normalized

    if not re.search(r"\bKANSAS\b", s):
        note = "blocked: 'KANSAS' only inside another word (e.g. ARKANSAS)" if "KANSAS" in s else None
        return None, "no_match", None, 0, note

    for pattern, label in NOT_KU:
        if re.search(pattern, s):
            return None, "no_match", None, 0, f"look-alike: {label}"

    if "UNIVERSITY OF KANSAS" in s:
        rest = s.replace("UNIVERSITY OF KANSAS", "", 1).strip()
        if "HOSPITAL" in s or "HEALTH SYSTEM" in s:     # The University of Kansas Health System = the hospital authority
            return "ku_hospital", "rule", None, 0, None
        if "ENDOWMENT" in s:
            return "ku_endowment", "rule", None, 0, None
        if re.search(r"MEDICAL|MEDICINE|HEALTH SCIENCE", s):
            if "RESEARCH INSTITUTE" in s:
                return "kumcri", "rule", None, 0, None
            return "kumc", "rule", None, 0, None
        if "CENTER FOR RESEARCH" in s or "RESEARCH CENTER" in s:
            return "kucr", "rule", None, 0, None
        if rest in LAWRENCE_SUFFIXES:
            return "ku", "rule", None, 0, None
        # e.g. "UNIVERSITY OF KANSAS SCHOOL OF PHARMACY": almost surely KU, but have a look.
        return "ku", "rule", None, 1, f"KU name with unrecognized suffix: '{rest}'"

    # Contains KANSAS but none of the rules fired: try fuzzy matching for typos.
    best_id, best_score = None, 0.0
    for entity_id, canonical in CANONICAL.items():
        score = similarity(s, canonical)
        if score > best_score:
            best_id, best_score = entity_id, score
    best_score = round(best_score, 3)
    if best_score >= FUZZY_ACCEPT:
        return best_id, "fuzzy", best_score, 0, None
    if best_score >= FUZZY_REVIEW:
        return None, "fuzzy", best_score, 1, f"possible match: {best_id}"
    return None, "no_match", best_score, 0, None


# ---------------------------------------------------------------- the pipeline
def learn_ueis(conn):
    """Record UEIs seen on confidently matched names, so later spellings can match by UEI.

    Real data is messy here: NIH files KU Lawrence projects under the Center
    for Research's UEI, so one UEI can sit on names we resolved to 'ku' and
    to 'kucr'. We still learn it when every entity using it is a counted KU
    entity on the SAME campus, and pick the one with the most awards.
    A UEI shared across campuses, or with a non-KU entity, is never learned.
    """
    rows = conn.execute("""
        SELECT a.recipient_uei AS uei, m.entity_id, e.campus, e.counts_as_ku, COUNT(*) AS n
        FROM awards a
        JOIN name_matches m ON m.raw_name = a.recipient_name
        JOIN entities e     ON e.entity_id = m.entity_id
        WHERE a.recipient_uei IS NOT NULL AND a.recipient_uei <> ''
          AND m.needs_review = 0 AND m.method IN ('manual', 'rule')
        GROUP BY a.recipient_uei, m.entity_id
    """).fetchall()
    by_uei = {}
    for r in rows:
        by_uei.setdefault(r["uei"], []).append(r)

    learned = []
    for uei, group in by_uei.items():
        campuses = {r["campus"] for r in group}
        if len(campuses) == 1 and all(r["counts_as_ku"] for r in group):
            best = max(group, key=lambda r: r["n"])
            learned.append((uei, best["entity_id"]))
    conn.executemany("INSERT OR IGNORE INTO entity_ueis (uei, entity_id) VALUES (?, ?)", learned)
    return len(learned)


def uei_entity_for_name(conn, raw_name):
    """If all of a name's awards carry UEIs that point to one entity, return it."""
    rows = conn.execute("""
        SELECT DISTINCT a.recipient_uei, u.entity_id
        FROM awards a LEFT JOIN entity_ueis u ON u.uei = a.recipient_uei
        WHERE a.recipient_name = ?
    """, (raw_name,)).fetchall()
    entities = {r["entity_id"] for r in rows}
    if len(entities) == 1 and None not in entities:
        return entities.pop()
    return None


def resolve_all(conn):
    names = [r[0] for r in conn.execute(
        "SELECT DISTINCT recipient_name FROM awards WHERE recipient_name IS NOT NULL")]
    manual = {r[0] for r in conn.execute("SELECT raw_name FROM name_matches WHERE method = 'manual'")}

    def save(raw, norm, entity, method, score, review, note):
        conn.execute("""
            INSERT OR REPLACE INTO name_matches (raw_name, normalized, entity_id, method, score, needs_review, note)
            VALUES (?, ?, ?, ?, ?, ?, ?)""", (raw, norm, entity, method, score, review, note))

    # Pass 1: rules and fuzzy.
    for raw in names:
        if raw not in manual:
            save(raw, normalize(raw), *classify_name(normalize(raw)))

    # Pass 2: learn UEIs from confident matches, then use them on everything else.
    learned = learn_ueis(conn)
    for raw in names:
        if raw in manual:
            continue
        current = conn.execute("SELECT entity_id, needs_review, method FROM name_matches WHERE raw_name = ?", (raw,)).fetchone()
        if current["entity_id"] is not None and not current["needs_review"]:
            continue
        entity = uei_entity_for_name(conn, raw)
        if entity:
            save(raw, normalize(raw), entity, "uei", None, 0, f"UEI matches {entity} (name alone was '{current['method']}')")
    conn.commit()

    summary = conn.execute("""
        SELECT method, COUNT(*) AS names, SUM(entity_id IS NOT NULL) AS matched, SUM(needs_review) AS review
        FROM name_matches GROUP BY method ORDER BY method""").fetchall()
    print(f"Entity resolution: {len(names)} distinct names, {learned} UEIs learned")
    for r in summary:
        print(f"  {r['method']:9s} {r['names']:5d} names  {r['matched']:5d} matched  {r['review']:4d} to review")
