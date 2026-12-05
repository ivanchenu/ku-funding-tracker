"""Run with:  python -m unittest discover tests   (from the project folder)

Uses the synthetic sample data, so no network is needed.
"""
import csv
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db          # noqa: E402
import main        # noqa: E402
from resolve import classify_name, normalize   # noqa: E402


class TestNormalize(unittest.TestCase):
    def test_variants_collapse(self):
        for raw in ["Univ. of Kansas", "KANSAS, UNIVERSITY OF THE", "Kansas University", "KU", "U of Kansas, Inc."]:
            self.assertEqual(normalize(raw), "UNIVERSITY OF KANSAS", raw)

    def test_abbreviations(self):
        self.assertEqual(normalize("KU Med Ctr Res Inst"), "UNIVERSITY OF KANSAS MEDICAL CENTER RESEARCH INSTITUTE")


class TestClassify(unittest.TestCase):
    def entity(self, raw):
        return classify_name(normalize(raw))[0]

    def test_ku_entities(self):
        self.assertEqual(self.entity("University of Kansas Center for Research, Inc."), "kucr")
        self.assertEqual(self.entity("KU Medical Center Research Institute"), "kumcri")
        self.assertEqual(self.entity("Univ of Kansas"), "ku")
        self.assertEqual(self.entity("UNIVERSITY OF KANSAS MEDICAL CENTER"), "kumc")
        self.assertEqual(self.entity("The University of Kansas Health System"), "ku_hospital")

    def test_lookalikes_rejected(self):
        for raw in ["Kansas State University", "KS STATE UNIV", "University of Missouri-Kansas City",
                    "Kansas City University of Medicine and Biosciences", "University of Arkansas",
                    "Wichita State University"]:
            self.assertIsNone(self.entity(raw), raw)

    def test_typos(self):
        self.assertEqual(self.entity("UNIVERSTIY OF KANSAS MED CTR"), "kumc")          # auto-accepted
        entity, method, score, review, note = classify_name(normalize("KANSAS MED CTR RESEARCH INSTITUTE"))
        self.assertIsNone(entity)                                                       # not counted yet
        self.assertEqual((method, review), ("fuzzy", 1))
        self.assertIn("kumcri", note)


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        with redirect_stdout(io.StringIO()):
            main.main(["--db", self.db_path, "demo"])
        self.conn = db.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def scalar(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()[0]

    def test_uei_rescues_name_without_kansas(self):
        row = self.conn.execute("SELECT entity_id, method FROM name_matches WHERE raw_name = 'CENTER FOR RESEARCH INC'").fetchone()
        self.assertEqual(tuple(row), ("kucr", "uei"))

    def test_no_double_counting(self):
        # The R01 appears once in USAspending and twice in NIH; dollars must count it once.
        n = self.scalar("SELECT COUNT(*) FROM v_ku_dollars WHERE link_key = 'R01CA999001'")
        self.assertEqual(n, 1)
        hhs = self.scalar("SELECT SUM(amount) FROM v_ku_dollars WHERE agency = 'Department of Health and Human Services'")
        self.assertEqual(hhs, 2_800_000 + 200_000)

    def test_linked_award_inherits_nih_department(self):
        dept = self.scalar("""SELECT d.department FROM award_departments d JOIN awards a USING (award_key)
                              WHERE a.source = 'usaspending' AND a.link_key = 'R01CA999001'""")
        self.assertEqual(dept, "Internal Medicine/Medicine")

    def test_lookalikes_excluded_from_totals(self):
        names = {r[0] for r in self.conn.execute("SELECT DISTINCT recipient_name FROM v_ku_dollars")}
        for bad in ["KANSAS STATE UNIVERSITY", "UNIVERSITY OF ARKANSAS SYSTEM", "THE UNIVERSITY OF KANSAS HOSPITAL AUTHORITY"]:
            self.assertNotIn(bad, names)

    def test_defense_energy_totals(self):
        dod = self.scalar("SELECT SUM(amount) FROM v_ku_dollars WHERE agency = 'Department of Defense'")
        doe = self.scalar("SELECT SUM(amount) FROM v_ku_dollars WHERE agency = 'Department of Energy'")
        self.assertEqual(dod, 2_200_000 + 1_500_000 + 900_000 + 350_000 + 180_000)
        self.assertEqual(doe, 1_200_000 + 750_000 + 650_000)

    def test_review_round_trip(self):
        path = os.path.join(self.tmp.name, "review.csv")
        with redirect_stdout(io.StringIO()):
            main.main(["--db", self.db_path, "review-export", path])
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            if r["raw_name"] == "KANSAS MED CTR RESEARCH INSTITUTE":
                r["decision"] = "kumcri"
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        with redirect_stdout(io.StringIO()):
            main.main(["--db", self.db_path, "review-import", path])
            main.main(["--db", self.db_path, "build"])
        conn = db.connect(self.db_path)
        doe = conn.execute("SELECT SUM(amount) FROM v_ku_dollars WHERE agency = 'Department of Energy'").fetchone()[0]
        method = conn.execute("SELECT method FROM name_matches WHERE raw_name = 'KANSAS MED CTR RESEARCH INSTITUTE'").fetchone()[0]
        conn.close()
        self.assertEqual(method, "manual")                       # survives a rebuild
        self.assertEqual(doe, 1_200_000 + 750_000 + 650_000 + 210_000)

    def test_every_canned_question_runs(self):
        for name, (_, sql) in main.load_queries().items():
            self.conn.execute(sql).fetchall()


if __name__ == "__main__":
    unittest.main()
