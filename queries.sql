-- Canned questions for `python main.py ask <name>`.
-- Each block starts with "-- name: <name>" and the next line "-- <description>".
-- Add your own the same way. Dollar questions use v_ku_dollars, which avoids
-- counting an NSF/NIH grant twice (once from USAspending, once from NSF/NIH).

-- name: summary
-- How many awards and dollars per KU entity and source (raw, before de-duplication).
SELECT entity, source, COUNT(*) AS awards, ROUND(SUM(amount)) AS dollars
FROM v_ku_awards
GROUP BY entity, source
ORDER BY entity, source;

-- name: defense_energy_departments
-- Which KU departments win the most Defense or Energy money?
SELECT CASE WHEN agency = 'Department of Defense' THEN 'Defense' ELSE 'Energy' END AS funder,
       department,
       COUNT(*)              AS awards,
       ROUND(SUM(amount))    AS dollars,
       ROUND(100.0 * SUM(amount) / SUM(SUM(amount)) OVER (PARTITION BY agency), 1) AS pct_of_funder
FROM v_ku_dollars
WHERE agency IN ('Department of Defense', 'Department of Energy')
GROUP BY agency, department
ORDER BY funder, dollars DESC;

-- name: defense_energy_subagencies
-- Defense and Energy money by sub-agency (Army, Navy, DARPA, Office of Science, ...).
SELECT agency, sub_agency, campus, COUNT(*) AS awards, ROUND(SUM(amount)) AS dollars
FROM v_ku_dollars
WHERE agency IN ('Department of Defense', 'Department of Energy')
GROUP BY agency, sub_agency, campus
ORDER BY agency, dollars DESC;

-- name: by_agency
-- Total KU dollars by federal agency (de-duplicated).
SELECT agency, COUNT(*) AS awards, ROUND(SUM(amount)) AS dollars
FROM v_ku_dollars
GROUP BY agency
ORDER BY dollars DESC;

-- name: by_year
-- KU dollars by federal fiscal year and campus (de-duplicated).
SELECT fiscal_year, campus, COUNT(*) AS awards, ROUND(SUM(amount)) AS dollars
FROM v_ku_dollars
GROUP BY fiscal_year, campus
ORDER BY fiscal_year, campus;

-- name: departments
-- All funders: dollars by department guess, and how each guess was made.
SELECT department, dept_method, COUNT(*) AS awards, ROUND(SUM(amount)) AS dollars
FROM v_ku_dollars
GROUP BY department, dept_method
ORDER BY dollars DESC;

-- name: top_pis
-- Principal investigators with the most NSF + NIH money (USAspending has no PI names).
SELECT pi_name, campus, source, COUNT(*) AS records, ROUND(SUM(amount)) AS dollars
FROM v_ku_awards
WHERE pi_name IS NOT NULL
GROUP BY pi_name, campus, source
ORDER BY dollars DESC
LIMIT 25;

-- name: unclassified_defense_energy
-- Defense/Energy awards with no department: read these and add rules to dept_rules.
SELECT agency, sub_agency, ROUND(amount) AS dollars, title
FROM v_ku_dollars
WHERE agency IN ('Department of Defense', 'Department of Energy') AND department = 'Unclassified'
ORDER BY amount DESC
LIMIT 50;

-- name: name_variants
-- Every raw name that resolved to KU, and how.
SELECT e.display_name AS entity, m.raw_name, m.method, m.score,
       (SELECT COUNT(*) FROM awards a WHERE a.recipient_name = m.raw_name) AS awards
FROM name_matches m JOIN entities e ON e.entity_id = m.entity_id
ORDER BY entity, awards DESC;

-- name: review_queue
-- Names a human should check before trusting the totals.
SELECT raw_name, normalized, entity_id, method, score, note,
       (SELECT COUNT(*) FROM awards a WHERE a.recipient_name = m.raw_name) AS awards
FROM name_matches m
WHERE needs_review = 1
ORDER BY awards DESC;

-- name: lookalikes
-- Names that mention Kansas but are kept out of KU totals, and how much money that is.
SELECT m.raw_name, COALESCE(m.note, e.display_name, 'no rule matched') AS why,
       COUNT(a.award_key) AS awards, ROUND(SUM(a.amount)) AS dollars
FROM name_matches m
JOIN awards a ON a.recipient_name = m.raw_name
LEFT JOIN entities e ON e.entity_id = m.entity_id
WHERE (m.entity_id IS NULL OR e.counts_as_ku = 0) AND m.normalized LIKE '%KANSAS%'
GROUP BY m.raw_name, why
ORDER BY dollars DESC;
