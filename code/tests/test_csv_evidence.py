"""What the CSV tells a reader: figures, dates, terms, and who must look."""

import csv
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from analysis.usage_report import write_usage_report
from data.request_loader import load_marketing_requests


class CsvEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {r.case_id: r for name in ("marketing_requests", "sample_marketing_requests")
                        for r in load_marketing_requests(ROOT / f"dataset/{name}.csv")}
        cls.agent = CampaignAgent(ROOT / "dataset")
        cls.addClassCleanup(cls.agent.close)

    def plan(self, case_id):
        return self.agent.plan_request(self.requests[case_id])

    def notes(self, case_id):
        return {e["source_id"]: e["detail"]
                for e in json.loads(self.plan(case_id).to_csv_row()["evidence_refs_json"])}

    def test_citations_give_counts_spend_dates_and_settlement(self):
        notes = self.notes("case_429")
        self.assertIn("115 first completed", notes["outcome-report_2395"])
        self.assertIn("$479.85 ($4.17 each)", notes["outcome-report_2395"])
        self.assertIn("Published 2026-10-15; settled", notes["outcome-report_2395"])
        self.assertIn("93 of 100 (93%)", notes["secondary-report_2524"])
        self.assertIn("fails the >= 94% limit", notes["secondary-report_2524"])

    def test_a_zero_plan_says_which_figure_stopped_it(self):
        self.assertIn("-$35.25 net", self.plan("case_470").recommendations.rationale)
        text = self.plan("case_429").recommendations.rationale
        self.assertIn("93%", text)
        self.assertIn("92%", text)

    def test_a_funded_creative_names_the_terms_it_matched(self):
        self.assertRegex(self.plan("case_75").recommendations.rationale,
                         r"ad_54 matches the creative terms in force \(ad-limit_\d+\)")

    def test_every_citation_is_a_real_record_with_a_specific_note(self):
        for case_id in ("case_38", "case_75", "case_249", "case_470"):
            plan = self.plan(case_id)
            for source, note in self.notes(case_id).items():
                with self.subTest(case=case_id, source=source):
                    self.assertGreater(len(note), 20)
                    self.assertFalse(re.search(r"\bNone\b|\bnan\b", note), note)
            self.assertIn(case_id, self.notes(case_id))
            self.assertTrue(plan.allocation is not None)

    def test_schema_is_the_challenge_header(self):
        with open(ROOT / "dataset/output.csv", encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(io.StringIO(handle.read())))
        self.assertEqual(list(self.plan("case_75").to_csv_row()), header)

    def test_unconfirmed_evidence_asks_for_a_person_without_a_score(self):
        found = [i for case in ("case_429", "case_643", "case_1", "case_38")
                 if case in self.requests for i in self.plan(case).human_review]
        for item in found:
            self.assertEqual(set(item), {"kind", "blocks_funding", "detail", "source_ids"})
            self.assertNotIn("confidence", json.dumps(item).casefold())

    def test_usage_report_says_when_no_model_was_used(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "usage.md"
            write_usage_report(path, {}, 500)
            self.assertIn("No model", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
