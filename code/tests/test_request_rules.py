"""Regression tests for request-level rules found on the scored requests."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from analysis import creative_clearance
from analysis.creative_policy import requires_visual_location_check
from data.request_loader import RequestLoadingError, load_marketing_requests
from data.request_loader import _parse_shared_spend_cap
from evaluation.independent_audit import independently_audit_output

DATASET = ROOT / "dataset"


def cleared(*approved, rejected=()):
    """Act as a person who cleared the given ads for case_249's slot."""
    def records():
        evidence = creative_clearance._load(
            creative_clearance.EVIDENCE_PATH, "evidence"
        )
        return [
            {"fingerprint": item["fingerprint"], "requirement": item["requirement"],
             "decision": "approved" if item["ad_variant_id"] in approved
             else "rejected",
             "verified_by": "Test Person", "verified_on": "2026-12-27"}
            for item in evidence
            if item["ad_variant_id"] in (*approved, *rejected)
            and "4-second" in item["requirement"]
        ]

    rows = records()
    index = creative_clearance._index(creative_clearance.HUMAN_PATH, rows)
    stack = ExitStack()
    stack.enter_context(
        patch.object(creative_clearance, "_human_clearances", return_value=index)
    )
    stack.enter_context(
        patch("evaluation.independent_audit._human_records", return_value=rows)
    )
    return stack


def _allocations(plan):
    return {
        (item.ad_variant_id, item.scope_id): item.allocation_usd
        for item in plan.allocation.allocations
    }


class RequestRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.requests = {
            item.case_id: item
            for name in ("marketing_requests", "sample_marketing_requests")
            for item in load_marketing_requests(DATASET / f"{name}.csv")
        }
        cls.agent = CampaignAgent(dataset_dir=DATASET)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.agent.close()

    def plan(self, case_id: str):
        return self.agent.plan_request(self.requests[case_id])

    def audit(self, plan, **changes):
        row = {**plan.to_csv_row(), **changes}
        return independently_audit_output(plan.request, plan.evidence, row)

    # Indivisible blocks -------------------------------------------------
    def test_every_block_request_funds_one_whole_block_or_nothing(self) -> None:
        blocks = [r for r in self.requests.values() if r.uses_block_bookings]
        self.assertEqual(len(blocks), 10)
        for request in blocks:
            with self.subTest(case_id=request.case_id):
                plan = self.agent.plan_request(request)
                self.assertLessEqual(len(plan.allocation.allocations), 1)
                for item in plan.allocation.allocations:
                    placement = next(
                        p for p in plan.metrics.placements
                        if p.ad_variant_id == item.ad_variant_id
                        and p.scope_id == item.scope_id
                    )
                    self.assertEqual(
                        item.allocation_usd, placement.reservation_price_usd
                    )

    def test_block_choice_uses_floored_projection_not_historical_count(self) -> None:
        plan = self.plan("case_54")
        # ad_42 has more history (156 vs 108), but its $71 block projects 7
        # outcomes against 11 for ad_41's $150 block.
        self.assertEqual(
            _allocations(plan), {("ad_41", "scope_336"): Decimal("150.0")}
        )
        chosen = next(
            p for p in plan.metrics.placements if p.ad_variant_id == "ad_41"
        )
        self.assertEqual(chosen.projected_outcome_count, 11)
        self.assertEqual(chosen.primary.status, "projected")

    def test_auditor_rejects_a_partial_block(self) -> None:
        plan = self.plan("case_54")
        issues = self.audit(
            plan,
            allocations_json=json.dumps(
                [{"ad_variant_id": "ad_41", "scope": {"scope_id": "scope_336"},
                  "allocation_usd": 100}]
            ),
            unallocated_budget_usd="60",
        )
        self.assertTrue(any("full signed price" in issue for issue in issues), issues)

    # Shared caps ----------------------------------------------------------
    def test_shared_cap_binds_across_ads_and_uses_latest_revision(self) -> None:
        plan = self.plan("case_82")
        self.assertEqual(plan.request.shared_spend_cap.max_spend_usd, Decimal(110))
        self.assertEqual(sum(_allocations(plan).values()), Decimal(110))

    def test_every_shared_cap_request_stays_within_its_cap(self) -> None:
        capped = [r for r in self.requests.values() if r.shared_spend_cap]
        self.assertEqual(len(capped), 18)
        for request in capped:
            with self.subTest(case_id=request.case_id):
                plan = self.agent.plan_request(request)
                used = sum(
                    (amount for (ad_id, _), amount in _allocations(plan).items()
                     if ad_id in request.shared_spend_cap.ad_ids),
                    Decimal(0),
                )
                self.assertLessEqual(used, request.shared_spend_cap.max_spend_usd)

    def test_future_shared_cap_revision_is_ignored(self) -> None:
        text = (
            "The shared cap covers ad_1 and ad_2 together. The shared cap "
            "published and effective on 2026-05-01 was $90. The shared cap "
            "published and effective on 2026-07-01 is $40."
        )
        cap = _parse_shared_spend_cap(text, self.requests["case_01"].as_of, "t")
        self.assertEqual(cap.max_spend_usd, Decimal(90))

    def test_unreadable_shared_cap_fails_instead_of_being_ignored(self) -> None:
        with self.assertRaises(RequestLoadingError):
            _parse_shared_spend_cap(
                "The shared cap is tight.", self.requests["case_01"].as_of, "t"
            )

    # Dated limits -----------------------------------------------------------
    def test_later_signed_limit_replaces_a_provisional_one(self) -> None:
        plan = self.plan("case_100")
        self.assertEqual(
            _allocations(plan)[("ad_127", "scope_1383")], Decimal("95.0")
        )

    def test_signed_reconciliation_outranks_a_newer_dashboard(self) -> None:
        plan = self.plan("case_323")
        counts = {p.ad_variant_id: p.outcome_count for p in plan.metrics.placements}
        self.assertEqual(counts["ad_01"], 13)
        self.assertEqual({key[0] for key in _allocations(plan)}, {"ad_05"})

    # Creative requirements -------------------------------------------------
    def test_named_approval_beats_an_equal_metric_tie(self) -> None:
        self.assertEqual({k[0] for k in _allocations(self.plan("case_64"))}, {"ad_132"})

    # The signed note is the client's approval. Inspection only shows whether the
    # served ad matches it. An earlier version also demanded a second sign-off,
    # which left 38 approved cases unfunded.
    def test_an_uninspected_creative_waits_for_a_person(self) -> None:
        with cleared(), patch.object(
            creative_clearance, "_recorded_evidence", return_value={}
        ):
            plan = self.plan("case_249")
        self.assertEqual(plan.allocation.allocations, ())
        reasons = {
            d.proposal.ad_variant_id: d.reasons for d in plan.allocation.decisions
        }
        self.assertEqual(
            reasons["ad_192"], ("creative_requirement_awaiting_human_clearance",)
        )
        self.assertIn("missing_approval", [i["kind"] for i in plan.human_review])

    def test_a_persons_clearance_lets_the_normal_rules_decide(self) -> None:
        with cleared("ad_192", rejected=("ad_193",)):
            plan = self.plan("case_249")
            issues = self.audit(plan)
        # ad_193 is cheaper per order but its 10-second cut cannot run in 4s.
        self.assertEqual({k[0] for k in _allocations(plan)}, {"ad_192"})
        self.assertEqual(issues, ())

    def test_a_clearance_cannot_override_another_rule(self) -> None:
        plan = self.plan("case_249")
        limited = replace(plan.request, secondary_limit_pct=Decimal("0.1"))
        with cleared("ad_192", "ad_193"):
            blocked = self.agent.plan_request(limited)
        self.assertEqual(blocked.allocation.allocations, ())

    def test_auditor_rejects_funding_without_matching_evidence(self) -> None:
        with cleared("ad_192"):
            plan = self.plan("case_249")
        with patch("evaluation.independent_audit._human_records", return_value=[]), patch(
            "evaluation.independent_audit._inspection_records", return_value=[]
        ):
            issues = self.audit(plan)
        self.assertTrue(any("matches its signed creative" in i for i in issues), issues)

    def test_changing_the_served_package_voids_its_clearance(self) -> None:
        with cleared("ad_192"):
            plan = self.plan("case_249")
            edited = replace(
                plan.evidence,
                campaign_ads=tuple(
                    {**ad, "cta": "Buy now"} if ad["ad_id"] == "ad_192" else ad
                    for ad in plan.evidence.campaign_ads
                ),
            )
            status = [
                creative_clearance.assess_creative_clearance(
                    plan.request, item, "scope_792", "ad_192"
                ).status
                for item in (plan.evidence, edited)
            ]
        self.assertEqual(status, ["met", "awaiting_human_clearance"])

    def test_unsigned_or_undated_clearances_are_refused(self) -> None:
        good = {"fingerprint": "f", "requirement": "r", "decision": "approved",
                "verified_by": "A Person", "verified_on": "2026-12-27"}
        for change in ({"verified_by": " "}, {"verified_on": "soon"},
                       {"decision": "maybe"}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "human_clearances.json"
                path.write_text(json.dumps({"clearances": [{**good, **change}]}))
                creative_clearance._human_clearances.cache_clear()
                try:
                    with patch.object(creative_clearance, "HUMAN_PATH", path):
                        with self.assertRaises(creative_clearance.ClearanceError):
                            creative_clearance._human_clearances()
                finally:
                    creative_clearance._human_clearances.cache_clear()

    def test_location_words_in_a_question_are_not_an_artwork_rule(self) -> None:
        self.assertFalse(
            requires_visual_location_check(
                "Which creative can run? Would the parlour name reduce location "
                "errors on the image?"
            )
        )
        self.assertFalse(
            requires_visual_location_check(
                "The draft creative question is \u2018would it reduce location "
                "errors?\u2019"
            )
        )
        self.assertTrue(
            requires_visual_location_check(
                "Check the address visible in the asset before authorizing spend."
            )
        )

    # Recommendations --------------------------------------------------------
    def test_follow_up_depends_on_a_measured_zero(self) -> None:
        zero = self.plan("case_55").recommendations
        self.assertEqual(
            [item["status"] for item in zero.comparisons], ["proposed"]
        )
        self.assertIn("measured zero", zero.rationale)
        pending = self.plan("case_432").recommendations
        self.assertEqual(pending.comparisons, ())
        self.assertIn("a missing count is not a zero", pending.rationale)

    def test_broken_assignment_blocks_credit_and_prompts_a_clean_retest(self) -> None:
        result = self.plan("case_52").recommendations
        analyzed, proposed = result.comparisons
        self.assertIn("does not support crediting", analyzed["finding"])
        self.assertIn(
            "One deduplicated roster with exclusive arms", proposed["held_fixed"]
        )

    def test_confounded_test_gets_a_single_element_follow_up(self) -> None:
        analyzed, proposed = self.plan("case_32").recommendations.comparisons
        self.assertIn("More than one element changed", analyzed["finding"])
        self.assertEqual(proposed["varied"], ["cup composition"])
        self.assertIn("Same featured flavor", proposed["held_fixed"])

    def test_spending_words_do_not_trigger_creative_advice(self) -> None:
        for case_id in ("case_10", "case_12", "case_26"):
            with self.subTest(case_id=case_id):
                self.assertEqual(
                    self.plan(case_id).recommendations.creative_recommendations, ()
                )
        for case_id in ("case_33", "case_636"):
            with self.subTest(case_id=case_id):
                creative = self.plan(case_id).recommendations.creative_recommendations
                self.assertNotIn("booking cue", [i["element"] for i in creative])


if __name__ == "__main__":
    unittest.main()
