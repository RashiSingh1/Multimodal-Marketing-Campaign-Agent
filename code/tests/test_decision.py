
from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from data.evidence_retriever import (
    CaseEvidence,
    DeliveryEvidence,
    EvidenceRetriever,
    ReportEvidence,
    ScopeEvidence,
)
from data.database import ReadOnlyDatabase
from data.request_loader import (
    CampaignBrief,
    MarketingRequest,
    load_marketing_requests,
)
from decision.budget_allocator import (
    AllocationError,
    AllocationProposal,
    allocate_budget,
)
from decision.constraints import ConstraintError


AS_OF = date(2026, 6, 5)
DATASET_DIR = CODE_DIR.parent / "dataset"


def _request(budget: str = "60") -> MarketingRequest:
    return MarketingRequest(
        case_id="case_test",
        campaign_id="campaign_test",
        question="Allocate supported placements",
        as_of=AS_OF,
        decision_deadline=None,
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
    reported_on: str = "2026-06-05",
    settles_on: str | None = "2026-06-05",
    count: int | None = None,
    numerator: int | None = None,
    denominator: int | None = None,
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
    else:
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
    return ReportEvidence(record=record, settled_as_of=None)


def _delivery(
    delivery_id: str,
    *,
    ad_id: str = "ad_test",
    scope_id: str = "scope_test",
    spend: str = "10",
    outcome_count: int | None = 2,
    outcome_settles_on: str | None = "2026-06-05",
    secondary_numerator: int | None = 1,
    secondary_denominator: int | None = 20,
    secondary_settles_on: str | None = "2026-06-05",
    delivery_date: str = "2026-06-04",
    ad_source: str = "campaign",
    campaign_id: str = "campaign_test",
    scope_cap: float | Decimal | None = 50.0,
    eligible: int = 1,
) -> DeliveryEvidence:
    outcomes = (
        ()
        if outcome_count is None
        else (
            _report(
                f"outcome_{delivery_id}",
                delivery_id,
                kind="outcome",
                count=outcome_count,
                settles_on=outcome_settles_on,
            ),
        )
    )
    secondary = (
        ()
        if secondary_denominator is None
        else (
            _report(
                f"secondary_{delivery_id}",
                delivery_id,
                kind="secondary",
                numerator=secondary_numerator,
                denominator=secondary_denominator,
                settles_on=secondary_settles_on,
            ),
        )
    )
    scope = {
        "scope_id": scope_id,
        "case_id": "case_test",
        "country": "US",
        "region": "Boston",
        "audience": "eligible new customers",
        "platform": "Facebook",
        "channel": "facebook_feed",
        "device": "mobile",
        "os": "iOS",
        "language": "en-US",
        "age_band": "18+",
        "eligible": eligible,
        "max_spend_usd": scope_cap,
    }
    return DeliveryEvidence(
        delivery={
            "delivery_id": delivery_id,
            "scope_id": scope_id,
            "delivery_date": delivery_date,
            "spend_usd": spend,
            "ad_id": ad_id,
        },
        scope=scope,
        ad={
            "ad_id": ad_id,
            "campaign_id": campaign_id,
            "ad_source": ad_source,
        },
        outcomes=outcomes,
        secondary_reports=secondary,
        video_segments=(),
    )


def _evidence(
    deliveries: tuple[DeliveryEvidence, ...],
    *,
    scope_id: str = "scope_test",
    eligible: int = 1,
    scope_cap: float | None = 50.0,
    ad_limits: tuple[dict[str, object], ...] = (),
) -> CaseEvidence:
    scope = {
        "scope_id": scope_id,
        "case_id": "case_test",
        "country": "US",
        "region": "Boston",
        "audience": "eligible new customers",
        "platform": "Facebook",
        "channel": "facebook_feed",
        "device": "mobile",
        "os": "iOS",
        "language": "en-US",
        "age_band": "18+",
        "eligible": eligible,
        "max_spend_usd": scope_cap,
    }
    return CaseEvidence(
        case_id="case_test",
        as_of=AS_OF,
        brief=CampaignBrief("campaign_test", Path("brief.md"), "Test brief"),
        campaign_ads=(),
        scopes=(
            ScopeEvidence(
                scope=scope,
                deliveries=deliveries,
                ad_limits=ad_limits,
            ),
        ),
        comparisons=(),
    )


def _ad_limit(
    limit_id: str = "limit_test",
    *,
    ad_id: str = "ad_test",
    scope_id: str = "scope_test",
    max_spend: float | None = 40.0,
    remaining_capacity: int | None = 5,
    reported_on: str = "2026-06-05",
    effective_on: str = "2026-06-05",
    reason: str = "Synthetic test cap",
) -> dict[str, object]:
    return {
        "limit_id": limit_id,
        "scope_id": scope_id,
        "ad_id": ad_id,
        "max_spend_usd": max_spend,
        "remaining_capacity": remaining_capacity,
        "reported_on": reported_on,
        "effective_on": effective_on,
        "reason": reason,
    }


class BudgetAllocationTests(unittest.TestCase):
    def test_automatic_allocation_ranks_by_primary_metric_and_respects_caps(self) -> None:
        less_efficient = _delivery(
            "delivery_b",
            ad_id="ad_b",
            spend="10",
            outcome_count=1,
            scope_cap=Decimal("100"),
        )
        more_efficient = _delivery(
            "delivery_a",
            ad_id="ad_a",
            spend="10",
            outcome_count=2,
            scope_cap=Decimal("100"),
        )
        limits = (
            _ad_limit("limit_b", ad_id="ad_b", max_spend=30.0, remaining_capacity=None),
            _ad_limit("limit_a", ad_id="ad_a", max_spend=20.0, remaining_capacity=None),
        )

        result = allocate_budget(
            _request(budget="60"),
            _evidence(
                (less_efficient, more_efficient),
                scope_cap=100.0,
                ad_limits=limits,
            ),
            None,
        )

        self.assertEqual(
            [(item.ad_variant_id, item.allocation_usd) for item in result.allocations],
            [("ad_a", Decimal("20.00")), ("ad_b", Decimal("30.00"))],
        )
        self.assertEqual(result.unallocated_budget_usd, Decimal("10.00"))

    def test_automatic_allocation_uses_stable_ids_for_objective_ties(self) -> None:
        second = _delivery(
            "delivery_b",
            ad_id="ad_b",
            scope_cap=Decimal("100"),
        )
        first = _delivery(
            "delivery_a",
            ad_id="ad_a",
            scope_cap=Decimal("100"),
        )

        result = allocate_budget(
            _request(budget="15"),
            _evidence((second, first), scope_cap=100.0),
            None,
        )

        self.assertEqual(
            [(item.ad_variant_id, item.allocation_usd) for item in result.allocations],
            [("ad_a", Decimal("15.00"))],
        )

    def test_automatic_allocation_supports_max_outcomes_and_net_value_objectives(self) -> None:
        efficient = _delivery(
            "delivery_efficient",
            ad_id="ad_a",
            spend="1",
            outcome_count=1,
            scope_cap=Decimal("100"),
        )
        higher_volume = _delivery(
            "delivery_volume",
            ad_id="ad_b",
            spend="10",
            outcome_count=2,
            scope_cap=Decimal("100"),
        )
        evidence = _evidence(
            (efficient, higher_volume),
            scope_cap=100.0,
        )

        max_request = replace(
            _request(budget="15"),
            objective="max_confirmed_outcomes",
            outcome_value_usd=Decimal("20"),
        )
        max_result = allocate_budget(max_request, evidence, None)
        self.assertEqual(
            [item.ad_variant_id for item in max_result.allocations],
            ["ad_b"],
        )

        net_request = replace(
            _request(budget="15"),
            objective="net_value",
            outcome_value_usd=Decimal("20"),
        )
        net_result = allocate_budget(net_request, evidence, None)
        self.assertEqual(
            [item.ad_variant_id for item in net_result.allocations],
            ["ad_a"],
        )

    def test_automatic_allocation_rejects_pending_and_failed_guardrail_candidates(self) -> None:
        pending = _delivery(
            "delivery_pending",
            ad_id="ad_pending",
            outcome_settles_on="2026-06-06",
            scope_cap=Decimal("100"),
        )
        guardrail_failure = _delivery(
            "delivery_failed",
            ad_id="ad_failed",
            secondary_numerator=4,
            secondary_denominator=20,
            scope_cap=Decimal("100"),
        )
        passing = _delivery(
            "delivery_passing",
            ad_id="ad_passing",
            scope_cap=Decimal("100"),
        )
        result = allocate_budget(
            _request(),
            _evidence(
                (pending, guardrail_failure, passing),
                scope_cap=100.0,
            ),
            None,
        )

        self.assertEqual(
            [item.ad_variant_id for item in result.allocations],
            ["ad_passing"],
        )
        reasons = {
            decision.proposal.ad_variant_id: decision.reasons
            for decision in result.decisions
        }
        self.assertIn("primary_not_confirmed", reasons["ad_pending"])
        self.assertIn("secondary_limit_not_met", reasons["ad_failed"])

    def test_automatic_allocation_shrinks_to_finite_capacity(self) -> None:
        delivery = _delivery("delivery_1")

        result = allocate_budget(
            _request(),
            _evidence(
                (delivery,),
                ad_limits=(
                    _ad_limit(
                        max_spend=40.0,
                        remaining_capacity=5,
                    ),
                ),
            ),
            None,
        )

        # case_01 in sample_output.csv funds $55 against 12 remaining units, so
        # a positive capacity bounds spend instead of blocking it.
        placement = result.metrics.placements[0]
        rate = Decimal(placement.outcome_count) / placement.measured_spend_usd
        funded = result.allocations[0].allocation_usd
        self.assertGreater(funded, 0)
        self.assertLessEqual(funded * rate, 5)
        self.assertLessEqual(result.decisions[0].proposal.proposed_outcome_units, 5)

    def test_integration_with_task2_evidence_and_task3_metrics(self) -> None:
        request = next(
            item
            for item in load_marketing_requests(
                DATASET_DIR / "sample_marketing_requests.csv"
            )
            if item.case_id == "case_01"
        )
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)

        result = allocate_budget(
            request,
            evidence,
            [AllocationProposal("ad_13", "scope_110", Decimal("20"))],
        )

        placement = next(
            item
            for item in result.metrics.placements
            if item.ad_variant_id == "ad_13" and item.scope_id == "scope_110"
        )
        self.assertEqual(placement.primary.status, "confirmed")
        self.assertEqual(placement.primary.value, Decimal("6.00"))
        self.assertEqual(placement.secondary.value, Decimal("12.00"))
        self.assertFalse(placement.secondary.meets_limit)
        self.assertEqual(result.allocations, ())
        self.assertEqual(
            result.decisions[0].status,
            "rejected",
        )
        self.assertIn("secondary_limit_not_met", result.decisions[0].reasons)

        # Seattle text has an uninstall review open until June 8.
        pending = allocate_budget(
            request,
            evidence,
            [AllocationProposal("ad_12", "scope_29", Decimal("20"))],
        )
        self.assertEqual(pending.allocations, ())
        self.assertIn("secondary_not_confirmed", pending.decisions[0].reasons)

    def test_caps_proposal_by_scope_and_ad_limit_and_preserves_sources(self) -> None:
        delivery = _delivery("delivery_1")
        result = allocate_budget(
            _request(),
            _evidence((delivery,), ad_limits=(_ad_limit(),)),
            [
                AllocationProposal(
                    "ad_test",
                    "scope_test",
                    Decimal("55"),
                    proposed_outcome_units=1,
                )
            ],
        )

        self.assertEqual(result.allocated_budget_usd, Decimal("40.00"))
        self.assertEqual(result.unallocated_budget_usd, Decimal("20"))
        self.assertEqual(
            result.allocations_json(),
            [
                {
                    "ad_variant_id": "ad_test",
                    "scope": {"scope_id": "scope_test"},
                    "allocation_usd": 40.0,
                }
            ],
        )
        self.assertEqual(
            result.allocations[0].source_ids,
            (
                "limit_test",
                "outcome_delivery_1",
                "scope_test",
                "secondary_delivery_1",
            ),
        )
        self.assertIn("proposal_capped", result.decisions[0].reasons)

    def test_budget_limit_obeys_caller_priority_and_reconciles(self) -> None:
        first = _delivery("delivery_1", ad_id="ad_1", scope_cap=Decimal("100"))
        second = _delivery("delivery_2", ad_id="ad_2", scope_cap=Decimal("100"))
        evidence = _evidence((first, second), scope_cap=Decimal("100"))

        result = allocate_budget(
            _request(budget="50"),
            evidence,
            [
                AllocationProposal("ad_1", "scope_test", Decimal("40")),
                AllocationProposal("ad_2", "scope_test", Decimal("40")),
            ],
        )

        self.assertEqual(
            [allocation.allocation_usd for allocation in result.allocations],
            [Decimal("40.00"), Decimal("10.00")],
        )
        self.assertEqual(result.allocated_budget_usd, Decimal("50.00"))
        self.assertEqual(result.unallocated_budget_usd, Decimal("0"))
        self.assertIn("proposal_capped", result.decisions[1].reasons)

    def test_pending_primary_or_secondary_evidence_is_rejected(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcome_settles_on="2026-06-06",
            secondary_settles_on="2026-06-06",
        )

        result = allocate_budget(
            _request(),
            _evidence((delivery,)),
            [AllocationProposal("ad_test", "scope_test", Decimal("20"))],
        )

        self.assertEqual(result.allocations, ())
        self.assertEqual(result.unallocated_budget_usd, Decimal("60"))
        self.assertIn("primary_not_confirmed", result.decisions[0].reasons)
        self.assertIn("secondary_not_confirmed", result.decisions[0].reasons)

    def test_secondary_limit_failure_is_rejected(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary_numerator=4,
            secondary_denominator=20,
        )

        result = allocate_budget(
            _request(),
            _evidence((delivery,)),
            [AllocationProposal("ad_test", "scope_test", Decimal("20"))],
        )

        self.assertEqual(result.allocations, ())
        self.assertIn("secondary_limit_not_met", result.decisions[0].reasons)

    def test_measured_zero_outcomes_do_not_support_funding(self) -> None:
        delivery = _delivery("delivery_1", outcome_count=0)

        result = allocate_budget(
            _request(),
            _evidence((delivery,)),
            [AllocationProposal("ad_test", "scope_test", Decimal("20"))],
        )

        self.assertEqual(result.allocations, ())
        self.assertIn(
            "no_confirmed_qualifying_outcomes",
            result.decisions[0].reasons,
        )

    def test_minimum_confirmed_outcomes_threshold_boundaries(self) -> None:
        request = replace(_request(), minimum_confirmed_outcomes=3)
        deliveries = (
            _delivery("below", ad_id="ad_below", outcome_count=2, scope_cap=100.0),
            _delivery("equal", ad_id="ad_equal", outcome_count=3, scope_cap=100.0),
            _delivery("above", ad_id="ad_above", outcome_count=4, scope_cap=100.0),
        )
        result = allocate_budget(
            request,
            _evidence(deliveries, scope_cap=100.0),
            [
                AllocationProposal(ad_id, "scope_test", Decimal("10"))
                for ad_id in ("ad_below", "ad_equal", "ad_above")
            ],
        )

        self.assertEqual(
            [allocation.ad_variant_id for allocation in result.allocations],
            ["ad_equal", "ad_above"],
        )
        reasons = {
            decision.proposal.ad_variant_id: decision.reasons
            for decision in result.decisions
        }
        self.assertIn("minimum_confirmed_outcomes_not_met", reasons["ad_below"])
        self.assertNotIn("minimum_confirmed_outcomes_not_met", reasons["ad_equal"])

    def test_unavailable_outcomes_do_not_become_threshold_failures(self) -> None:
        request = replace(_request(), minimum_confirmed_outcomes=3)
        result = allocate_budget(
            request,
            _evidence(
                (
                    _delivery(
                        "pending",
                        outcome_count=2,
                        outcome_settles_on="2026-06-06",
                    ),
                )
            ),
            [AllocationProposal("ad_test", "scope_test", Decimal("10"))],
        )

        self.assertIn("primary_not_confirmed", result.decisions[0].reasons)
        self.assertNotIn(
            "minimum_confirmed_outcomes_not_met",
            result.decisions[0].reasons,
        )

    def test_signed_reservation_uses_historical_rate_incentive_and_one_alternative(self) -> None:
        request = replace(
            _request(budget="100"),
            objective="net_value",
            question=(
                "Choose between full-budget alternatives using the reservation "
                "price and signed contribution terms."
            ),
            incentive_cost_usd=Decimal("2"),
        )
        delivery_a = _delivery(
            "delivery_a",
            ad_id="ad_a",
            spend="50",
            outcome_count=10,
            scope_cap=100.0,
        )
        delivery_b = _delivery(
            "delivery_b",
            ad_id="ad_b",
            spend="50",
            outcome_count=10,
            scope_cap=100.0,
        )
        limits = (
            _ad_limit(
                "signed_a",
                ad_id="ad_a",
                max_spend=40.0,
                remaining_capacity=None,
                reason=(
                    "Signed account finance terms for this full $40 booking. "
                    "Contribution is $12.00 per qualifying order, before the "
                    "per-order incentive."
                ),
            ),
            _ad_limit(
                "signed_b",
                ad_id="ad_b",
                max_spend=40.0,
                remaining_capacity=None,
                reason=(
                    "Signed account finance terms for this full $40 booking. "
                    "Contribution is $6.00 per qualifying order, before the "
                    "per-order incentive."
                ),
            ),
        )
        result = allocate_budget(
            request,
            _evidence((delivery_a, delivery_b), scope_cap=100.0, ad_limits=limits),
        )

        self.assertEqual(len(result.allocations), 1)
        self.assertEqual(result.allocations[0].ad_variant_id, "ad_a")
        self.assertEqual(result.allocations[0].allocation_usd, Decimal("40.00"))
        placement = next(
            item for item in result.metrics.placements
            if item.ad_variant_id == "ad_a"
        )
        self.assertEqual(placement.primary.status, "projected")
        self.assertEqual(placement.projected_outcome_count, 8)
        self.assertEqual(placement.primary.value, Decimal("40.00"))
        self.assertIn("signed_a", placement.primary.source_ids)

    def test_signed_reservation_with_nonpositive_net_value_is_not_funded(self) -> None:
        request = replace(
            _request(budget="100"),
            objective="net_value",
            question="Compare full-budget alternatives and reservation price.",
            incentive_cost_usd=Decimal("2"),
        )
        delivery = _delivery("delivery_1", spend="50", outcome_count=10)
        limit = _ad_limit(
            ad_id="ad_test",
            max_spend=40.0,
            remaining_capacity=None,
            reason=(
                "Signed account finance terms for this full $40 booking. "
                "Contribution is $3.00 per qualifying order, before the "
                "per-order incentive."
            ),
        )

        result = allocate_budget(
            request,
            _evidence((delivery,), ad_limits=(limit,)),
            [
                AllocationProposal(
                    "ad_test",
                    "scope_test",
                    Decimal("40"),
                )
            ],
        )

        self.assertEqual(result.allocations, ())
        self.assertEqual(
            result.metrics.placements[0].primary.value,
            Decimal("-32.00"),
        )
        self.assertIn("nonpositive_net_value", result.decisions[0].reasons)

    def test_zero_spend_cap_or_zero_remaining_capacity_blocks_allocation(self) -> None:
        delivery = _delivery("delivery_1")
        for limit in (
            _ad_limit(max_spend=0.0, remaining_capacity=5),
            _ad_limit(max_spend=40.0, remaining_capacity=0),
        ):
            with self.subTest(limit=limit):
                result = allocate_budget(
                    _request(),
                    _evidence((delivery,), ad_limits=(limit,)),
                    [AllocationProposal("ad_test", "scope_test", Decimal("20"))],
                )
                self.assertEqual(result.allocations, ())
                self.assertFalse(result.constraints[("scope_test", "ad_test")].fundable)

    def test_positive_capacity_rejects_unspecified_unit_proposal(self) -> None:
        delivery = _delivery("delivery_1")
        evidence = _evidence(
            (delivery,),
            ad_limits=(
                _ad_limit(max_spend=40.0, remaining_capacity=5),
            ),
        )

        unspecified = allocate_budget(
            _request(),
            evidence,
            [AllocationProposal("ad_test", "scope_test", Decimal("55"))],
        )
        self.assertEqual(unspecified.allocations, ())
        self.assertEqual(unspecified.unallocated_budget_usd, Decimal("60"))
        self.assertIn("capacity_demand_unspecified", unspecified.decisions[0].reasons)

        specified = allocate_budget(
            _request(),
            evidence,
            [
                AllocationProposal(
                    "ad_test",
                    "scope_test",
                    Decimal("55"),
                    proposed_outcome_units=5,
                )
            ],
        )
        self.assertEqual(
            specified.constraints[("scope_test", "ad_test")].remaining_capacity,
            5,
        )
        self.assertEqual(
            specified.allocations[0].allocation_usd,
            Decimal("40.00"),
        )
        self.assertEqual(
            specified.decisions[0].proposal.proposed_outcome_units,
            5,
        )

    def test_positive_capacity_rejects_proposed_units_above_limit(self) -> None:
        delivery = _delivery("delivery_1")
        result = allocate_budget(
            _request(),
            _evidence(
                (delivery,),
                ad_limits=(
                    _ad_limit(max_spend=40.0, remaining_capacity=2),
                ),
            ),
            [
                AllocationProposal(
                    "ad_test",
                    "scope_test",
                    Decimal("20"),
                    proposed_outcome_units=3,
                )
            ],
        )

        self.assertEqual(result.allocations, ())
        self.assertEqual(result.unallocated_budget_usd, Decimal("60"))
        self.assertIn(
            "remaining_capacity_exceeded",
            result.decisions[0].reasons,
        )

    def test_future_or_unreported_ad_limit_does_not_constrain_current_proposal(self) -> None:
        delivery = _delivery("delivery_1")
        limits = (
            _ad_limit(
                "reported_later",
                max_spend=0.0,
                reported_on="2026-06-06",
                effective_on="2026-06-05",
            ),
            _ad_limit(
                "effective_later",
                max_spend=0.0,
                reported_on="2026-06-05",
                effective_on="2026-06-06",
            ),
        )

        result = allocate_budget(
            _request(),
            _evidence((delivery,), ad_limits=limits),
            [AllocationProposal("ad_test", "scope_test", Decimal("20"))],
        )

        self.assertEqual(result.allocations[0].allocation_usd, Decimal("20.00"))
        self.assertNotIn("reported_later", result.allocations[0].source_ids)
        self.assertNotIn("effective_later", result.allocations[0].source_ids)

    def test_scope_and_campaign_eligibility_are_enforced(self) -> None:
        ineligible_delivery = _delivery("delivery_1", eligible=0)
        ineligible = _evidence((ineligible_delivery,), eligible=0)

        result = allocate_budget(
            _request(),
            ineligible,
            [],
        )
        self.assertEqual(result.allocations, ())

        peer_delivery = _delivery("delivery_peer", ad_source="peer")
        with self.assertRaisesRegex(AllocationError, "unmeasured or ineligible"):
            allocate_budget(
                _request(),
                _evidence((peer_delivery,)),
                [AllocationProposal("ad_test", "scope_test", Decimal("10"))],
            )

    def test_scope_cap_is_shared_across_proposals(self) -> None:
        first = _delivery("delivery_1", ad_id="ad_1", scope_cap=Decimal("30"))
        second = _delivery("delivery_2", ad_id="ad_2", scope_cap=Decimal("30"))
        result = allocate_budget(
            _request(budget="100"),
            _evidence((first, second), scope_cap=Decimal("30")),
            [
                AllocationProposal("ad_1", "scope_test", Decimal("20")),
                AllocationProposal("ad_2", "scope_test", Decimal("20")),
            ],
        )

        self.assertEqual(result.allocated_budget_usd, Decimal("30.00"))
        self.assertEqual(result.unallocated_budget_usd, Decimal("70"))
        self.assertEqual(
            [item.allocation_usd for item in result.allocations],
            [Decimal("20.00"), Decimal("10.00")],
        )

    def test_unknown_duplicate_and_invalid_proposals_raise(self) -> None:
        delivery = _delivery("delivery_1")
        evidence = _evidence((delivery,))
        valid = AllocationProposal("ad_test", "scope_test", Decimal("10"))

        with self.assertRaisesRegex(AllocationError, "unmeasured or ineligible"):
            allocate_budget(
                _request(),
                evidence,
                [AllocationProposal("unknown_ad", "scope_test", Decimal("10"))],
            )
        with self.assertRaisesRegex(AllocationError, "Duplicate"):
            allocate_budget(_request(), evidence, [valid, valid])
        with self.assertRaisesRegex(AllocationError, "must not be negative"):
            allocate_budget(
                _request(),
                evidence,
                [AllocationProposal("ad_test", "scope_test", Decimal("-1"))],
            )
        with self.assertRaisesRegex(AllocationError, "Non-finite"):
            allocate_budget(
                _request(),
                evidence,
                [AllocationProposal("ad_test", "scope_test", Decimal("NaN"))],
            )
        with self.assertRaisesRegex(AllocationError, "nonnegative integer"):
            allocate_budget(
                _request(),
                evidence,
                [
                    AllocationProposal(
                        "ad_test",
                        "scope_test",
                        Decimal("10"),
                        proposed_outcome_units=-1,
                    )
                ],
            )
        with self.assertRaisesRegex(AllocationError, "must not be negative"):
            allocate_budget(
                _request(budget="-1"),
                evidence,
                [],
            )

    def test_fractional_cent_proposal_is_floored_without_exceeding_request(self) -> None:
        delivery = _delivery("delivery_1", scope_cap=Decimal("5"))
        result = allocate_budget(
            _request(budget="1.009"),
            _evidence((delivery,), scope_cap=Decimal("5")),
            [AllocationProposal("ad_test", "scope_test", Decimal("1.009"))],
        )

        self.assertEqual(result.allocations[0].allocation_usd, Decimal("1.00"))
        self.assertEqual(result.allocated_budget_usd, Decimal("1.00"))
        self.assertEqual(result.unallocated_budget_usd, Decimal("0.009"))

    def test_malformed_ad_limit_is_reported(self) -> None:
        delivery = _delivery("delivery_1")
        with self.assertRaisesRegex(ConstraintError, "Invalid ad limit"):
            allocate_budget(
                _request(),
                _evidence(
                    (delivery,),
                    ad_limits=(_ad_limit(max_spend=-1.0),),
                ),
                [AllocationProposal("ad_test", "scope_test", Decimal("10"))],
            )

    def test_request_budget_exhaustion_and_sub_cent_proposal_are_explicit(self) -> None:
        delivery = _delivery("delivery_1", scope_cap=Decimal("50"))
        exhausted = allocate_budget(
            _request(budget="0"),
            _evidence((delivery,)),
            [AllocationProposal("ad_test", "scope_test", Decimal("10"))],
        )
        self.assertEqual(exhausted.allocations, ())
        self.assertIn("request_budget_exhausted", exhausted.decisions[0].reasons)

        sub_cent = allocate_budget(
            _request(),
            _evidence((delivery,)),
            [AllocationProposal("ad_test", "scope_test", Decimal("0.009"))],
        )
        self.assertEqual(sub_cent.allocations, ())
        self.assertIn(
            "below_minimum_currency_unit",
            sub_cent.decisions[0].reasons,
        )

    def test_nonpositive_scope_cap_is_visible_and_blocks_allocation(self) -> None:
        delivery = _delivery("delivery_1", scope_cap=Decimal("0"))
        result = allocate_budget(
            _request(),
            _evidence((delivery,), scope_cap=Decimal("0")),
            [AllocationProposal("ad_test", "scope_test", Decimal("10"))],
        )

        self.assertEqual(result.allocations, ())
        self.assertEqual(
            result.constraints[("scope_test", "ad_test")].max_allocation_usd,
            Decimal("0"),
        )


if __name__ == "__main__":
    unittest.main()
