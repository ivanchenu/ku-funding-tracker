-- KU research funding tracker: database schema (SQLite)
--
-- Layout
--   raw_*          one table per source, the API record as JSON plus a few columns
--   awards         one cleaned row per award per source (built from raw_*)
--   entities       the KU organizations we care about (and look-alikes we reject)
--   name_matches   every recipient name we've seen and which entity it resolved to
--   award_links    USAspending awards joined to the matching NSF / NIH record
--   dept_rules     editable keyword rules for guessing a KU department
--   award_departments  the department assigned to each award, and how

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- raw data
CREATE TABLE IF NOT EXISTS raw_usaspending (
    internal_id    TEXT PRIMARY KEY,      -- generated_internal_id, unique per award
    award_category TEXT NOT NULL,         -- 'grant' or 'contract'
    fetched_at     TEXT NOT NULL,
    json           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_nsf (
    award_id   TEXT PRIMARY KEY,          -- 7-digit NSF award number
    fetched_at TEXT NOT NULL,
    json       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_nih (
    appl_id    INTEGER PRIMARY KEY,       -- one row per project per fiscal year
    fetched_at TEXT NOT NULL,
    json       TEXT NOT NULL
);

-- ---------------------------------------------------------------- cleaned awards
CREATE TABLE IF NOT EXISTS awards (
    award_key        TEXT PRIMARY KEY,    -- e.g. 'usaspending:CONT_AWD_...', 'nsf:2112345', 'nih:10912345'
    source           TEXT NOT NULL CHECK (source IN ('usaspending', 'nsf', 'nih')),
    source_award_id  TEXT NOT NULL,
    link_key         TEXT,                -- shared ID used to join sources (FAIN / NSF id / NIH core project)
    award_category   TEXT,                -- 'grant' or 'contract'
    recipient_name   TEXT,
    recipient_uei    TEXT,
    agency           TEXT,                -- e.g. 'Department of Defense'
    sub_agency       TEXT,                -- e.g. 'Department of the Navy', 'National Cancer Institute'
    amount           REAL,                -- see README: meaning differs by source
    start_date       TEXT,                -- ISO yyyy-mm-dd
    end_date         TEXT,
    fiscal_year      INTEGER,             -- federal FY of start_date (NIH: the record's own FY)
    title            TEXT,
    pi_name          TEXT,
    program          TEXT,                -- NSF program / assistance listing
    nih_dept_type    TEXT                 -- NIH's own department category, when present
);
CREATE INDEX IF NOT EXISTS idx_awards_link   ON awards(link_key);
CREATE INDEX IF NOT EXISTS idx_awards_name   ON awards(recipient_name);
CREATE INDEX IF NOT EXISTS idx_awards_agency ON awards(agency);

-- ---------------------------------------------------------------- entity resolution
CREATE TABLE IF NOT EXISTS entities (
    entity_id    TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    campus       TEXT,                    -- 'Lawrence', 'KUMC', or NULL
    counts_as_ku INTEGER NOT NULL DEFAULT 1   -- 0 = affiliated or look-alike, left out of KU totals
);

CREATE TABLE IF NOT EXISTS entity_ueis (     -- learned automatically; you can add rows by hand
    uei       TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL REFERENCES entities(entity_id)
);

CREATE TABLE IF NOT EXISTS name_matches (
    raw_name     TEXT PRIMARY KEY,
    normalized   TEXT NOT NULL,
    entity_id    TEXT REFERENCES entities(entity_id),   -- NULL = not KU
    method       TEXT NOT NULL,           -- 'manual', 'uei', 'rule', 'fuzzy', 'no_match'
    score        REAL,                    -- fuzzy similarity, 0..1
    needs_review INTEGER NOT NULL DEFAULT 0,
    note         TEXT
);

-- ---------------------------------------------------------------- cross-source links
CREATE TABLE IF NOT EXISTS award_links (
    usaspending_key TEXT NOT NULL REFERENCES awards(award_key),
    other_key       TEXT NOT NULL REFERENCES awards(award_key),
    PRIMARY KEY (usaspending_key, other_key)
);

-- ---------------------------------------------------------------- departments
CREATE TABLE IF NOT EXISTS dept_rules (
    rule_id    INTEGER PRIMARY KEY,
    pattern    TEXT NOT NULL,             -- Python regex, matched case-insensitively
    department TEXT NOT NULL,
    priority   INTEGER NOT NULL DEFAULT 100   -- lower number wins
);

CREATE TABLE IF NOT EXISTS award_departments (
    award_key  TEXT PRIMARY KEY REFERENCES awards(award_key),
    department TEXT NOT NULL,
    method     TEXT NOT NULL,             -- 'nih_dept_type', 'keyword', 'unclassified'
    evidence   TEXT                       -- which rule or field produced it
);

-- ---------------------------------------------------------------- views
-- Awards whose recipient resolved to a KU entity.
CREATE VIEW IF NOT EXISTS v_ku_awards AS
SELECT a.*, e.entity_id, e.display_name AS entity, e.campus
FROM awards a
JOIN name_matches m ON m.raw_name = a.recipient_name
JOIN entities e     ON e.entity_id = m.entity_id
WHERE e.counts_as_ku = 1;

-- Dollar totals without double counting: NSF and NIH grants also appear in
-- USAspending, so an NSF/NIH row is kept only when it has no USAspending twin.
CREATE VIEW IF NOT EXISTS v_ku_dollars AS
SELECT k.*, COALESCE(d.department, 'Unclassified') AS department, d.method AS dept_method
FROM v_ku_awards k
LEFT JOIN award_departments d ON d.award_key = k.award_key
WHERE k.source = 'usaspending'
   OR NOT EXISTS (SELECT 1 FROM award_links l WHERE l.other_key = k.award_key);
