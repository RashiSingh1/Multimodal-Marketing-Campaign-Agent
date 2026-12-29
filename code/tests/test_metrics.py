
from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from analysis.metrics import (
    MetricCalculationError,
    calculate_metrics,
)
from data.evidence_retriever import (
    CaseEvidence,
    ComparisonEvidence,
    DeliveryEvidence,
    ReportEvidence,
    ScopeEvidence,
)
from data.request_loader import CampaignBrief, MarketingRequest


AS_OF = date(2026, 6, 5)
CAMPAIGN_ID = "campaign_test"
SCOPE_ID = "scope_test"


def _request(
    *,
    objective: str = "cost_per_outcome",
    outcome_value: Decimal | None = None,
    incentive_cost: Decimal | None = None,
    secondary_metric: str = "return_rate",
    operator: str = "<=",
    limit: Decimal = Decimal("10"),
) -> MarketingRequest:
    return MarketingRequest(
        case_id="case_test",
        campaign_id=CAMPAIGN_ID,
        question="Test request",
        as_of=AS_OF,
        decision_deadline=None,
        budget_usd=Decimal("100"),
        objective=objective,
        success_event="qualified_order",
        outcome_value_usd=outcome_value,
        incentive_cost_usd=incentive_cost,
        secondary_metric=secondary_metric,
        secondary_operator=operator,
        secondary_limit_pct=limit,
        source_fields={},
    )


def _outcome(
    report_id: str,
    delivery_id: str,
    count: int,
    *,
    reported_on: str = "2026-06-05",
    settles_on: str | None = "2026-06-05",
    event: str = "qualified_order",
    stage: str = "outcome",
    definition: str | None = "qualified paid order",
) -> ReportEvidence:
    return ReportEvidence(
        record={
            "report_id": report_id,
            "delivery_id": delivery_id,
            "event": event,
            "stage": stage,
            "count": count,
            "reported_on": reported_on,
            "settles_on": settles_on,
            "measurement_definition": definition,
        },
        settled_as_of=None,
    )


def _secondary(
    report_id: str,
    delivery_id: str,
    numerator: int | None,
    denominator: int | None,
    *,
    reported_on: str = "2026-06-05",
    settles_on: str | None = "2026-06-05",
    window_days: int | None = 7,
    metric: str = "return_rate",
) -> ReportEvidence:
    return ReportEvidence(
        record={
            "report_id": report_id,
            "delivery_id": delivery_id,
            "metric": metric,
            "numerator": numerator,
            "denominator": denominator,
            "window_days": window_days,
            "reported_on": reported_on,
            "settles_on": settles_on,
        },
        settled_as_of=None,
    )


def _delivery(
    delivery_id: str,
    *,
    ad_id: str = "ad_test",
    scope_id: str = SCOPE_ID,
    delivery_date: str = "2026-06-04",
    spend: str = "10",
    outcomes: tuple[ReportEvidence, ...] = (),
    secondary: tuple[ReportEvidence, ...] = (),
    case_id: str = "case_test",
    campaign_id: str = CAMPAIGN_ID,
    region: str = "Boston",
    eligible: int = 1,
    ad_source: str = "campaign",
) -> DeliveryEvidence:
    return DeliveryEvidence(
        delivery={
            "delivery_id": delivery_id,
            "scope_id": scope_id,
            "delivery_date": delivery_date,
            "spend_usd": spend,
            "ad_id": ad_id,
        },
        scope={
            "scope_id": scope_id,
            "case_id": case_id,
            "country": "US",
            "region": region,
            "audience": "new customers",
            "platform": "social",
            "channel": "feed",
            "device": "mobile",
            "os": "iOS",
            "language": "en",
            "age_band": "18+",
            "eligible": eligible,
        },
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
    comparisons: tuple[ComparisonEvidence, ...] = (),
    case_id: str = "case_test",
    campaign_id: str = CAMPAIGN_ID,
    eligible: int = 1,
) -> CaseEvidence:
    scope = {
        "scope_id": SCOPE_ID,
        "case_id": case_id,
        "country": "US",
        "region": "Boston",
        "audience": "new customers",
        "platform": "social",
        "channel": "feed",
        "device": "mobile",
        "os": "iOS",
        "language": "en",
        "age_band": "18+",
        "eligible": eligible,
    }
    return CaseEvidence(
        case_id=case_id,
        as_of=AS_OF,
        brief=CampaignBrief(campaign_id, Path("brief.md"), "Test brief"),
        campaign_ads=(),
        scopes=(
            ScopeEvidence(
                scope=scope,
                deliveries=deliveries,
                ad_limits=(),
            ),
        ),
        comparisons=comparisons,
    )


