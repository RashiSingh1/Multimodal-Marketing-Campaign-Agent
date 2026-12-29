"""Settlement semantics checked against every supplied record."""

from __future__ import annotations

import csv
import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from data.database import ReadOnlyDatabase
from data.request_loader import load_marketing_requests
from data.settlement import has_measured_value, is_operational_export, is_settled

DATASET = ROOT / "dataset"
CUTOFF = date(2026, 6, 5)


class SettlementRuleTests(unittest.TestCase):
    def test_rule_covers_every_combination_of_value_and_date(self) -> None:
        cases = (
            (7, None, True),
            (0, None, True),
            (7, date(2026, 6, 5), True),
            (7, date(2026, 6, 6), False),
            (None, None, False),
            (None, date(2026, 6, 4), False),
            (None, date(2026, 6, 6), False),
        )
        for count, settles_on, expected in cases:
            with self.subTest(count=count, settles_on=settles_on):
                self.assertIs(
                    is_settled({"count": count}, settles_on, CUTOFF), expected
                )

    def test_secondary_needs_both_counts(self) -> None:
        self.assertFalse(has_measured_value({"numerator": None, "denominator": 9}))
        self.assertFalse(has_measured_value({"numerator": 1, "denominator": None}))
        self.assertTrue(has_measured_value({"numerator": 0, "denominator": 9}))

    def test_operational_export_is_recognized_only_by_its_own_label(self) -> None:
        self.assertTrue(
            is_operational_export(
                {"measurement_definition": "Operational dashboard export. Rolling."}
            )
        )
        self.assertFalse(
            is_operational_export(
                {"measurement_definition": "Signed review replacing the export."}
            )
        )
        self.assertFalse(is_operational_export({"measurement_definition": None}))

    def test_dataset_uses_settles_on_only_for_open_reviews(self) -> None:
        """The rule rests on this invariant, so fail loudly if data breaks it."""
        with ReadOnlyDatabase(DATASET) as database:
            deliveries = [
                str(row["delivery_id"])
                for request_file in ("marketing_requests", "sample_marketing_requests")
                for row in database.get_deliveries_by_scope_ids(
                    str(scope["scope_id"])
                    for request in load_marketing_requests(
                        DATASET / f"{request_file}.csv"
                    )
                    for scope in database.get_scopes_by_case_id(request.case_id)
                )
            ]
            reports = [
                *database.get_outcome_reports_by_delivery_ids(deliveries),
                *database.get_secondary_reports_by_delivery_ids(deliveries),
            ]
        self.assertGreater(len(reports), 6000)
        for report in reports:
            self.assertEqual(
                has_measured_value(report),
                report["settles_on"] is None,
                report["report_id"],
            )


class WorkedSampleTests(unittest.TestCase):
    """Compare the pipeline with the challenge's 37 worked plans."""

    @classmethod
    def setUpClass(cls) -> None:
        requests = load_marketing_requests(DATASET / "sample_marketing_requests.csv")
        with CampaignAgent(dataset_dir=DATASET) as agent:
            cls.rows = {
                plan.request.case_id: plan.to_csv_row()
                for plan in agent.plan_requests(requests)
            }
        with (DATASET / "sample_output.csv").open(encoding="utf-8", newline="") as f:
            cls.worked = {row["case_id"]: row for row in csv.DictReader(f)}

    def test_allocations_and_balances_match(self) -> None:
        def placements(row):
            return sorted(
                (item["ad_variant_id"], item["scope"]["scope_id"],
                 float(item["allocation_usd"]))
                for item in json.loads(row["allocations_json"])
            )

        self.assertEqual(len(self.worked), 37)
        for case_id, worked in self.worked.items():
            with self.subTest(case_id=case_id):
                actual = self.rows[case_id]
                self.assertEqual(placements(actual), placements(worked))
                self.assertEqual(
                    Decimal(actual["unallocated_budget_usd"]),
                    Decimal(worked["unallocated_budget_usd"]),
                )

    def test_metric_values_and_statuses_match(self) -> None:
        compared = 0
        for case_id, worked in self.worked.items():
            actual = {
                (item["ad_variant_id"], item["scope"]["scope_id"]): item
                for item in json.loads(self.rows[case_id]["decision_metrics_json"])
            }
            for item in json.loads(worked["decision_metrics_json"]):
                key = (item["ad_variant_id"], item["scope"]["scope_id"])
                for kind in ("primary", "secondary"):
                    with self.subTest(case_id=case_id, placement=key, kind=kind):
                        want, got = item[kind], actual[key][kind]
                        self.assertEqual(got["status"], want["status"])
                        self.assertEqual(
                            got.get("meets_limit"), want.get("meets_limit")
                        )
                        if want["value"] is None:
                            self.assertIsNone(got["value"])
                        else:
                            self.assertAlmostEqual(
                                got["value"], want["value"], delta=0.01
                            )
                compared += 1
        self.assertEqual(compared, 270)


if __name__ == "__main__":
    unittest.main()
