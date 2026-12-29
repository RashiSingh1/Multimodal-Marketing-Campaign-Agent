"""Expected values here were worked out by hand from the requests and notes."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from data.request_loader import load_marketing_requests
from data.request_terms import audit_bounds, fixed_options, signed_test_slots
from validation.output_validator import _signed_slot_issues


class AnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {
            item.case_id: item
            for item in load_marketing_requests(ROOT / "dataset/marketing_requests.csv")
        }
        cls.agent = CampaignAgent(ROOT / "dataset")
        cls.addClassCleanup(cls.agent.close)
        cls.plans = {}

    def plan(self, case_id):
        if case_id not in self.plans:
            self.plans[case_id] = self.agent.plan_request(self.requests[case_id])
        return self.plans[case_id]

    def text(self, case_id):
        return self.plan(case_id).recommendations.rationale

    def amounts(self, case_id):
        return {
            item.ad_variant_id: item.allocation_usd
            for item in self.plan(case_id).allocation.allocations
        }

    def test_fixed_options_are_booked_whole(self):
        # 12 + 8 orders, 4 uninstalls of 40 installs = exactly 10%.
        self.assertEqual(self.amounts("case_293"), {"ad_13": 60, "ad_12": 60})
        self.assertIn("20 planned qualifying outcomes for $120", self.text("case_293"))
        # A 12% market cap rules out Seattle video at 3 of 20.
        self.assertEqual(self.amounts("case_442"), {"ad_13": 42, "ad_12": 58})
        self.assertIn("3/20, over the 12% market cap", self.text("case_442"))

    def test_worst_case_decides_an_open_cohort(self):
        self.assertEqual(self.amounts("case_642"), {"ad_191": 140})  # 2 of 100
        self.assertIn("between 0% and 2%", self.text("case_642"))
        self.assertEqual(self.amounts("case_643"), {"ad_107": 140})  # 3 of 100
        self.assertIn("The worst case breaks the 2% limit", self.text("case_643"))

    def test_request_terms_need_complete_wording(self):
        question = self.requests["case_642"].question
        self.assertEqual(audit_bounds(question).worst_pct, Decimal(2))
        self.assertIsNone(audit_bounds(question.replace("can add at most one", "may add")))
        self.assertIsNone(audit_bounds(self.requests["case_49"].question))
        self.assertEqual(fixed_options(self.requests["case_49"].question), ())
        self.assertEqual(signed_test_slots("Signed clearance.", 2026), ())

    def test_signed_slots_check_money_time_and_sample(self):
        expected = {
            "case_50": (50, True, True, "with $1.00 to spare"),
            "case_88": (50, False, True, "$33.00 short"),
            "case_138": (46, True, True, "results on 2026-12-13"),
            "case_426": (46, True, False, "2026-12-14, after 2026-12-13"),
            "case_433": (22, True, True, "The accelerated slot works"),
            "case_459": (28, True, False, "13 people per arm and needs 16"),
        }
        for case_id, (cost, fits, on_time, words) in expected.items():
            with self.subTest(case_id):
                test = self.plan(case_id).recommendations.comparisons[-1]
                self.assertEqual(test["estimated_cost_usd"], cost)
                self.assertIs(test["fits_budget"], fits)
                self.assertIs(test["fits_deadline"], on_time)
                self.assertIn(words, self.text(case_id))
                self.assertEqual(_signed_slot_issues(test, "x"), [])
                wrong = {**test, "fits_deadline": not on_time}
                self.assertTrue(_signed_slot_issues(wrong, "x"))

    def test_benchmark_needs_the_same_metric_window_and_audience(self):
        for case_id, words in {
            "case_46": "usable as a click-rate target only: 5% against 3.07%",
            "case_68": "14 days against 7",
            "case_190": "a different placement",
            "case_413": "its last day is incomplete",
        }.items():
            with self.subTest(case_id):
                self.assertIn(words, self.text(case_id))

    def test_direct_answers(self):
        for case_id, words in {
            "case_65": "288 announcement scheduled events but 69 final outcomes",
            "case_85": "Do not apply the edit yet",
            "case_62": "ad_135 in Northeast can take $0",
            "case_41": "The test changed one thing",
            "case_100": "should not affect today's spend",
            "case_43": "The minimum is 9 confirmed outcomes: ad_41 has 20, ad_42 has 11",
        }.items():
            with self.subTest(case_id):
                self.assertIn(words, self.text(case_id))

    def test_new_still_brief_uses_client_words_and_peer_scene(self):
        brief = self.plan("case_275").recommendations.creative_recommendations[0]
        self.assertIsNone(brief["ad_variant_id"])
        self.assertEqual(brief["source_id"], "ad_78")
        for words in ("Image:", "Headline:", "Copy:", "Button: Book Now", "rear doors open"):
            self.assertIn(words, brief["proposed_change"])
        self.assertNotIn("Ford", brief["proposed_change"])

    def test_answers_cannot_change_funding(self):
        from decision.answers import Answer

        for case_id in ("case_46", "case_65", "case_85"):
            before = self.plan(case_id).allocation
            with patch(
                "decision.recommendations.answer_question", return_value=Answer((), ())
            ):
                after = self.agent.plan_request(self.requests[case_id]).allocation
            self.assertEqual(before.allocations, after.allocations)


if __name__ == "__main__":
    unittest.main()