class PrimaryMetricTests(unittest.TestCase):

    def test_cost_per_outcome_uses_spend_and_settled_qualifying_count(self) -> None:
        delivery = _delivery(
            "delivery_1",
            spend="12",
            outcomes=(_outcome("outcome_1", "delivery_1", 3),),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].primary

        self.assertEqual(metric.value, Decimal("4.00"))
        self.assertEqual(metric.unit, "USD")
        self.assertEqual(metric.status, "confirmed")
        self.assertEqual(metric.source_ids, ("outcome_1",))

    def test_published_outcome_without_outstanding_settlement_is_confirmed(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(
                _outcome("outcome_1", "delivery_1", 7, settles_on=None),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].primary

        self.assertEqual(metric.value, Decimal("1.43"))
        self.assertEqual(metric.status, "confirmed")
        self.assertEqual(result.placements[0].outcome_count, 7)

    def test_missing_count_is_pending_with_or_without_a_settlement_date(self) -> None:
        for settles_on in (None, "2026-06-04", "2026-06-09"):
            with self.subTest(settles_on=settles_on):
                delivery = _delivery(
                    "delivery_1",
                    outcomes=(
                        _outcome(
                            "outcome_1", "delivery_1", None, settles_on=settles_on
                        ),
                    ),
                )

                result = calculate_metrics(_request(), _evidence((delivery,)))
                metric = result.placements[0].primary

                self.assertIsNone(metric.value)
                self.assertEqual(metric.status, "pending")
                self.assertIsNone(result.placements[0].outcome_count)

    def test_newer_operational_export_does_not_replace_a_reconciliation(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(
                _outcome(
                    "signed", "delivery_1", 5, reported_on="2026-06-03",
                    settles_on=None,
                    definition="Signed seven-day reconciliation.",
                ),
                _outcome(
                    "dashboard", "delivery_1", 9, reported_on="2026-06-05",
                    settles_on=None,
                    definition=(
                        "Operational dashboard export. Includes repeated "
                        "submissions."
                    ),
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        self.assertEqual(result.placements[0].outcome_count, 5)
        self.assertEqual(result.placements[0].primary.source_ids, ("signed",))

    def test_max_confirmed_outcomes_returns_count_and_preserves_measured_zero(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(_outcome("outcome_1", "delivery_1", 0),),
        )

        result = calculate_metrics(
            _request(objective="max_confirmed_outcomes"),
            _evidence((delivery,)),
        )

        self.assertEqual(result.placements[0].primary.value, 0)
        self.assertEqual(result.placements[0].primary.status, "confirmed")
        self.assertEqual(result.placements[0].outcome_count, 0)

    def test_missing_outcome_evidence_is_unavailable_not_zero(self) -> None:
        result = calculate_metrics(
            _request(objective="max_confirmed_outcomes"),
            _evidence((_delivery("delivery_1"),)),
        )

        self.assertIsNone(result.placements[0].primary.value)
        self.assertIsNone(result.placements[0].outcome_count)
        self.assertEqual(result.placements[0].primary.status, "unavailable")

    def test_unsettled_outcome_is_not_counted_as_confirmed(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(
                _outcome(
                    "outcome_1",
                    "delivery_1",
                    7,
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        self.assertIsNone(result.placements[0].primary.value)
        self.assertIsNone(result.placements[0].outcome_count)
        self.assertEqual(result.placements[0].primary.status, "pending")

    def test_latest_as_of_outcome_snapshot_does_not_fall_back_to_old_settled_count(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(
                _outcome(
                    "outcome_old",
                    "delivery_1",
                    2,
                    reported_on="2026-06-04",
                    settles_on="2026-06-04",
                ),
                _outcome(
                    "outcome_latest",
                    "delivery_1",
                    5,
                    reported_on="2026-06-05",
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        metric = result.placements[0].primary
        self.assertEqual(metric.status, "pending")
        self.assertIsNone(metric.value)
        self.assertEqual(metric.source_ids, ("outcome_latest",))

    def test_partial_window_uses_only_spend_and_outcomes_from_settled_deliveries(self) -> None:
        settled = _delivery(
            "delivery_settled",
            spend="10",
            outcomes=(_outcome("outcome_settled", "delivery_settled", 2),),
        )
        pending = _delivery(
            "delivery_pending",
            spend="100",
            outcomes=(
                _outcome(
                    "outcome_pending",
                    "delivery_pending",
                    100,
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((settled, pending)))
        placement = result.placements[0]

        self.assertEqual(placement.primary.value, Decimal("5.00"))
        self.assertEqual(placement.primary.status, "partial_window")
        self.assertEqual(placement.outcome_count, 2)
        self.assertEqual(placement.measured_spend_usd, Decimal("10"))
        self.assertEqual(
            placement.primary.source_ids,
            ("outcome_pending", "outcome_settled"),
        )

    def test_net_value_uses_value_less_per_outcome_incentive_and_ad_spend(self) -> None:
        delivery = _delivery(
            "delivery_1",
            spend="58",
            outcomes=(_outcome("outcome_1", "delivery_1", 19),),
        )

        result = calculate_metrics(
            _request(
                objective="net_value",
                outcome_value=Decimal("26"),
                incentive_cost=Decimal("2"),
            ),
            _evidence((delivery,)),
        )

        self.assertEqual(result.placements[0].primary.value, Decimal("398.00"))

        no_incentive_result = calculate_metrics(
            _request(objective="net_value", outcome_value=Decimal("26")),
            _evidence((delivery,)),
        )
        self.assertEqual(
            no_incentive_result.placements[0].primary.value,
            Decimal("436.00"),
        )

    def test_scope_from_another_case_is_rejected(self) -> None:
        delivery = _delivery("delivery_1", case_id="other_case")

        with self.assertRaisesRegex(MetricCalculationError, "another case"):
            calculate_metrics(_request(), _evidence((delivery,)))

    def test_peer_ad_is_not_included_even_when_campaign_id_matches(self) -> None:
        delivery = _delivery(
            "delivery_peer",
            ad_source="peer",
            outcomes=(_outcome("outcome_peer", "delivery_peer", 1),),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        self.assertEqual(result.placements, ())

    def test_ineligible_scope_is_not_returned_as_a_fundable_metric(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(_outcome("outcome_1", "delivery_1", 2),),
            eligible=0,
        )

        result = calculate_metrics(
            _request(),
            _evidence((delivery,), eligible=0),
        )

        self.assertEqual(result.placements, ())

    def test_cost_and_rate_rounding_are_decimal_and_half_up(self) -> None:
        delivery = _delivery(
            "delivery_1",
            spend="1",
            outcomes=(_outcome("outcome_1", "delivery_1", 3),),
            secondary=(_secondary("secondary_1", "delivery_1", 1, 6),),
        )

        result = calculate_metrics(
            _request(limit=Decimal("16.66")),
            _evidence((delivery,)),
        )
        placement = result.placements[0]

        self.assertEqual(placement.primary.value, Decimal("0.33"))
        self.assertEqual(placement.secondary.value, Decimal("16.67"))
        self.assertFalse(placement.secondary.meets_limit)
        self.assertEqual(
            placement.to_dict()["secondary"]["value"],
            16.67,
        )


class SecondaryMetricTests(unittest.TestCase):

    def test_secondary_rate_aggregates_counts_and_checks_limit(self) -> None:
        first = _delivery(
            "delivery_1",
            secondary=(_secondary("secondary_1", "delivery_1", 1, 10),),
        )
        second = _delivery(
            "delivery_2",
            secondary=(_secondary("secondary_2", "delivery_2", 1, 5),),
        )

        result = calculate_metrics(
            _request(limit=Decimal("12")),
            _evidence((first, second)),
        )
        metric = result.placements[0].secondary

        self.assertEqual(metric.value, Decimal("13.33"))
        self.assertEqual(metric.status, "confirmed")
        self.assertFalse(metric.meets_limit)
        self.assertEqual(metric.source_ids, ("secondary_1", "secondary_2"))

    def test_greater_than_or_equal_secondary_limit(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(_secondary("secondary_1", "delivery_1", 15, 16),),
        )

        result = calculate_metrics(
            _request(operator=">=", limit=Decimal("92")),
            _evidence((delivery,)),
        )

        self.assertEqual(result.placements[0].secondary.value, Decimal("93.75"))
        self.assertTrue(result.placements[0].secondary.meets_limit)

    def test_published_rate_without_outstanding_settlement_is_confirmed(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(
                _secondary(
                    "secondary_1",
                    "delivery_1",
                    1,
                    10,
                    settles_on=None,
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].secondary

        self.assertEqual(metric.value, Decimal("10.00"))
        self.assertTrue(metric.meets_limit)
        self.assertEqual(metric.status, "confirmed")

    def test_missing_numerator_is_pending_not_zero(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(
                _secondary("secondary_1", "delivery_1", None, 10, settles_on=None),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].secondary

        self.assertIsNone(metric.value)
        self.assertIsNone(metric.meets_limit)
        self.assertEqual(metric.status, "pending")

    def test_unsettled_secondary_report_is_pending_not_confirmed(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(
                _secondary(
                    "secondary_1",
                    "delivery_1",
                    1,
                    10,
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].secondary

        self.assertIsNone(metric.value)
        self.assertIsNone(metric.meets_limit)
        self.assertEqual(metric.status, "pending")

    def test_zero_secondary_denominator_is_unavailable(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(_secondary("secondary_1", "delivery_1", 0, 0),),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))
        metric = result.placements[0].secondary

        self.assertIsNone(metric.value)
        self.assertIsNone(metric.meets_limit)
        self.assertEqual(metric.status, "unavailable")

    def test_latest_as_of_snapshot_prevents_fallback_to_older_settled_rate(self) -> None:
        delivery = _delivery(
            "delivery_1",
            secondary=(
                _secondary(
                    "secondary_old",
                    "delivery_1",
                    1,
                    10,
                    reported_on="2026-06-04",
                    settles_on="2026-06-04",
                ),
                _secondary(
                    "secondary_latest",
                    "delivery_1",
                    None,
                    10,
                    reported_on="2026-06-05",
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        self.assertEqual(result.placements[0].secondary.status, "pending")
        self.assertIsNone(result.placements[0].secondary.value)
        self.assertEqual(
            result.placements[0].secondary.source_ids,
            ("secondary_latest",),
        )

    def test_incompatible_review_windows_are_not_aggregated(self) -> None:
        first = _delivery(
            "delivery_1",
            secondary=(
                _secondary("secondary_1", "delivery_1", 1, 10, window_days=7),
            ),
        )
        second = _delivery(
            "delivery_2",
            secondary=(
                _secondary("secondary_2", "delivery_2", 1, 10, window_days=30),
            ),
        )

        result = calculate_metrics(_request(), _evidence((first, second)))

        self.assertIsNone(result.placements[0].secondary.value)
        self.assertEqual(result.placements[0].secondary.status, "unavailable")

    def test_as_of_boundary_includes_same_day_reports_and_excludes_future_delivery(self) -> None:
        on_cutoff = _delivery(
            "delivery_on_cutoff",
            delivery_date="2026-06-05",
            outcomes=(
                _outcome(
                    "outcome_on_cutoff",
                    "delivery_on_cutoff",
                    2,
                    reported_on="2026-06-05",
                    settles_on="2026-06-05",
                ),
            ),
        )
        future_delivery = _delivery(
            "delivery_future",
            delivery_date="2026-06-06",
            outcomes=(_outcome("outcome_future", "delivery_future", 100),),
        )

        result = calculate_metrics(
            _request(),
            _evidence((on_cutoff, future_delivery)),
        )

        self.assertEqual(
            result.placements[0].delivery_ids,
            ("delivery_on_cutoff",),
        )
        self.assertEqual(result.placements[0].primary.value, Decimal("5.00"))
        self.assertEqual(
            result.placements[0].primary.source_ids,
            ("outcome_on_cutoff",),
        )

    def test_report_published_after_cutoff_is_not_used(self) -> None:
        delivery = _delivery(
            "delivery_1",
            outcomes=(
                _outcome(
                    "outcome_future_report",
                    "delivery_1",
                    9,
                    reported_on="2026-06-06",
                    settles_on="2026-06-06",
                ),
            ),
        )

        result = calculate_metrics(_request(), _evidence((delivery,)))

        self.assertEqual(result.placements[0].primary.status, "unavailable")
        self.assertIsNone(result.placements[0].primary.value)
        self.assertEqual(result.placements[0].primary.source_ids, ())


class ABComparisonMetricTests(unittest.TestCase):

    @staticmethod
    def _comparison(
        first: DeliveryEvidence,
        second: DeliveryEvidence,
        *,
        first_reported_on: str = "2026-06-05",
    ) -> ComparisonEvidence:
        assignments = (
            {
                "comparison_id": "comparison_1",
                "arm_id": "control",
                "delivery_id": str(first.delivery["delivery_id"]),
                "reported_on": first_reported_on,
                "assignment_method": "randomized",
                "changed_element": "headline",
                "held_fixed": "audience and placement",
            },
            {
                "comparison_id": "comparison_1",
                "arm_id": "treatment",
                "delivery_id": str(second.delivery["delivery_id"]),
                "reported_on": "2026-06-05",
                "assignment_method": "randomized",
                "changed_element": "headline",
                "held_fixed": "audience and placement",
            },
        )
        return ComparisonEvidence(
            comparison_id="comparison_1",
            assignments=assignments,
            deliveries=(first, second),
        )

    def test_future_assignment_is_not_reported_as_a_comparison(self) -> None:
        first = _delivery(
            "delivery_control",
            outcomes=(_outcome("outcome_control", "delivery_control", 2),),
            secondary=(_secondary("secondary_control", "delivery_control", 1, 10),),
        )
        second = _delivery(
            "delivery_treatment",
            outcomes=(_outcome("outcome_treatment", "delivery_treatment", 4),),
            secondary=(_secondary("secondary_treatment", "delivery_treatment", 1, 10),),
        )
        comparison = self._comparison(
            first,
            second,
            first_reported_on="2026-06-06",
        )

        result = calculate_metrics(
            _request(),
            _evidence((first, second), comparisons=(comparison,)),
        )

        self.assertEqual(result.comparisons, ())

    def test_future_linked_delivery_keeps_its_arm_incomplete(self) -> None:
        control = _delivery(
            "delivery_control",
            outcomes=(_outcome("outcome_control", "delivery_control", 2),),
            secondary=(_secondary("secondary_control", "delivery_control", 1, 10),),
        )
        treatment = _delivery(
            "delivery_treatment",
            outcomes=(_outcome("outcome_treatment", "delivery_treatment", 4),),
            secondary=(_secondary("secondary_treatment", "delivery_treatment", 1, 10),),
        )
        future = _delivery(
            "delivery_future",
            delivery_date="2026-06-06",
            outcomes=(_outcome("outcome_future", "delivery_future", 10),),
            secondary=(_secondary("secondary_future", "delivery_future", 1, 10),),
        )
        comparison = ComparisonEvidence(
            comparison_id="comparison_1",
            assignments=(
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "control",
                    "delivery_id": "delivery_control",
                    "reported_on": "2026-06-05",
                },
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "treatment",
                    "delivery_id": "delivery_treatment",
                    "reported_on": "2026-06-05",
                },
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "treatment",
                    "delivery_id": "delivery_future",
                    "reported_on": "2026-06-05",
                },
            ),
            deliveries=(control, treatment, future),
        )

        result = calculate_metrics(
            _request(),
            _evidence(
                (control, treatment, future),
                comparisons=(comparison,),
            ),
        )

        self.assertFalse(result.comparisons[0].completed)
        treatment_result = result.comparisons[0].arms[1]
        self.assertFalse(treatment_result.completed)
        self.assertEqual(treatment_result.delivery_ids, ("delivery_treatment",))

    def test_completed_comparison_preserves_comparison_arm_and_delivery_ids(self) -> None:
        first = _delivery(
            "delivery_control",
            outcomes=(_outcome("outcome_control", "delivery_control", 2),),
            secondary=(_secondary("secondary_control", "delivery_control", 1, 10),),
        )
        second = _delivery(
            "delivery_treatment",
            outcomes=(_outcome("outcome_treatment", "delivery_treatment", 4),),
            secondary=(_secondary("secondary_treatment", "delivery_treatment", 1, 20),),
        )
        comparison = self._comparison(first, second)

        result = calculate_metrics(
            _request(),
            _evidence((first, second), comparisons=(comparison,)),
        )

        calculated = result.comparisons[0]
        self.assertTrue(calculated.completed)
        self.assertEqual(calculated.comparison_id, "comparison_1")
        self.assertEqual(
            [(arm.arm_id, arm.delivery_ids) for arm in calculated.arms],
            [
                ("control", ("delivery_control",)),
                ("treatment", ("delivery_treatment",)),
            ],
        )
        self.assertEqual(
            calculated.arms[0].primary.source_ids,
            ("outcome_control",),
        )
        self.assertEqual(
            calculated.arms[0].assignments[0]["comparison_id"],
            "comparison_1",
        )

    def test_unsettled_arm_does_not_make_comparison_completed(self) -> None:
        first = _delivery(
            "delivery_control",
            outcomes=(_outcome("outcome_control", "delivery_control", 2),),
            secondary=(_secondary("secondary_control", "delivery_control", 1, 10),),
        )
        second = _delivery(
            "delivery_treatment",
            outcomes=(
                _outcome(
                    "outcome_treatment",
                    "delivery_treatment",
                    4,
                    settles_on="2026-06-06",
                ),
            ),
            secondary=(_secondary("secondary_treatment", "delivery_treatment", 1, 20),),
        )
        comparison = self._comparison(first, second)

        result = calculate_metrics(
            _request(),
            _evidence((first, second), comparisons=(comparison,)),
        )

        self.assertFalse(result.comparisons[0].completed)
        self.assertEqual(result.comparisons[0].arms[1].primary.status, "pending")

    def test_arm_does_not_pool_different_scope_dimensions(self) -> None:
        first = _delivery(
            "delivery_control_boston",
            outcomes=(
                _outcome("outcome_control_boston", "delivery_control_boston", 2),
            ),
            secondary=(
                _secondary("secondary_control_boston", "delivery_control_boston", 1, 10),
            ),
        )
        second = _delivery(
            "delivery_control_seattle",
            scope_id="scope_other",
            region="Seattle",
            outcomes=(
                _outcome("outcome_control_seattle", "delivery_control_seattle", 3),
            ),
            secondary=(
                _secondary("secondary_control_seattle", "delivery_control_seattle", 1, 10),
            ),
        )
        third = _delivery(
            "delivery_treatment",
            outcomes=(_outcome("outcome_treatment", "delivery_treatment", 4),),
            secondary=(_secondary("secondary_treatment", "delivery_treatment", 1, 20),),
        )
        comparison = ComparisonEvidence(
            comparison_id="comparison_1",
            assignments=(
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "control",
                    "delivery_id": "delivery_control_boston",
                    "reported_on": "2026-06-05",
                },
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "control",
                    "delivery_id": "delivery_control_seattle",
                    "reported_on": "2026-06-05",
                },
                {
                    "comparison_id": "comparison_1",
                    "arm_id": "treatment",
                    "delivery_id": "delivery_treatment",
                    "reported_on": "2026-06-05",
                },
            ),
            deliveries=(first, second, third),
        )

        result = calculate_metrics(
            _request(),
            _evidence((first,), comparisons=(comparison,)),
        )

        self.assertFalse(result.comparisons[0].completed)
        self.assertEqual(
            result.comparisons[0].arms[0].primary.status,
            "unavailable",
        )


if __name__ == "__main__":
    unittest.main()
