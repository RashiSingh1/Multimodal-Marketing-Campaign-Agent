from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from data.evidence_retriever import (
    CaseEvidence,
    ComparisonEvidence,
    DeliveryEvidence,
    ReportEvidence,
    ScopeEvidence,
)
from data.request_loader import CampaignBrief, MarketingRequest, load_marketing_requests
from decision.budget_allocator import (
    AllocationProposal,
    BudgetAllocation,
    allocate_budget,
)
from decision.recommendations import (
    CreativeAction,
    ProposedComparison,
    RecommendationError,
    build_recommendation_layer,
)


AS_OF = date(2026, 6, 5)
DATASET_DIR = CODE_DIR.parent / "dataset"


def _request(
    *,
    question: str = "Choose a campaign placement.",
    budget: str = "100",
    decision_deadline: date | None = None,
) -> MarketingRequest:
    return MarketingRequest(
        case_id="case_test",
        campaign_id="campaign_test",
        question=question,
        as_of=AS_OF,
        decision_deadline=decision_deadline,
        budget_usd=Decimal(budget),
        objective="cost_per_outcome",
        success_event="qualified_order",
        outcome_value_usd=None,
        incentive_cost_usd=None,
        secondary_metric="return_rate",
        secondary_operator="<=",
        secondary_limit_pct=Decimal("10"),
        source_fields={},
    )


def _report(
    report_id: str,
    delivery_id: str,
    *,
    kind: str,
    count: int | None = None,
    numerator: int | None = None,
    denominator: int | None = None,
    reported_on: str = "2026-06-05",
    settles_on: str | None = "2026-06-05",
) -> ReportEvidence:
    if kind == "outcome":
        record: dict[str, object] = {
            "report_id": report_id,
            "delivery_id": delivery_id,
            "event": "qualified_order",
            "stage": "outcome",
            "count": count,
            "reported_on": reported_on,
            "settles_on": settles_on,
            "measurement_definition": "qualified paid order",
        }
    elif kind == "secondary":
        record = {
            "report_id": report_id,
            "delivery_id": delivery_id,
            "metric": "return_rate",
            "numerator": numerator,
            "denominator": denominator,
            "window_days": 14,
            "reported_on": reported_on,
            "settles_on": settles_on,
        }
    else:
        record = {
            "segment_report_id": report_id,
            "delivery_id": delivery_id,
            "segment_start_ms": 3000,
            "segment_end_ms": 4000,
            "playbacks_at_start": 100,
            "playbacks_at_end": 80,
            "cta_clicks": 10,
            "reported_on": reported_on,
        }
    return ReportEvidence(record=record, settled_as_of=None)


def _delivery(
    delivery_id: str,
    ad_id: str = "ad_test",
    *,
    count: int | None = 2,
    secondary_num: int | None = 1,
    secondary_den: int | None = 20,
    outcome_settles_on: str | None = "2026-06-05",
    secondary_settles_on: str | None = "2026-06-05",
    delivery_date: str = "2026-06-04",
    ad_source: str = "campaign",
    campaign_id: str = "campaign_test",
    scope_id: str = "scope_test",
    video_segments: tuple[ReportEvidence, ...] = (),
) -> DeliveryEvidence:
    outcomes = (
        ()
        if count is None
        else (
            _report(
                f"outcome_{delivery_id}",
                delivery_id,
                kind="outcome",
                count=count,
                settles_on=outcome_settles_on,
            ),
        )
    )
    secondary = (
        ()
        if secondary_den is None
        else (
            _report(
                f"secondary_{delivery_id}",
                delivery_id,
                kind="secondary",
                numerator=secondary_num,
                denominator=secondary_den,
                settles_on=secondary_settles_on,
            ),
        )
    )
    scope = {
        "scope_id": scope_id,
        "case_id": "case_test",
        "country": "US",
        "region": "Boston",
        "audience": "new customers",
        "platform": "Facebook",
        "channel": "feed",
        "device": "mobile",
        "os": "iOS",
        "language": "en",
        "age_band": "18+",
        "eligible": 1,
        "max_spend_usd": 100.0,
    }
    ad = {
        "ad_id": ad_id,
        "campaign_id": campaign_id,
        "ad_source": ad_source,
        "ad_copy": "Try the service. Check the verified result.",
        "cta": "Learn More",
        "media_path": "",
        "media_paths": [],
    }
    return DeliveryEvidence(
        delivery={
            "delivery_id": delivery_id,
            "scope_id": scope_id,
            "delivery_date": delivery_date,
            "spend_usd": "10",
            "ad_id": ad_id,
        },
        scope=scope,
        ad=ad,
        outcomes=outcomes,
        secondary_reports=secondary,
        video_segments=video_segments,
    )


