"""Database helpers: open the SQLite file and create tables + seed data."""
import sqlite3
from pathlib import Path

HERE = Path(__file__).parent
DEFAULT_DB = HERE / "ku_funding.db"

# The KU organizations we track, plus look-alikes we deliberately keep out
# of KU totals (counts_as_ku = 0). Edit counts_as_ku if you decide otherwise.
ENTITIES = [
    # entity_id,     display name,                                        campus,     counts_as_ku
    ("kucr",         "KU Center for Research (Lawrence)",                 "Lawrence", 1),
    ("ku",           "University of Kansas (Lawrence)",                   "Lawrence", 1),
    ("kumcri",       "KU Medical Center Research Institute",              "KUMC",     1),
    ("kumc",         "University of Kansas Medical Center",               "KUMC",     1),
    ("ku_endowment", "KU Endowment Association (affiliate)",              None,       0),
    ("ku_hospital",  "University of Kansas Hospital Authority (separate legal entity)", "KUMC", 0),
]

# Starter keyword rules for guessing a department from an award's title or
# description. These are guesses: open the dept_rules table (or this list),
# look at what lands in 'Unclassified', and add rules for your school.
DEPT_RULES = [
    # pattern (regex),                                                     department,                          priority
    (r"ice sheet|glacier|cresis|polar|sea ice|ice-penetrating",           "CReSIS (Remote Sensing / Ice Sheets)", 10),
    (r"radar|antenna|\brf\b|microwave|electromagnetic|lidar",            "Electrical Eng. & Computer Science",  20),
    (r"cyber|software|network|wireless|machine learning|artificial intelligence|\bai\b|computing|quantum comput", "Electrical Eng. & Computer Science", 30),
    (r"aerospace|aircraft|unmanned|\buas\b|\buav\b|flight|airframe|hypersonic", "Aerospace Engineering",          20),
    (r"composite|structur|bridge|concrete|pavement|seismic retrofit",     "Civil, Environmental & Arch. Eng.",   40),
    (r"catalys|biofuel|biomass|combustion|petroleum|fuel cell|battery|electrolyte|hydrogen", "Chemical & Petroleum Engineering", 30),
    (r"geolog|subsurface|reservoir|carbon (capture|storage|sequestration)|aquifer|groundwater|seismolog", "Kansas Geological Survey / Geology", 30),
    (r"neutrino|quark|particle physics|nuclear physics|plasma|astrophys|cosmolog|collider|lhc|cms experiment", "Physics & Astronomy", 30),
    (r"vaccine|formulation|drug delivery|pharmaceut|protein stability|bioanalytic", "Pharmaceutical Chemistry / Higuchi Biosciences", 40),
    (r"medicinal chem|drug discovery|small molecule|synthesis of",        "Medicinal Chemistry",                 45),
    (r"cancer|tumor|oncolog|leukemia|carcinoma",                         "KU Cancer Center (KUMC)",             50),
    (r"alzheimer|dementia|neurodegenerat",                               "KU Alzheimer's Disease Research Center (KUMC)", 50),
    (r"autism|developmental disabilit|intellectual disabilit|child development|early childhood", "Life Span Institute", 50),
    (r"biodiversity|species|taxonom|phylogen|museum|specimen",            "Biodiversity Institute",              60),
    (r"traumatic brain|\btbi\b|ptsd|veteran|warfighter|soldier|military health", "Health / Military Medicine research", 60),
    (r"chemistr|chemical|spectroscop|molecul",                           "Chemistry",                           80),
    (r"materials?|nanomaterial|polymer|metal|alloy|thin film",            "Materials (Engineering / Chemistry)", 85),
]


def connect(db_path=DEFAULT_DB):
    """Open the database; rows come back as dict-like sqlite3.Row objects."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    """Create tables (safe to run more than once) and seed entities + rules."""
    conn.executescript((HERE / "schema.sql").read_text())
    conn.executemany(
        "INSERT OR IGNORE INTO entities (entity_id, display_name, campus, counts_as_ku) VALUES (?, ?, ?, ?)",
        ENTITIES,
    )
    # Only seed rules on a fresh database so your own edits are never overwritten.
    if conn.execute("SELECT COUNT(*) FROM dept_rules").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO dept_rules (pattern, department, priority) VALUES (?, ?, ?)",
            DEPT_RULES,
        )
    conn.commit()
