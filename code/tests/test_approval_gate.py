"""The creative approval gate, on real cases. Signed notes live in ad_limits."""

import sys
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.agent import CampaignAgent
from analysis import creative_clearance as gate
from data.request_loader import load_marketing_requests
from decision.budget_allocator import AllocationProposal, allocate_budget
from evaluation.evaluator import evaluate_case


class ApprovalGateTests(unittest.TestCase):
    """case_75: an ownership slot. ad_54 fits the signed note and ad_55 does not."""

    @classmethod
    def setUpClass(cls):
        cls.requests = {r.case_id: r for r in load_marketing_requests(
            ROOT / "dataset/marketing_requests.csv")}
        cls.agent = CampaignAgent(ROOT / "dataset")
        cls.addClassCleanup(cls.agent.close)
        cls.request = cls.requests["case_75"]
        cls.evidence = cls.agent.tools.get_case_evidence(cls.request)
        cls.scope = "scope_1102"

    def check(self, evidence=None, ad="ad_54", request=None):
        return gate.assess_creative_clearance(
            request or self.request, evidence or self.evidence, self.scope, ad)

    def with_notes(self, change):
        """Rebuild the evidence with edited placement notes."""
        return replace(self.evidence, scopes=tuple(
            replace(s, ad_limits=tuple(n for note in s.ad_limits for n in change(dict(note))))
            for s in self.evidence.scopes))

    def funded(self, evidence):
        return {a.ad_variant_id for a in allocate_budget(self.request, evidence).allocations}

    def test_approved_eligible_placement_is_funded(self):
        plan = self.agent.plan_request(self.request)
        self.assertEqual({a.ad_variant_id for a in plan.allocation.allocations}, {"ad_54"})
        self.assertTrue(evaluate_case(self.request, plan.evidence, plan.to_csv_row(), plan=plan).passed)

    def test_unsigned_note_is_not_an_approval(self):
        def unsign(note):
            if note["reported_on"] == "2026-01-14":
                note["reason"] = "Provisional layout. " + note["reason"].replace(
                    "Cross-check this unit against the same placement sign-off. ", "")
            return [note]
        evidence = self.with_notes(unsign)
        self.assertEqual(self.check(evidence).method, "unsigned")
        self.assertEqual(self.funded(evidence), set())

    def test_creative_that_does_not_match_the_approval_is_not_funded(self):
        self.assertEqual(self.check(ad="ad_55").status, "not_met")
        self.assertNotIn("ad_55", self.funded(self.evidence))

    def test_changed_creative_loses_its_approval(self):
        evidence = replace(self.evidence, campaign_ads=tuple(
            {**ad, "ad_copy": "New words"} if ad["ad_id"] == "ad_54" else ad
            for ad in self.evidence.campaign_ads))
        self.assertTrue(self.check(evidence).needs_human_review)
        self.assertEqual(self.funded(evidence), set())

    def test_an_approval_that_is_not_in_force_yet_does_not_count(self):
        later = self.with_notes(lambda n: [{**n, "effective_on": "2026-02-01"}]
                                if n["reported_on"] == "2026-01-14" else [n])
        self.assertEqual(self.check(later).method, "unsigned")
        self.assertEqual(self.funded(later), set())

    def test_conflicting_notes_go_to_a_person(self):
        def duplicate(note):
            if note["ad_id"] == "ad_54" and note["reported_on"] == "2026-01-14":
                return [note, {**note, "limit_id": "ad-limit_other",
                               "reason": "Artwork must show a single dashboard."}]
            return [note]
        evidence = self.with_notes(duplicate)
        self.assertEqual(self.check(evidence).method, "conflict")
        self.assertEqual(self.funded(evidence), set())

    def test_new_wording_is_still_read_as_a_creative_condition(self):
        """No fixed phrase marks a condition; a note that sets one counts."""
        evidence = self.with_notes(
            lambda n: [{**n, "reason": "Artwork must show a purple elephant."}]
            if n["reported_on"] == "2026-01-14" else [n])
        self.assertEqual(self.check(evidence).requirement.kind, "signed_terms")
        self.assertEqual(self.funded(evidence), set())

    def test_no_proposal_can_bypass_the_gate(self):
        proposal = AllocationProposal("ad_55", self.scope, Decimal("130"))
        result = allocate_budget(self.request, self.evidence, [proposal])
        self.assertEqual(result.allocations, ())
        self.assertIn("creative_requirement_not_met", result.decisions[0].reasons)

    def test_a_person_can_overrule_an_inspection(self):
        finding = self.check()
        key = (gate.package_fingerprint(self.evidence, self.evidence.scopes[0], "ad_54"),
               gate.requirement_key(finding.requirement.text))
        with patch.object(gate, "_human_clearances", return_value={key: {
            "decision": "rejected", "verified_by": "A Person", "verified_on": "2026-01-15"}}):
            self.assertEqual(self.check().status, "not_met")
            self.assertEqual(self.funded(self.evidence), set())

    def test_a_person_cannot_create_an_approval_the_client_never_signed(self):
        plain = self.requests["case_49"]
        evidence = self.agent.tools.get_case_evidence(plain)
        for scope in evidence.scopes:
            for d in scope.deliveries:
                self.assertIsNone(gate.assess_creative_clearance(
                    plain, evidence, str(scope.scope["scope_id"]), str(d.ad["ad_id"])))

    def test_signed_approvals_are_not_withheld(self):
        """With no human file at all, every signed note still counts."""
        with patch.object(gate, "_human_clearances", return_value={}):
            for case_id in ("case_71", "case_75", "case_101", "case_249", "case_579"):
                with self.subTest(case_id):
                    plan = self.agent.plan_request(self.requests[case_id])
                    self.assertTrue(plan.allocation.allocations)

    def test_output_keeps_the_approval_and_its_dates(self):
        row = self.agent.plan_request(self.request).to_csv_row()
        self.assertIn("effective 2026-01-14, in force on 2026-01-15", row["evidence_refs_json"])
        self.assertIn("Artwork must show a team, project or key-level", row["evidence_refs_json"])


if __name__ == "__main__":
    unittest.main()