def _evidence(
    deliveries: tuple[DeliveryEvidence, ...],
    *,
    ads: tuple[dict[str, object], ...] | None = None,
    comparisons: tuple[ComparisonEvidence, ...] = (),
    brief_text: str = "Campaign brief.",
) -> CaseEvidence:
    scope = {
        "scope_id": "scope_test",
        "case_id": "case_test",
        "country": "US",
        "region": "Boston",
        "audience": "new customers",
        "platform": "Facebook",
        "channel": "feed",
        "device": "mobile",
        "os": "iOS",
        "language": "en",
        "age_band": "18+",
        "eligible": 1,
        "max_spend_usd": 100.0,
    }
    campaign_ads = ads or tuple(
        {
            "ad_id": item.ad["ad_id"],
            "campaign_id": item.ad["campaign_id"],
            "ad_source": item.ad["ad_source"],
            "ad_copy": item.ad["ad_copy"],
            "cta": item.ad["cta"],
            "media_path": item.ad["media_path"],
            "media_paths": item.ad["media_paths"],
        }
        for item in deliveries
    )
    return CaseEvidence(
        case_id="case_test",
        as_of=AS_OF,
        brief=CampaignBrief(
            "campaign_test",
            DATASET_DIR / "campaign_briefs" / "brief.md",
            brief_text,
        ),
        campaign_ads=campaign_ads,
        scopes=(
            ScopeEvidence(
                scope=scope,
                deliveries=deliveries,
                ad_limits=(),
            ),
        ),
        comparisons=comparisons,
    )


def _funding(
    request: MarketingRequest,
    evidence: CaseEvidence,
    proposal: AllocationProposal | None = None,
) -> BudgetAllocation:
    return allocate_budget(
        request,
        evidence,
        [] if proposal is None else [proposal],
    )


