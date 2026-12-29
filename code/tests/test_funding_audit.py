"""The raw-SQL audit must tell a justified zero from a planner failure."""

import csv
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code" / "evaluation"))

import baseline
import funding_audit as audit

DATA = ROOT / "dataset"


def read(name):
    with open(DATA / name, encoding="utf-8-sig", newline="") as handle:
        return {row["case_id"]: row for row in csv.DictReader(handle)}


def row(plan, left):
    return {"allocations_json": json.dumps([
        {"ad_variant_id": ad, "scope": {"scope_id": scope}, "allocation_usd": usd}
        for scope, ad, usd in plan]), "unallocated_budget_usd": str(left)}


class FundingAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = audit.Records(DATA)
        cls.requests = read("marketing_requests.csv")

    def verdict(self, case_id, plan, left, records=None):
        return audit.audit_case(records or self.records, self.requests[case_id], row(plan, left))

    def edited(self, database, sql):
        """Copy the dataset and change it, to create situations it lacks."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        target = Path(folder.name)
        for path in DATA.glob("*.sqlite"):
            shutil.copy(path, target)
        connection = sqlite3.connect(target / f"{database}.sqlite")
        connection.execute(sql)
        connection.commit()
        connection.close()
        records = audit.Records(target)
        self.addCleanup(lambda: [c.close() for c in records.db.values()])
        return records

    def test_agrees_with_every_worked_plan(self):
        truth = read("sample_output.csv")
        for case_id, request in read("sample_marketing_requests.csv").items():
            with self.subTest(case_id):
                found = audit.audit_case(self.records, request, truth[case_id])
                self.assertTrue(found.correct, found.problems)

    # The six situations named in the task ------------------------------------
    def test_1_whole_budget_withheld_despite_valid_funding(self):
        found = self.verdict("case_75", [], 130)
        self.assertEqual(found.verdict, audit.UNJUSTIFIED_ZERO)
        self.assertIn("$130 to ad_54", found.problems[0])

    def test_2_no_eligible_placement(self):
        records = self.edited(
            "case_scopes", "update case_scopes set eligible = 0 where case_id = 'case_38'")
        found = self.verdict("case_38", [], 145, records)
        self.assertEqual(found.verdict, audit.JUSTIFIED_ZERO)
        self.assertTrue(all("scope is not eligible" in p.blocked for p in found.placements))

    def test_3_zero_spend_cap(self):
        records = self.edited(
            "case_scopes", "update case_scopes set max_spend_usd = 0 where case_id = 'case_38'")
        self.assertEqual(self.verdict("case_38", [], 145, records).verdict, audit.JUSTIFIED_ZERO)

    def test_4_every_eligible_placement_rejected_by_approval(self):
        records = audit.Records(DATA)
        for item in records.inspections:
            item["supports_requirement"] = False
        records.people = []
        found = self.verdict("case_75", [], 130, records)
        self.assertEqual(found.verdict, audit.JUSTIFIED_ZERO)
        self.assertIn("creative does not match its signed approval", found.placements[0].blocked)

    def test_5_partial_allocation_with_a_real_cap(self):
        plan = [("scope_655", "ad_98", 65), ("scope_656", "ad_98", 35)]
        self.assertEqual(self.verdict("case_37", plan, 30).verdict, audit.MATCH)
        self.assertEqual(self.verdict("case_37", plan[:1], 65).verdict, audit.UNDERFUNDED)

    def test_6_fully_funded_request(self):
        self.assertEqual(
            self.verdict("case_38", [("scope_329", "ad_67", 145)], 0).verdict, audit.MATCH)

    # Other failures -------------------------------------------------------------
    def test_wrong_ad_wrong_scope_and_bad_sums_are_caught(self):
        self.assertEqual(
            self.verdict("case_75", [("scope_1102", "ad_55", 130)], 0).verdict, audit.UNAUTHORIZED)
        self.assertEqual(
            self.verdict("case_75", [("scope_1103", "ad_54", 130)], 0).verdict, audit.UNAUTHORIZED)
        self.assertEqual(
            self.verdict("case_38", [("scope_329", "ad_68", 145)], 0).verdict, audit.DIFFERENT)
        self.assertFalse(self.verdict("case_38", [("scope_329", "ad_67", 145)], 10).correct)

    def test_second_zero_event_check_blocks_funding(self):
        plan = [("scope_525", "ad_107", 140)]
        self.assertEqual(self.verdict("case_382", plan, 0).verdict, audit.MATCH)
        records = self.edited(
            "secondary_reports",
            "update secondary_reports set numerator = 1 where report_id = 'secondary-report_1182'")
        found = self.verdict("case_382", plan, 0, records)
        self.assertEqual(found.verdict, audit.UNAUTHORIZED)

    def test_withholding_everything_scores_badly_although_it_balances(self):
        requests = list(self.requests.values())[:60]
        scores = baseline.measure([
            audit.audit_case(self.records, r, baseline.as_row({}, audit._dollars(r["budget_usd"])))
            for r in requests])
        self.assertEqual(scores["Cases where the budget balances"], 60)
        self.assertLess(scores["Correct decisions"], 5)


if __name__ == "__main__":
    unittest.main()
