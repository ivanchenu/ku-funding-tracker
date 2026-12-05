# KU Research Funding Tracker

Pulls federal grants and contracts awarded to the University of Kansas from **USAspending.gov**, **NSF** and **NIH RePORTER** into one SQLite database. It then resolves KU's many name variants into a few entities so you can answer questions like *"Which KU departments win the most defense or energy money?"*

Pure Python 3.9+ standard library: nothing to `pip install`.

## Quick start

```bash
python main.py demo                     # offline run on bundled sample data (about 1 second)
python -m unittest discover tests       # 12 tests

python main.py init
python main.py fetch --years 2021-2025  # real data; USAspending is the slow one
python main.py build
python main.py ask --list
python main.py ask defense_energy_departments
python main.py ask review_queue         # check this before trusting totals
```

Run a single source with `--source nsf`, and write any answer to a spreadsheet with `ask <name> --csv out.csv`. You can also run your own SQL: `python main.py sql "SELECT * FROM v_ku_dollars LIMIT 5"`.

## How it works

```
fetch ──► raw_usaspending / raw_nsf / raw_nih    (API replies saved as JSON, re-runs are safe)
build ──► awards                                  (one cleaned row per award per source)
      ──► name_matches  (entity resolution)       (which recipient names are KU?)
      ──► award_links                             (USAspending grant ↔ NSF/NIH record, by FAIN)
      ──► award_departments                       (best-guess department)
ask   ──► v_ku_dollars                            (KU only, no double counting)
```

| File | What it does |
|---|---|
| `fetch_usaspending.py` | Searches 5 name variants × each fiscal year × grants/contracts (the API won't mix the two). |
| `fetch_nsf.py` | Gets *every* NSF award in Kansas, then lets resolution decide. That way misspellings don't slip past. |
| `fetch_nih.py` | Gets every NIH project in Kansas, one fiscal year at a time (NIH caps a search at 15,000 rows). |
| `resolve.py` | Entity resolution. Start here. |
| `build.py` | Cleaning, cross-source linking, department assignment. |
| `queries.sql` | The canned questions. Add your own `-- name:` blocks. |
| `schema.sql` | Tables and views. |

## Entity resolution

Each distinct recipient name is resolved once, with the strongest evidence tried first:

1. **manual**: a decision you made with `review-export` / `review-import`. Rebuilds never overwrite it.
2. **uei**: every award under the name carries a UEI already tied to a KU entity. This is how `CENTER FOR RESEARCH INC` (no "Kansas" anywhere in the name) still lands on KUCR.
3. **rule**: the name is normalized (`Univ. of Kansas Med Ctr, Inc.` → `UNIVERSITY OF KANSAS MEDICAL CENTER`), then hand-written patterns are applied.
4. **fuzzy**: similarity to a known KU name, for typos. A score of 0.93 or higher is accepted. A score from 0.80 to 0.93 goes to the review queue and is **not counted** until you decide.

Two guards keep look-alikes out, and the tests check both:

- **Blocking.** Rules and fuzzy matching only run on names containing the word KANSAS. Without this, `UNIVERSITY OF ARKANSAS` scores 0.95 against `UNIVERSITY OF KANSAS`.
- **Negatives.** Kansas State, UMKC (`University of Missouri–Kansas City`), Kansas City University, Wichita State and others are rejected before any positive rule runs.

Entities, set in `db.py`:

| entity_id | counted as KU? |
|---|---|
| `kucr`: KU Center for Research (Lawrence's research corporation) | yes |
| `ku`: University of Kansas (Lawrence) | yes |
| `kumcri`: KU Medical Center Research Institute | yes |
| `kumc`: KU Medical Center | yes |
| `ku_endowment`: KU Endowment Association | no (affiliate) |
| `ku_hospital`: KU Hospital Authority / KU Health System | no (a separate legal entity) |

To count an affiliate, flip it: `UPDATE entities SET counts_as_ku = 1 WHERE entity_id = 'ku_endowment';`

**UEI learning, and a real-world wrinkle.** UEIs are learned from confident matches. NIH files KU Lawrence projects under the Center for Research's UEI, so one UEI shows up on both `ku` and `kucr` names. A UEI is therefore learned when all the entities using it are counted KU entities on the same campus. A UEI shared across campuses, or with a non-KU name, is never learned.

## Read before you quote a number

- **NSF and NIH grants are also in USAspending.** `v_ku_dollars` keeps the USAspending copy and drops a linked NSF/NIH row. Linking uses the FAIN: the 7-digit NSF number, or the NIH core project number such as `R01CA123456`. Use `v_ku_awards` when you want every row from every source.
- **"Amount" means different things by source.** USAspending's `Award Amount` is the total obligated over the award's life. NSF's `fundsObligatedAmt` is the amount obligated to date. NIH's `award_amount` covers that one fiscal year, so a 5-year R01 shows up as 5 rows.
- **Fiscal year** is the federal fiscal year of the award's start date (October starts the next FY). USAspending's date filter matches *activity* in the period, so fetching FY2023 can bring in an award that started in 2015 and was modified in 2023. It will show under 2015.
- **Departments are a guess for Defense and Energy money.** USAspending doesn't record which KU department holds an award. The order is:
  1. NIH's own `dept_type`, which a USAspending award inherits if it is linked to an NIH project.
  2. Keyword rules in the `dept_rules` table, matched against the title and description.
  3. `Unclassified`.

  The starter rules are a first pass. Run `ask unclassified_defense_energy`, read the titles, and add rules:
  ```sql
  INSERT INTO dept_rules (pattern, department, priority) VALUES ('tribal|indigenous', 'Indigenous Studies', 50);
  ```
  Then run `python main.py build` again. The `departments` question shows how each guess was made.
- The fetchers were written against the current API documentation, but I could only test them on sample replies, not the live services. If an API has changed a field name, the raw JSON is saved, so you can fix `to_award()` and rebuild without fetching again.

## Next steps, roughly in order of difficulty

1. Run `ask lookalikes` and `ask review_queue` on real data. Add any new look-alikes to `NOT_KU` in `resolve.py`.
2. Add a question: the top 10 KU awards from DARPA, or NIH dollars by institute.
3. Measure the keyword classifier: run it on NIH awards, where `dept_type` gives the true department, and compute its accuracy.
4. Add USAspending **subawards**, where KU is a subrecipient on someone else's prime award. A lot of defense money arrives this way.
5. Add precision and recall for the matcher: hand-label 100 random Kansas names and compare them against `name_matches`.