class RecommendationLayerTests(unittest.TestCase):
    def test_exact_csv_json_shapes_and_budget_rationale(self) -> None:
        request = _request()
        evidence = _evidence((_delivery("delivery_1"),))
        allocation = _funding(
            request,
            evidence,
            AllocationProposal("ad_test", "scope_test", Decimal("20")),
        )

        result = build_recommendation_layer(request, evidence, allocation)
        fields = result.to_csv_fields()

        self.assertEqual(
            set(fields),
            {
                "creative_recommendations_json",
                "comparisons_json",
                "evidence_refs_json",
                "rationale",
            },
        )
        self.assertEqual(json.loads(fields["creative_recommendations_json"]), [])
        self.assertEqual(json.loads(fields["comparisons_json"]), [])
        refs = json.loads(fields["evidence_refs_json"])
        self.assertTrue(all(set(item) == {"source_id", "detail"} for item in refs))
        self.assertIn("outcome_delivery_1", {item["source_id"] for item in refs})
        self.assertIn("Fund ad_test", fields["rationale"])
        self.assertIn("$20.00", fields["rationale"])
        self.assertIn("$80.00 unallocated", fields["rationale"])

    def test_source_backed_copy_recommendation_and_test(self) -> None:
        request = _request(
            question="Test a clearer verification message for the new copy."
        )
        delivery = _delivery("delivery_1")
        evidence = _evidence((delivery,))
        allocation = _funding(
            request,
            evidence,
            AllocationProposal("ad_test", "scope_test", Decimal("20")),
        )

        result = build_recommendation_layer(request, evidence, allocation)
        creative = result.creative_recommendations[0]
        comparison = result.comparisons[0]

        self.assertEqual(creative["ad_variant_id"], "ad_test")
        self.assertEqual(creative["element"], "verification sentence")
        self.assertEqual(creative["reference"], "Check the verified result.")
        self.assertEqual(comparison["status"], "proposed")
        self.assertIsNone(comparison["comparison_id"])
        self.assertEqual(comparison["varied"], ["verification sentence wording"])
        self.assertTrue(comparison["held_fixed"])
        self.assertIn("outcome_delivery_1", {item["source_id"] for item in result.evidence_refs})

    def test_unsupported_creative_reference_is_rejected(self) -> None:
        request = _request()
        evidence = _evidence((_delivery("delivery_1"),))
        allocation = _funding(request, evidence)
        action = CreativeAction(
            ad_variant_id="ad_test",
            element="headline",
            proposed_change="Claim an unsupported visual feature.",
            reference="A blue banner not in the supplied creative",
            source_ids=("ad_test",),
        )

        with self.assertRaisesRegex(RecommendationError, "not present"):
            build_recommendation_layer(
                request,
                evidence,
                allocation,
                creative_actions=(action,),
            )

    def test_missing_creative_evidence_produces_no_specific_claim(self) -> None:
        request = _request(question="Test a new image creative.")
        delivery = _delivery("delivery_1")
        no_creative = {
            "ad_id": "ad_test",
            "campaign_id": "campaign_test",
            "ad_source": "campaign",
            "ad_copy": "",
            "cta": None,
            "media_path": "",
            "media_paths": [],
        }
        delivery = DeliveryEvidence(
            delivery=delivery.delivery,
            scope=delivery.scope,
            ad=no_creative,
            outcomes=delivery.outcomes,
            secondary_reports=delivery.secondary_reports,
            video_segments=(),
        )
        evidence = _evidence((delivery,), ads=(no_creative,))
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertEqual(result.creative_recommendations, ())
        self.assertIn("source-verified creative edit", result.rationale)

    def test_missing_referenced_asset_is_rejected(self) -> None:
        request = _request()
        ad = {
            "ad_id": "ad_test",
            "campaign_id": "campaign_test",
            "ad_source": "campaign",
            "ad_copy": "Try the service.",
            "cta": "Learn More",
            "media_path": "media/missing.jpg",
            "media_paths": ["media/missing.jpg"],
        }
        delivery = _delivery("delivery_1")
        delivery = DeliveryEvidence(
            delivery=delivery.delivery,
            scope=delivery.scope,
            ad=ad,
            outcomes=delivery.outcomes,
            secondary_reports=delivery.secondary_reports,
            video_segments=(),
        )
        evidence = _evidence((delivery,), ads=(ad,))
        allocation = _funding(request, evidence)
        action = CreativeAction(
            ad_variant_id="ad_test",
            element="image detail",
            proposed_change="Test the image detail.",
            reference="media/missing.jpg",
            source_ids=("ad_test",),
        )

        with self.assertRaisesRegex(RecommendationError, "asset is missing"):
            build_recommendation_layer(
                request,
                evidence,
                allocation,
                creative_actions=(action,),
            )

    def test_incomplete_outcomes_do_not_create_completed_comparison(self) -> None:
        request = _request()
        control = _delivery(
            "delivery_control",
            "ad_control",
            count=2,
            outcome_settles_on="2026-06-05",
        )
        treatment = _delivery(
            "delivery_treatment",
            "ad_treatment",
            count=4,
            outcome_settles_on="2026-06-06",
        )
        assignments = (
            {
                "comparison_id": "ab_test",
                "arm_id": "arm_control",
                "delivery_id": "delivery_control",
                "reported_on": "2026-06-05",
                "changed_element": "headline",
                "held_fixed": "audience and offer",
            },
            {
                "comparison_id": "ab_test",
                "arm_id": "arm_treatment",
                "delivery_id": "delivery_treatment",
                "reported_on": "2026-06-05",
                "changed_element": "headline",
                "held_fixed": "audience and offer",
            },
        )
        comparison = ComparisonEvidence(
            comparison_id="ab_test",
            assignments=assignments,
            deliveries=(control, treatment),
        )
        evidence = _evidence(
            (control, treatment),
            comparisons=(comparison,),
        )
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertEqual(result.comparisons, ())
        comparison_ref = next(
            item for item in result.evidence_refs if item["source_id"] == "ab_test"
        )
        self.assertIn("incomplete", comparison_ref["detail"])
        self.assertIn("does not establish a winner", result.rationale)

    def test_completed_comparison_reports_arms_results_and_ids(self) -> None:
        request = _request()
        control = _delivery("delivery_control", "ad_control", count=2)
        treatment = _delivery(
            "delivery_treatment",
            "ad_treatment",
            count=4,
            secondary_num=2,
            secondary_den=20,
        )
        comparison = ComparisonEvidence(
            comparison_id="ab_test",
            assignments=(
                {
                    "comparison_id": "ab_test",
                    "arm_id": "arm_control",
                    "delivery_id": "delivery_control",
                    "reported_on": "2026-06-05",
                    "changed_element": "text only versus video",
                    "held_fixed": "copy, CTA, audience and spend",
                },
                {
                    "comparison_id": "ab_test",
                    "arm_id": "arm_treatment",
                    "delivery_id": "delivery_treatment",
                    "reported_on": "2026-06-05",
                    "changed_element": "text only versus video",
                    "held_fixed": "copy, CTA, audience and spend",
                },
            ),
            deliveries=(control, treatment),
        )
        evidence = _evidence(
            (control, treatment),
            comparisons=(comparison,),
        )
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        analyzed = result.comparisons[0]
        self.assertEqual(analyzed["status"], "analyzed")
        self.assertEqual(analyzed["comparison_id"], "ab_test")
        self.assertEqual(analyzed["arms"], ["arm_control", "arm_treatment"])
        self.assertEqual(
            analyzed["varied"],
            ["text only versus video"],
        )
        self.assertIn("2 confirmed qualifying outcomes", analyzed["finding"])
        self.assertIn("spend $10.00", analyzed["finding"])
        self.assertIn("meets limit", analyzed["finding"])
        reference_ids = {item["source_id"] for item in result.evidence_refs}
        self.assertTrue(
            {
                "ab_test",
                "arm_control",
                "arm_treatment",
                "delivery_control",
                "delivery_treatment",
            }.issubset(reference_ids)
        )

    def test_conflicting_arm_design_does_not_attribute_specific_change(self) -> None:
        request = _request()
        first = _delivery("delivery_1", "ad_control")
        second = _delivery("delivery_2", "ad_treatment")
        comparison = ComparisonEvidence(
            comparison_id="ab_conflict",
            assignments=(
                {
                    "comparison_id": "ab_conflict",
                    "arm_id": "arm_control",
                    "delivery_id": "delivery_1",
                    "reported_on": "2026-06-05",
                    "changed_element": "headline",
                    "held_fixed": "audience",
                },
                {
                    "comparison_id": "ab_conflict",
                    "arm_id": "arm_control",
                    "delivery_id": "delivery_2",
                    "reported_on": "2026-06-05",
                    "changed_element": "image",
                    "held_fixed": "audience",
                },
                {
                    "comparison_id": "ab_conflict",
                    "arm_id": "arm_treatment",
                    "delivery_id": "delivery_2",
                    "reported_on": "2026-06-05",
                    "changed_element": "image",
                    "held_fixed": "audience",
                },
            ),
            deliveries=(first, second),
        )
        evidence = _evidence((first, second), comparisons=(comparison,))
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertIn("design details conflict", result.comparisons[0]["finding"])
        self.assertIn("no specific creative element is attributed", result.comparisons[0]["finding"])

    def test_ineligible_peer_comparison_does_not_enter_comparison_output(self) -> None:
        request = _request()
        client = _delivery("delivery_client", "ad_client")
        peer = _delivery(
            "delivery_peer",
            "ad_peer",
            ad_source="peer",
            campaign_id="campaign_peer",
        )
        comparison = ComparisonEvidence(
            comparison_id="peer_test",
            assignments=(
                {
                    "comparison_id": "peer_test",
                    "arm_id": "client",
                    "delivery_id": "delivery_client",
                    "reported_on": "2026-06-05",
                    "changed_element": "image",
                    "held_fixed": "audience",
                },
                {
                    "comparison_id": "peer_test",
                    "arm_id": "peer",
                    "delivery_id": "delivery_peer",
                    "reported_on": "2026-06-05",
                    "changed_element": "image",
                    "held_fixed": "audience",
                },
            ),
            deliveries=(client, peer),
        )
        evidence = _evidence((client,), comparisons=(comparison,))
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertEqual(result.comparisons, ())
        self.assertNotIn(
            "peer_test",
            {item["source_id"] for item in result.evidence_refs},
        )

    def test_future_comparison_assignment_is_not_reported_or_cited(self) -> None:
        request = _request()
        control = _delivery("delivery_control", "ad_control")
        treatment = _delivery("delivery_treatment", "ad_treatment")
        comparison = ComparisonEvidence(
            comparison_id="future_test",
            assignments=(
                {
                    "comparison_id": "future_test",
                    "arm_id": "arm_control",
                    "delivery_id": "delivery_control",
                    "reported_on": "2026-06-06",
                    "changed_element": "headline",
                    "held_fixed": "audience",
                },
                {
                    "comparison_id": "future_test",
                    "arm_id": "arm_treatment",
                    "delivery_id": "delivery_treatment",
                    "reported_on": "2026-06-06",
                    "changed_element": "headline",
                    "held_fixed": "audience",
                },
            ),
            deliveries=(control, treatment),
        )
        evidence = _evidence(
            (control, treatment),
            comparisons=(comparison,),
        )
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertEqual(result.comparisons, ())
        self.assertNotIn(
            "future_test",
            {item["source_id"] for item in result.evidence_refs},
        )

    def test_future_reports_and_deliveries_are_not_cited(self) -> None:
        request = _request()
        future = _delivery(
            "delivery_future",
            delivery_date="2026-06-06",
            count=10,
        )
        evidence = _evidence((future,))
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        reference_ids = {item["source_id"] for item in result.evidence_refs}
        self.assertNotIn("delivery_future", reference_ids)
        self.assertNotIn("outcome_delivery_future", reference_ids)

    def test_test_price_and_allowance_are_checked_against_rollout_balance(self) -> None:
        request = _request(
            question="Reserve a test at $25 of media for each arm.",
            budget="100",
        )
        evidence = _evidence(
            (_delivery("delivery_rollout"),),
            brief_text=(
                "Campaign brief.\n- **Testing allowance** Up to USD 40"
            ),
        )
        allocation = _funding(
            request,
            evidence,
            AllocationProposal("ad_test", "scope_test", Decimal("70")),
        )
        proposal = ProposedComparison(
            arms=("current copy", "revised copy"),
            varied=("verification wording",),
            held_fixed=("same audience", "same offer"),
            decision_rule="Switch only if confirmed primary and secondary checks pass.",
            source_ids=("case_test",),
        )

        result = build_recommendation_layer(
            request,
            evidence,
            allocation,
            proposed_comparisons=(proposal,),
        )

        planned = result.comparisons[0]
        self.assertEqual(allocation.unallocated_budget_usd, Decimal("30"))
        self.assertEqual(planned["arm_costs_usd"], [25, 25])
        self.assertEqual(planned["estimated_cost_usd"], 50)
        self.assertEqual(planned["available_for_test_usd"], 30)
        self.assertEqual(planned["available_per_arm_usd"], 15)
        self.assertEqual(planned["per_arm_shortfall_usd"], 10)
        self.assertEqual(planned["shortfall_usd"], 20)
        self.assertFalse(planned["fits_budget"])

    def test_test_budget_room_is_calculated_after_rollout(self) -> None:
        request = _request(
            question="Reserve a test at $25 of media for each arm.",
            budget="150",
        )
        evidence = _evidence(
            (_delivery("delivery_rollout"),),
            brief_text=(
                "Campaign brief.\n- **Testing allowance** Up to USD 260"
            ),
        )
        allocation = _funding(
            request,
            evidence,
            AllocationProposal("ad_test", "scope_test", Decimal("90")),
        )
        proposal = ProposedComparison(
            arms=("current", "revised"),
            varied=("one line of copy",),
            held_fixed=("same audience",),
            decision_rule="Switch only when both confirmed metrics support it.",
            source_ids=("case_test",),
        )

        result = build_recommendation_layer(
            request,
            evidence,
            allocation,
            proposed_comparisons=(proposal,),
        )
        planned = result.comparisons[0]

        self.assertEqual(allocation.unallocated_budget_usd, Decimal("60"))
        self.assertEqual(planned["available_for_test_usd"], 60)
        self.assertEqual(planned["estimated_cost_usd"], 50)
        self.assertEqual(planned["room_above_minimum_usd"], 10)
        self.assertTrue(planned["fits_budget"])

    def test_one_time_fee_deadline_uncertainty_and_exactly_two_costs(self) -> None:
        request = _request(
            question="Test at $10 per arm plus a one-time fee of $5.",
            decision_deadline=date(2026, 6, 7),
        )
        evidence = _evidence(())
        allocation = _funding(request, evidence)
        proposal = ProposedComparison(
            arms=("control", "treatment"),
            varied=("one line of copy",),
            held_fixed=("same audience",),
            decision_rule="Switch only on settled, qualifying results.",
            source_ids=("case_test",),
        )

        result = build_recommendation_layer(
            request,
            evidence,
            allocation,
            proposed_comparisons=(proposal,),
        )

        planned = result.comparisons[0]
        self.assertEqual(planned["one_time_fees_usd"], 5)
        self.assertEqual(planned["estimated_cost_usd"], 25)
        self.assertIsNone(planned["fits_deadline"])
        self.assertIn("both delivery and reporting", planned["timing_note"])

        timed = ProposedComparison(
            arms=("control", "treatment"),
            varied=("one line of copy",),
            held_fixed=("same audience",),
            decision_rule="Switch only on settled, qualifying results.",
            source_ids=("case_test",),
            delivery_days=1,
            reporting_days=2,
            sample_size_per_arm=100,
        )
        timed_result = build_recommendation_layer(
            request,
            evidence,
            allocation,
            proposed_comparisons=(timed,),
        )
        self.assertEqual(timed_result.comparisons[0]["available_days_before_deadline"], 2)
        self.assertEqual(timed_result.comparisons[0]["estimated_total_days"], 3)
        self.assertEqual(timed_result.comparisons[0]["sample_size_per_arm"], 100)
        self.assertFalse(timed_result.comparisons[0]["fits_deadline"])
        self.assertIn("exceeds the time available", timed_result.rationale)

        with self.assertRaisesRegex(RecommendationError, "Exactly two"):
            build_recommendation_layer(
                request,
                evidence,
                allocation,
                proposed_comparisons=(
                    ProposedComparison(
                        arms=("control", "treatment"),
                        varied=("copy",),
                        held_fixed=("audience",),
                        decision_rule="Wait for settled results.",
                        source_ids=("case_test",),
                        arm_costs_usd=(Decimal("10"),),
                    ),
                ),
            )

    def test_scope_and_task4_budget_mismatch_are_rejected(self) -> None:
        request = _request()
        evidence = _evidence((_delivery("delivery_1"),))
        allocation = _funding(request, evidence)
        wrong_scope = _request()
        wrong_scope = MarketingRequest(
            **{
                **wrong_scope.__dict__,
                "case_id": "other_case",
            }
        )
        with self.assertRaisesRegex(RecommendationError, "case_id"):
            build_recommendation_layer(wrong_scope, evidence, allocation)

        corrupt = BudgetAllocation(
            total_budget_usd=Decimal("100"),
            allocated_budget_usd=Decimal("5"),
            unallocated_budget_usd=Decimal("95"),
            allocations=(),
            decisions=allocation.decisions,
            constraints=allocation.constraints,
            metrics=allocation.metrics,
        )
        with self.assertRaisesRegex(RecommendationError, "do not reconcile"):
            build_recommendation_layer(request, evidence, corrupt)

    def test_scope_mismatch_is_rejected_before_rendering_output(self) -> None:
        request = _request()
        delivery = _delivery("delivery_1", scope_id="scope_other")
        evidence = _evidence((delivery,))

        with self.assertRaisesRegex(ValueError, "scope"):
            allocate_budget(
                request,
                evidence,
                [],
            )

    def test_sample_case_video_timestamp_is_taken_from_source_segment(self) -> None:
        request = next(
            item
            for item in load_marketing_requests(
                DATASET_DIR / "sample_marketing_requests.csv"
            )
            if item.case_id == "case_01"
        )
        from data.database import ReadOnlyDatabase
        from data.evidence_retriever import EvidenceRetriever

        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)
        allocation = _funding(request, evidence)

        result = build_recommendation_layer(request, evidence, allocation)

        self.assertEqual(len(result.creative_recommendations), 1)
        creative = result.creative_recommendations[0]
        self.assertEqual(creative["ad_variant_id"], "ad_13")
        self.assertEqual(creative["reference"], "00:03\u201300:04")
        self.assertEqual(
            creative["proposed_change"],
            "Open with the phone shot and the on-screen line "
            "\u201cOrder ahead in the app.\u201d",
        )
        self.assertEqual(
            creative["reason"],
            "The phone shot gives viewers a clear next step. "
            "Test it up front and measure completed orders.",
        )
        refs = {item["source_id"] for item in result.evidence_refs}
        self.assertIn("video-segment_02", refs)
        self.assertIn("delivery_03", refs)
        self.assertEqual(
            [item["status"] for item in result.comparisons],
            ["analyzed", "proposed"],
        )
        self.assertEqual(
            result.comparisons[1]["arms"],
            [
                "current opening",
                "phone shot with \u201cOrder ahead in the app.\u201d first",
            ],
        )
        # Boston's test is settled at the cutoff, as in the worked plan.
        self.assertEqual(result.comparisons[0]["comparison_id"], "ab-test_01")
        self.assertIn("12% uninstalls missed the 10% limit", result.comparisons[0]["finding"])
        self.assertIn("1 future test proposal(s)", result.rationale)


if __name__ == "__main__":
    unittest.main()
