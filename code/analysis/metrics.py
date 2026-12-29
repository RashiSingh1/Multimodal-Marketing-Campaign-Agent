
"""Deterministic, source-preserving campaign metric calculations."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_EVEN
from typing import Mapping, Sequence

from data.evidence_retriever import (
    CaseEvidence,
    ComparisonEvidence,
    DeliveryEvidence,
    ReportEvidence,
)
from data.request_loader import MarketingRequest
from data.request_terms import audit_bounds
from data.settlement import is_operational_export, is_settled


CENT = Decimal("0.01")
ZERO = Decimal(0)
_MONEY_PATTERN = r"\$([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
_SIGNED_CONTRIBUTION = re.compile(
    rf"\bcontribution is\s+{_MONEY_PATTERN}\s+per qualifying "
    r"(?:order|unit)\b",
    re.IGNORECASE,
)
_SIGNED_BLOCK = re.compile(r"\bsigned indivisible booking\b", re.IGNORECASE)
STATUS_CONFIRMED = "confirmed"
STATUS_PENDING = "pending"
STATUS_UNAVAILABLE = "unavailable"
STATUS_PARTIAL_WINDOW = "partial_window"
STATUS_PROJECTED = "projected"


class MetricCalculationError(ValueError):
    """Raised when request and evidence cannot be combined safely."""


@dataclass(frozen=True)
class MetricValue:
    """One calculated metric and the report IDs that support its status/value."""

    name: str
    value: Decimal | int | None
    unit: str
    status: str
    source_ids: tuple[str, ...] = ()
    operator: str | None = None
    limit: Decimal | None = None
    meets_limit: bool | None = None
    numerator: int | None = None
    denominator: int | None = None
    best_case_pct: Decimal | None = None
    worst_case_pct: Decimal | None = None

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "name": self.name,
            "value": _json_number(self.value),
            "unit": self.unit,
            "status": self.status,
        }
        if self.operator is not None:
            result.update(
                {
                    "operator": self.operator,
                    "limit": _json_number(self.limit),
                    "meets_limit": self.meets_limit,
                }
            )
        if (
            self.name == "workflow_verification_failure_rate"
            and self.numerator is not None
            and self.denominator is not None
        ):
            result["numerator"] = self.numerator
            result["denominator"] = self.denominator
        if self.worst_case_pct is not None:
            result["best_case_pct"] = _json_number(self.best_case_pct)
            result["worst_case_pct"] = _json_number(self.worst_case_pct)
        return result


@dataclass(frozen=True)
class PlacementMetrics:
    """Metrics for one ad in one request scope; scopes are never pooled."""

    ad_variant_id: str
    scope_id: str
    scope: Mapping[str, object]
    delivery_ids: tuple[str, ...]
    spend_usd: Decimal
    measured_spend_usd: Decimal
    outcome_count: int | None
    primary: MetricValue
    secondary: MetricValue
    reservation_price_usd: Decimal | None = None
    projected_outcome_count: int | None = None
    contribution_per_outcome_usd: Decimal | None = None
    reservation_source_id: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ad_variant_id": self.ad_variant_id,
            "scope": {"scope_id": self.scope_id},
            "spend_usd": _json_number(self.spend_usd),
            "qualifying_outcomes": self.outcome_count,
            "primary": self.primary.to_dict(),
            "secondary": self.secondary.to_dict(),
            "reservation_price_usd": _json_number(self.reservation_price_usd),
            "projected_outcome_count": self.projected_outcome_count,
            "contribution_per_outcome_usd": _json_number(
                self.contribution_per_outcome_usd
            ),
            "reservation_source_id": self.reservation_source_id,
        }


@dataclass(frozen=True)
class ComparisonArmMetrics:
    """Settled metric evidence for one assigned arm, with original IDs intact."""

    comparison_id: str
    arm_id: str
    delivery_ids: tuple[str, ...]
    scope_ids: tuple[str, ...]
    scope_dimensions: tuple[Mapping[str, object], ...]
    assignments: tuple[Mapping[str, object], ...]
    primary: MetricValue
    secondary: MetricValue
    completed: bool


@dataclass(frozen=True)
class ComparisonMetrics:
    """A comparison's eligible arms; this does not declare a statistical winner."""

    comparison_id: str
    arms: tuple[ComparisonArmMetrics, ...]
    completed: bool


@dataclass(frozen=True)
class MetricAnalysis:
    """Primary/secondary placement metrics plus any eligible completed tests."""

    placements: tuple[PlacementMetrics, ...]
    comparisons: tuple[ComparisonMetrics, ...]

    def decision_metrics(self) -> list[dict[str, object]]:
        """Return only the documented output-contract fields."""
        return [
            {
                "ad_variant_id": placement.ad_variant_id,
                "scope": {"scope_id": placement.scope_id},
                "primary": placement.primary.to_dict(),
                "secondary": placement.secondary.to_dict(),
            }
            for placement in self.placements
        ]


@dataclass(frozen=True)
class _GroupCalculation:
    primary: MetricValue
    secondary: MetricValue
    delivery_ids: tuple[str, ...]
    spend_usd: Decimal
    measured_spend_usd: Decimal
    outcome_count: int | None
    compatible: bool
    reservation_price_usd: Decimal | None = None
    projected_outcome_count: int | None = None
    contribution_per_outcome_usd: Decimal | None = None
    reservation_source_id: str | None = None


def calculate_metrics(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> MetricAnalysis:
    """Calculate request metrics without crossing case, campaign, or scope bounds.

    Only the latest report available by ``as_of`` is used for each delivery and
    metric. A report is confirmed when its value is published and no settlement
    is outstanding at ``as_of``; see ``data.settlement`` for the rule. Reports
    without a value, or with a future settlement date, remain pending.
    """
    _validate_case_evidence(request, evidence)

    if request.objective not in {
        "cost_per_outcome",
        "max_confirmed_outcomes",
        "net_value",
    }:
        raise MetricCalculationError(
            f"Unsupported primary objective: {request.objective!r}"
        )

    if request.secondary_operator not in {"<=", ">=", "<", ">", "=", "=="}:
        raise MetricCalculationError(
            f"Unsupported secondary operator: {request.secondary_operator!r}"
        )

    placements: list[PlacementMetrics] = []
    for scope_evidence in evidence.scopes:
        scope_id = _required_text(scope_evidence.scope, "scope_id", "scope")

        if not _scope_is_eligible(scope_evidence.scope):
            continue

        for ad_id, deliveries in _group_placements(
            scope_evidence.deliveries
        ).items():
            target_deliveries = [
                delivery
                for delivery in deliveries
                if _eligible_delivery(
                    request,
                    scope_evidence.scope,
                    delivery,
                )
            ]

            if not target_deliveries:
                continue

            group = _calculate_group(request, target_deliveries)
            if request.uses_single_booking:
                group = _apply_reservation_projection(
                    request,
                    target_deliveries,
                    scope_evidence.ad_limits,
                    group,
                )

            if any(
                str(item.ad.get("ad_id", "")) != ad_id
                for item in target_deliveries
            ):
                raise MetricCalculationError(
                    f"Placement ad ID mismatch for scope {scope_id!r}"
                )

            total_spend = sum(
                (
                    _decimal(item.delivery.get("spend_usd"), "spend_usd")
                    for item in target_deliveries
                ),
                ZERO,
            )

            placements.append(
                PlacementMetrics(
                    ad_variant_id=ad_id,
                    scope_id=scope_id,
                    scope=dict(scope_evidence.scope),
                    delivery_ids=group.delivery_ids,
                    spend_usd=total_spend,
                    measured_spend_usd=group.measured_spend_usd,
                    outcome_count=group.outcome_count,
                    primary=group.primary,
                    secondary=group.secondary,
                    reservation_price_usd=group.reservation_price_usd,
                    projected_outcome_count=group.projected_outcome_count,
                    contribution_per_outcome_usd=(
                        group.contribution_per_outcome_usd
                    ),
                    reservation_source_id=group.reservation_source_id,
                )
            )
            
    comparisons = tuple(
        result
        for comparison in evidence.comparisons
        if (
            result := _calculate_comparison(request, comparison)
        ) is not None
    )

    return MetricAnalysis(tuple(placements), comparisons)


def _validate_case_evidence(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> None:
    if evidence.case_id != request.case_id:
        raise MetricCalculationError(
            f"Evidence case_id {evidence.case_id!r} does not match request "
            f"{request.case_id!r}"
        )

    if evidence.as_of != request.as_of:
        raise MetricCalculationError(
            f"Evidence cutoff {evidence.as_of!s} does not match request "
            f"cutoff {request.as_of!s}"
        )

    if evidence.brief.campaign_id != request.campaign_id:
        raise MetricCalculationError(
            f"Brief campaign_id {evidence.brief.campaign_id!r} does not match "
            f"request {request.campaign_id!r}"
        )

    for scope_evidence in evidence.scopes:
        scope_id = _required_text(
            scope_evidence.scope,
            "scope_id",
            "scope",
        )

        if str(scope_evidence.scope.get("case_id", "")) != request.case_id:
            raise MetricCalculationError(
                f"Scope {scope_id!r} belongs to another case"
            )

        for delivery in scope_evidence.deliveries:
            if str(delivery.scope.get("scope_id", "")) != scope_id:
                raise MetricCalculationError(
                    f"Delivery {delivery.delivery.get('delivery_id')!r} has a "
                    "mismatched scope record"
                )

            if str(delivery.delivery.get("scope_id", "")) != scope_id:
                raise MetricCalculationError(
                    f"Delivery {delivery.delivery.get('delivery_id')!r} is "
                    "attached to the wrong scope"
                )

            if str(delivery.scope.get("case_id", "")) != request.case_id:
                raise MetricCalculationError(
                    f"Delivery {delivery.delivery.get('delivery_id')!r} belongs "
                    "to another case"
                )

            if dict(delivery.scope) != dict(scope_evidence.scope):
                raise MetricCalculationError(
                    f"Delivery {delivery.delivery.get('delivery_id')!r} has "
                    "scope dimensions inconsistent with its case scope"
                )


def _group_placements(
    deliveries: Sequence[DeliveryEvidence],
) -> dict[str, list[DeliveryEvidence]]:
    grouped: dict[str, list[DeliveryEvidence]] = {}

    for delivery in deliveries:
        ad_id = _required_text(delivery.ad, "ad_id", "ad")
        grouped.setdefault(ad_id, []).append(delivery)

    return grouped


def _eligible_delivery(
    request: MarketingRequest,
    scope: Mapping[str, object],
    delivery: DeliveryEvidence,
) -> bool:
    delivery_date = _record_date(
        delivery.delivery.get("delivery_date"),
        "delivery_date",
        _source_id(delivery.delivery),
    )

    if delivery_date > request.as_of:
        return False

    if str(delivery.scope.get("scope_id", "")) != str(
        scope.get("scope_id", "")
    ):
        raise MetricCalculationError(
            "Delivery and placement scope IDs do not match"
        )

    if not _is_campaign_ad(delivery.ad):
        return False

    if str(delivery.ad.get("campaign_id", "")) != request.campaign_id:
        return False

    if not str(delivery.ad.get("ad_id", "")):
        raise MetricCalculationError("Delivery evidence has no ad_id")

    return True


def _calculate_group(
    request: MarketingRequest,
    deliveries: Sequence[DeliveryEvidence],
) -> _GroupCalculation:
    reports_by_delivery: dict[str, ReportEvidence | None] = {}
    secondary_by_delivery: dict[str, ReportEvidence | None] = {}
    all_delivery_ids: list[str] = []

    for delivery in deliveries:
        delivery_id = _required_text(
            delivery.delivery,
            "delivery_id",
            "delivery",
        )

        all_delivery_ids.append(delivery_id)

        reports_by_delivery[delivery_id] = _latest_outcome(
            delivery,
            request.success_event,
            request.as_of,
        )

        secondary_by_delivery[delivery_id] = _latest_secondary(
            delivery,
            request.secondary_metric,
            request.as_of,
        )

    primary, measured_spend, outcome_count, primary_compatible = (
        _primary_metric(
            request,
            deliveries,
            reports_by_delivery,
        )
    )

    secondary, secondary_compatible = _secondary_metric(
        request,
        secondary_by_delivery,
        all_delivery_ids,
    )

    total_spend = sum(
        (
            _decimal(item.delivery.get("spend_usd"), "spend_usd")
            for item in deliveries
        ),
        ZERO,
    )

    return _GroupCalculation(
        primary=primary,
        secondary=secondary,
        delivery_ids=tuple(sorted(set(all_delivery_ids))),
        spend_usd=total_spend,
        measured_spend_usd=measured_spend,
        outcome_count=outcome_count,
        compatible=primary_compatible and secondary_compatible,
    )


def _apply_reservation_projection(
    request: MarketingRequest,
    deliveries: Sequence[DeliveryEvidence],
    ad_limits: Sequence[Mapping[str, object]],
    group: _GroupCalculation,
) -> _GroupCalculation:
    if (
        not group.compatible
        or group.outcome_count is None
        or group.outcome_count <= 0
        or group.measured_spend_usd <= ZERO
    ):
        return group

    latest_reports = [
        _latest_outcome(delivery, request.success_event, request.as_of)
        for delivery in deliveries
    ]
    if any(
        report is None
        or not _is_settled(report, request.as_of)
        or report.record.get("count") is None
        for report in latest_reports
    ):
        return group

    ad_id = str(deliveries[0].delivery.get("ad_id", "")).strip()
    if request.uses_block_bookings:
        return _project_block(request, group, _block_quote(request, ad_id, ad_limits))

    terms = _reservation_economics(request, ad_id, ad_limits)
    if terms is None:
        return group

    reservation_price, contribution, source_id = terms
    projected_outcomes = int(
        (reservation_price * Decimal(group.outcome_count)
         / group.measured_spend_usd).to_integral_value(rounding=ROUND_FLOOR)
    )
    incentive = request.incentive_cost_usd or ZERO
    net_value = _rounded(
        Decimal(projected_outcomes) * (contribution - incentive)
        - reservation_price
    )
    source_ids = tuple(
        sorted({*group.primary.source_ids, source_id})
    )

    return _GroupCalculation(
        primary=MetricValue(
            name="net_value",
            value=net_value,
            unit="USD",
            status=STATUS_PROJECTED,
            source_ids=source_ids,
        ),
        secondary=group.secondary,
        delivery_ids=group.delivery_ids,
        spend_usd=group.spend_usd,
        measured_spend_usd=group.measured_spend_usd,
        outcome_count=group.outcome_count,
        compatible=group.compatible,
        reservation_price_usd=reservation_price,
        projected_outcome_count=projected_outcomes,
        contribution_per_outcome_usd=contribution,
        reservation_source_id=source_id,
    )


def _project_block(
    request: MarketingRequest,
    group: _GroupCalculation,
    quote: tuple[Decimal, str] | None,
) -> _GroupCalculation:
    """Project whole outcomes for one indivisible block at its signed price."""
    if quote is None or request.objective != "max_confirmed_outcomes":
        return group
    assert group.outcome_count is not None
    price, source_id = quote
    projected = int(
        (price * Decimal(group.outcome_count) / group.measured_spend_usd)
        .to_integral_value(rounding=ROUND_FLOOR)
    )
    return replace(
        group,
        primary=MetricValue(
            name=request.objective,
            value=projected,
            unit=_primary_unit(request.objective),
            status=STATUS_PROJECTED,
            source_ids=tuple(sorted({*group.primary.source_ids, source_id})),
        ),
        reservation_price_usd=price,
        projected_outcome_count=projected,
        reservation_source_id=source_id,
    )


def _block_quote(
    request: MarketingRequest,
    ad_id: str,
    ad_limits: Sequence[Mapping[str, object]],
) -> tuple[Decimal, str] | None:
    """Return the latest signed block price in force for one ad."""
    quotes = []
    for record in ad_limits:
        reason = record.get("reason")
        if (
            str(record.get("ad_id", "")).strip() != ad_id
            or not isinstance(reason, str)
            or not _SIGNED_BLOCK.search(reason)
        ):
            continue
        source_id = _source_id(record)
        effective_on = _record_date(
            record.get("effective_on"), "effective_on", source_id
        )
        reported_on = _record_date(
            record.get("reported_on"), "reported_on", source_id
        )
        if max(effective_on, reported_on) > request.as_of:
            continue
        price = _decimal(record.get("max_spend_usd"), "block price")
        if price <= ZERO:
            raise MetricCalculationError(f"Invalid block price in {source_id!r}")
        quotes.append((effective_on, reported_on, price, source_id))
    if not quotes:
        return None
    latest = max(item[:2] for item in quotes)
    current = [item for item in quotes if item[:2] == latest]
    if len({item[2] for item in current}) != 1:
        raise MetricCalculationError(f"Conflicting signed block prices for {ad_id!r}")
    _, _, price, source_id = min(current, key=lambda item: item[3])
    return price, source_id


def _reservation_economics(
    request: MarketingRequest,
    ad_id: str,
    ad_limits: Sequence[Mapping[str, object]],
) -> tuple[Decimal, Decimal, str] | None:
    eligible: list[
        tuple[date, date, Decimal, Decimal, str]
    ] = []
    for record in ad_limits:
        if str(record.get("ad_id", "")).strip() != ad_id:
            continue
        reason = record.get("reason")
        if not isinstance(reason, str) or not re.search(
            r"\bsigned account finance terms\b",
            reason,
            re.IGNORECASE,
        ):
            continue

        if re.search(r"\bnot approved\b", reason, re.IGNORECASE):
            continue

        source_id = _source_id(record)
        reported_on = _record_date(
            record.get("reported_on"),
            "reported_on",
            source_id,
        )
        effective_on = _record_date(
            record.get("effective_on"),
            "effective_on",
            source_id,
        )
        if reported_on > request.as_of or effective_on > request.as_of:
            continue

        match = _SIGNED_CONTRIBUTION.search(reason)
        price_value = record.get("max_spend_usd")
        if match is None or price_value is None:
            raise MetricCalculationError(
                f"Incomplete signed reservation terms in {source_id!r}"
            )
        if not re.search(
            r"\bbefore the per-order incentive\b",
            reason,
            re.IGNORECASE,
        ):
            raise MetricCalculationError(
                f"Signed contribution basis is unclear in {source_id!r}"
            )
        contribution = _decimal(match.group(1).replace(",", ""), "signed contribution")
        reservation_price = _decimal(price_value, "reservation price")
        if contribution < ZERO or reservation_price <= ZERO:
            raise MetricCalculationError(
                f"Invalid signed reservation amounts in {source_id!r}"
            )
        eligible.append(
            (effective_on, reported_on, reservation_price, contribution, source_id)
        )

    if not eligible:
        return None

    latest_dates = max((item[0], item[1]) for item in eligible)
    latest = [
        item for item in eligible
        if (item[0], item[1]) == latest_dates
    ]
    economics = {(item[2], item[3]) for item in latest}
    if len(economics) != 1:
        raise MetricCalculationError(
            f"Conflicting active signed reservation terms for {ad_id!r}"
        )
    _, _, price, contribution, source_id = sorted(
        latest,
        key=lambda item: item[4],
    )[0]
    return price, contribution, source_id


def _latest_outcome(
    delivery: DeliveryEvidence,
    event: str,
    as_of: date,
) -> ReportEvidence | None:
    candidates = [
        report
        for report in delivery.outcomes
        if report.record.get("event") == event
        and report.record.get("stage") == "outcome"
        and not is_operational_export(report.record)
        and _record_date(
            report.record.get("reported_on"),
            "reported_on",
            _source_id(report.record),
        ) <= as_of
    ]

    return _latest_report(candidates, "outcome", delivery)


def _latest_secondary(
    delivery: DeliveryEvidence,
    metric: str,
    as_of: date,
) -> ReportEvidence | None:
    candidates = [
        report
        for report in delivery.secondary_reports
        if report.record.get("metric") == metric
        and _record_date(
            report.record.get("reported_on"),
            "reported_on",
            _source_id(report.record),
        ) <= as_of
    ]

    if not candidates:
        return None

    by_window: dict[object, list[ReportEvidence]] = {}

    for report in candidates:
        by_window.setdefault(
            report.record.get("window_days"),
            [],
        ).append(report)

    if len(by_window) != 1:
        raise MetricCalculationError(
            f"Cannot combine different review windows for {metric!r} on "
            f"delivery {_source_id(delivery.delivery)!r}"
        )

    return _latest_report(candidates, "secondary", delivery)


def _latest_report(
    candidates: Sequence[ReportEvidence],
    report_kind: str,
    delivery: DeliveryEvidence,
) -> ReportEvidence | None:
    if not candidates:
        return None

    dated = [
        (
            _record_date(
                report.record.get("reported_on"),
                "reported_on",
                _source_id(report.record),
            ),
            report,
        )
        for report in candidates
    ]

    latest_date = max(item[0] for item in dated)
    latest = [
        report
        for report_date, report in dated
        if report_date == latest_date
    ]

    if len(latest) != 1:
        raise MetricCalculationError(
            f"Ambiguous {report_kind} snapshots on {latest_date} for delivery "
            f"{_source_id(delivery.delivery)!r}"
        )

    return latest[0]


def _primary_metric(
    request: MarketingRequest,
    deliveries: Sequence[DeliveryEvidence],
    reports_by_delivery: Mapping[str, ReportEvidence | None],
) -> tuple[MetricValue, Decimal, int | None, bool]:
    selected: list[tuple[DeliveryEvidence, ReportEvidence]] = []
    missing_count = 0

    for delivery in deliveries:
        delivery_id = str(delivery.delivery["delivery_id"])
        report = reports_by_delivery[delivery_id]

        if report is None:
            missing_count += 1
        else:
            selected.append((delivery, report))

    if not selected:
        return (
            MetricValue(
                request.objective,
                None,
                _primary_unit(request.objective),
                STATUS_UNAVAILABLE,
            ),
            ZERO,
            None,
            False,
        )

    definitions = {
        report.record.get("measurement_definition")
        for _, report in selected
    }
    definitions.discard(None)

    if len(definitions) > 1 or (
        definitions
        and any(
            report.record.get("measurement_definition") is None
            for _, report in selected
        )
    ):
        return (
            MetricValue(
                request.objective,
                None,
                _primary_unit(request.objective),
                STATUS_UNAVAILABLE,
                tuple(
                    sorted(
                        _source_id(report.record)
                        for _, report in selected
                    )
                ),
            ),
            ZERO,
            None,
            False,
        )

    settled: list[tuple[DeliveryEvidence, ReportEvidence, int]] = []
    unsettled: list[ReportEvidence] = []

    for delivery, report in selected:
        count_value = report.record.get("count")

        if not _is_settled(report, request.as_of) or count_value is None:
            unsettled.append(report)
            continue

        count = _nonnegative_integer(
            count_value,
            "outcome count",
            report,
        )

        settled.append((delivery, report, count))

    incomplete = bool(unsettled) or missing_count > 0

    if settled and incomplete:
        status = STATUS_PARTIAL_WINDOW
    elif settled:
        status = STATUS_CONFIRMED
    elif unsettled:
        status = STATUS_PENDING
    else:
        status = STATUS_UNAVAILABLE

    source_ids = tuple(
        sorted(
            _source_id(report.record)
            for _, report in selected
        )
    )

    if not settled:
        return (
            MetricValue(
                request.objective,
                None,
                _primary_unit(request.objective),
                status,
                source_ids,
            ),
            ZERO,
            None,
            False,
        )

    measured_spend = sum(
        (
            _decimal(delivery.delivery.get("spend_usd"), "spend_usd")
            for delivery, _, _ in settled
        ),
        ZERO,
    )

    outcome_count = sum(
        count for _, _, count in settled
    )

    unit = _primary_unit(request.objective)

    if request.objective == "max_confirmed_outcomes":
        value: Decimal | int | None = outcome_count
        metric_status = status

    elif request.objective == "cost_per_outcome":
        value = (
            _rounded(measured_spend / Decimal(outcome_count))
            if outcome_count > 0
            else None
        )

        metric_status = (
            STATUS_UNAVAILABLE
            if outcome_count == 0 and not incomplete
            else status
        )

    else:
        if request.ad_contribution_terms:
            terms_by_ad = {
                term.ad_id: term.contribution_per_outcome_usd
                for term in request.ad_contribution_terms
            }

            missing_terms = [
                str(delivery.delivery.get("ad_id", "")).strip()
                for delivery, _, _ in settled
                if str(delivery.delivery.get("ad_id", "")).strip()
                not in terms_by_ad
            ]

            if missing_terms:
                return (
                    MetricValue(
                        request.objective,
                        None,
                        unit,
                        STATUS_UNAVAILABLE,
                        source_ids,
                    ),
                    measured_spend,
                    outcome_count,
                    False,
                )

            value = _rounded(
                sum(
                    (
                        (
                            terms_by_ad[
                                str(delivery.delivery["ad_id"]).strip()
                            ]
                            - (request.incentive_cost_usd or ZERO)
                        ) * count
                        - _decimal(
                            delivery.delivery.get("spend_usd"),
                            "spend_usd",
                        )
                        for delivery, _, count in settled
                    ),
                    ZERO,
                )
            )
            metric_status = status

        elif request.outcome_value_usd is None:
            value = None
            metric_status = STATUS_UNAVAILABLE
        else:
            incentive = request.incentive_cost_usd
            per_outcome_value = (
                request.outcome_value_usd - (incentive or ZERO)
            )
            value = _rounded(
                per_outcome_value * outcome_count - measured_spend
            )
            metric_status = status

    return (
        MetricValue(
            request.objective,
            value,
            unit,
            metric_status,
            source_ids,
        ),
        measured_spend,
        outcome_count,
        True,
    )


def _secondary_metric(
    request: MarketingRequest,
    reports_by_delivery: Mapping[str, ReportEvidence | None],
    delivery_ids: Sequence[str],
) -> tuple[MetricValue, bool]:
    selected = [
        reports_by_delivery[delivery_id]
        for delivery_id in delivery_ids
        if reports_by_delivery[delivery_id] is not None
    ]

    selected_reports = [
        report for report in selected if report is not None
    ]

    source_ids = tuple(
        sorted(
            _source_id(report.record)
            for report in selected_reports
        )
    )

    if not selected_reports:
        return (
            MetricValue(
                request.secondary_metric,
                None,
                "percent",
                STATUS_UNAVAILABLE,
                operator=request.secondary_operator,
                limit=request.secondary_limit_pct,
            ),
            False,
        )

    windows = {
        report.record.get("window_days")
        for report in selected_reports
    }

    if len(windows) != 1 or None in windows:
        return (
            MetricValue(
                request.secondary_metric,
                None,
                "percent",
                STATUS_UNAVAILABLE,
                source_ids,
                request.secondary_operator,
                request.secondary_limit_pct,
                None,
            ),
            False,
        )

    settled: list[ReportEvidence] = []
    unsettled: list[ReportEvidence] = []
    invalid_counts: list[ReportEvidence] = []

    for report in selected_reports:
        if not _is_settled(report, request.as_of):
            unsettled.append(report)
            continue

        numerator = report.record.get("numerator")
        denominator = report.record.get("denominator")

        if numerator is None or denominator is None:
            invalid_counts.append(report)
            continue

        numerator_value = _nonnegative_integer(
            numerator,
            "secondary numerator",
            report,
        )

        denominator_value = _nonnegative_integer(
            denominator,
            "secondary denominator",
            report,
        )

        if numerator_value > denominator_value:
            raise MetricCalculationError(
                f"Secondary numerator exceeds denominator in "
                f"{_source_id(report.record)!r}"
            )

        settled.append(report)

    missing_count = len(delivery_ids) - len(selected_reports)

    incomplete = bool(
        unsettled or invalid_counts or missing_count
    )

    if settled and incomplete:
        status = STATUS_PARTIAL_WINDOW
    elif settled:
        status = STATUS_CONFIRMED
    elif unsettled or invalid_counts:
        status = STATUS_PENDING
    else:
        status = STATUS_UNAVAILABLE

    if not settled:
        # A request can authorize a decision on the worst case of a fixed cohort.
        # The result stays pending; only the limit check can already be known.
        bounds = audit_bounds(request.question)
        bounded = (
            bounds is not None
            and len(unsettled) == 1
            and not invalid_counts
            and not missing_count
            and unsettled[0].record.get("numerator") is None
            and unsettled[0].record.get("denominator") == bounds.cohort
        )
        return (
            MetricValue(
                request.secondary_metric,
                None,
                "percent",
                status,
                source_ids,
                request.secondary_operator,
                request.secondary_limit_pct,
                True
                if bounded
                and request.secondary_operator == "<="
                and bounds.worst_pct <= request.secondary_limit_pct
                else None,
                best_case_pct=bounds.best_pct if bounded else None,
                worst_case_pct=bounds.worst_pct if bounded else None,
            ),
            False,
        )

    numerator_total = sum(
        _nonnegative_integer(
            item.record.get("numerator"),
            "secondary numerator",
            item,
        )
        for item in settled
    )

    denominator_total = sum(
        _nonnegative_integer(
            item.record.get("denominator"),
            "secondary denominator",
            item,
        )
        for item in settled
    )

    if denominator_total == 0:
        return (
            MetricValue(
                request.secondary_metric,
                None,
                "percent",
                (
                    STATUS_UNAVAILABLE
                    if not incomplete
                    else STATUS_PARTIAL_WINDOW
                ),
                source_ids,
                request.secondary_operator,
                request.secondary_limit_pct,
                None,
            ),
            False,
        )

    exact_rate = (
        Decimal(numerator_total)
        * Decimal(100)
        / Decimal(denominator_total)
    )

    rate = _rounded(exact_rate)

    meets_limit = (
        _compare(
            exact_rate,
            request.secondary_limit_pct,
            request.secondary_operator,
        )
        if status == STATUS_CONFIRMED
        else None
    )

    return (
        MetricValue(
            request.secondary_metric,
            rate,
            "percent",
            status,
            source_ids,
            request.secondary_operator,
            request.secondary_limit_pct,
            meets_limit,
            numerator=numerator_total,
            denominator=denominator_total,
        ),
        True,
    )


def _calculate_comparison(
    request: MarketingRequest,
    comparison: ComparisonEvidence,
) -> ComparisonMetrics | None:
    comparison_id = comparison.comparison_id
    deliveries_by_id: dict[str, DeliveryEvidence] = {}

    for delivery in comparison.deliveries:
        delivery_id = _required_text(
            delivery.delivery,
            "delivery_id",
            "comparison delivery",
        )
        deliveries_by_id[delivery_id] = delivery

    assignments_by_arm: dict[
        str,
        list[Mapping[str, object]],
    ] = {}

    incomplete_arms: set[str] = set()

    for assignment in comparison.assignments:
        reported_on = _record_date(
            assignment.get("reported_on"),
            "reported_on",
            _source_id(assignment),
        )

        if reported_on > request.as_of:
            continue

        if str(assignment.get("comparison_id", "")) != comparison_id:
            raise MetricCalculationError(
                "A/B assignment comparison_id mismatch"
            )

        arm_id = _required_text(
            assignment,
            "arm_id",
            "A/B assignment",
        )

        delivery_id = _required_text(
            assignment,
            "delivery_id",
            "A/B assignment",
        )

        if delivery_id not in deliveries_by_id:
            raise MetricCalculationError(
                f"A/B assignment references missing delivery {delivery_id!r}"
            )

        delivery = deliveries_by_id[delivery_id]

        if _record_date(
            delivery.delivery.get("delivery_date"),
            "delivery_date",
            delivery_id,
        ) > request.as_of:
            incomplete_arms.add(arm_id)
            continue

        if str(delivery.scope.get("case_id", "")) != request.case_id:
            continue

        if not _scope_is_eligible(delivery.scope):
            continue

        if not _is_campaign_ad(delivery.ad):
            continue

        if str(delivery.ad.get("campaign_id", "")) != request.campaign_id:
            continue

        assignments_by_arm.setdefault(
            arm_id,
            [],
        ).append(assignment)

    if len(assignments_by_arm) < 2:
        return None

    arms: list[ComparisonArmMetrics] = []

    for arm_id, assignments in sorted(assignments_by_arm.items()):
        delivery_ids = tuple(
            sorted(
                {
                    str(item["delivery_id"])
                    for item in assignments
                }
            )
        )

        deliveries = [
            deliveries_by_id[delivery_id]
            for delivery_id in delivery_ids
        ]

        group = _calculate_group(request, deliveries)

        scope_ids = tuple(
            sorted(
                {
                    str(delivery.scope["scope_id"])
                    for delivery in deliveries
                }
            )
        )

        scope_signatures = {
            _scope_signature(delivery.scope)
            for delivery in deliveries
        }

        if len(scope_signatures) > 1:
            group = _incompatible_scope_group(request, group)

        complete = (
            group.compatible
            and group.primary.status == STATUS_CONFIRMED
            and group.secondary.status == STATUS_CONFIRMED
            and arm_id not in incomplete_arms
        )

        arms.append(
            ComparisonArmMetrics(
                comparison_id=comparison_id,
                arm_id=arm_id,
                delivery_ids=delivery_ids,
                scope_ids=scope_ids,
                scope_dimensions=tuple(
                    dict(scope)
                    for _, scope in sorted(
                        {
                            str(delivery.scope["scope_id"]): delivery.scope
                            for delivery in deliveries
                        }.items()
                    )
                ),
                assignments=tuple(assignments),
                primary=group.primary,
                secondary=group.secondary,
                completed=complete,
            )
        )

    if len(arms) < 2:
        return None

    return ComparisonMetrics(
        comparison_id=comparison_id,
        arms=tuple(arms),
        completed=all(arm.completed for arm in arms),
    )


def _is_settled(
    report: ReportEvidence,
    as_of: date,
) -> bool:
    if report.settled_as_of is False:
        return False

    settles_on = report.record.get("settles_on")

    if settles_on is None or (
        isinstance(settles_on, str) and not settles_on.strip()
    ):
        settlement_date = None
    else:
        settlement_date = _record_date(
            settles_on,
            "settles_on",
            _source_id(report.record),
        )

    return is_settled(report.record, settlement_date, as_of)


def _primary_unit(objective: str) -> str:
    return (
        "count"
        if objective == "max_confirmed_outcomes"
        else "USD"
    )


def _scope_signature(
    scope: Mapping[str, object],
) -> tuple[object, ...]:
    return tuple(
        scope.get(field)
        for field in (
            "country",
            "region",
            "audience",
            "platform",
            "channel",
            "device",
            "os",
            "language",
            "age_band",
        )
    )


def _scope_is_eligible(
    scope: Mapping[str, object],
) -> bool:
    value = scope.get("eligible")

    if not isinstance(value, int) or value not in (0, 1):
        raise MetricCalculationError(
            f"Invalid scope eligibility value for "
            f"{scope.get('scope_id')!r}: {value!r}"
        )

    return value == 1


def _is_campaign_ad(
    ad: Mapping[str, object],
) -> bool:
    source = ad.get("ad_source")

    if source == "campaign":
        return True

    if source == "peer":
        return False

    raise MetricCalculationError(
        f"Unknown ad_source for {ad.get('ad_id')!r}: {source!r}"
    )


def _incompatible_scope_group(
    request: MarketingRequest,
    group: _GroupCalculation,
) -> _GroupCalculation:
    primary = MetricValue(
        request.objective,
        None,
        _primary_unit(request.objective),
        STATUS_UNAVAILABLE,
        group.primary.source_ids,
    )

    secondary = MetricValue(
        request.secondary_metric,
        None,
        "percent",
        STATUS_UNAVAILABLE,
        group.secondary.source_ids,
        request.secondary_operator,
        request.secondary_limit_pct,
        None,
    )

    return _GroupCalculation(
        primary=primary,
        secondary=secondary,
        delivery_ids=group.delivery_ids,
        spend_usd=group.spend_usd,
        measured_spend_usd=ZERO,
        outcome_count=None,
        compatible=False,
    )


def _record_date(
    value: object,
    field: str,
    source_id: str,
) -> date:
    if isinstance(value, date):
        return value

    if not isinstance(value, str) or not value.strip():
        raise MetricCalculationError(
            f"Missing {field} for source {source_id}"
        )

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise MetricCalculationError(
            f"Invalid ISO date in {field} for source {source_id}: {value!r}"
        ) from exc


def _required_text(
    record: Mapping[str, object],
    field: str,
    context: str,
) -> str:
    value = record.get(field)

    if not isinstance(value, str) or not value.strip():
        raise MetricCalculationError(
            f"Missing {field} in {context}"
        )

    return value.strip()


def _decimal(
    value: object,
    field: str,
) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise MetricCalculationError(
            f"Missing or invalid {field}"
        )

    try:
        decimal_value = (
            value
            if isinstance(value, Decimal)
            else Decimal(str(value))
        )
    except (InvalidOperation, ValueError) as exc:
        raise MetricCalculationError(
            f"Invalid numeric {field}: {value!r}"
        ) from exc

    if not decimal_value.is_finite():
        raise MetricCalculationError(
            f"Non-finite numeric {field}: {value!r}"
        )

    return decimal_value


def _nonnegative_integer(
    value: object,
    field: str,
    report: ReportEvidence,
) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
    ):
        raise MetricCalculationError(
            f"Invalid {field} in {_source_id(report.record)!r}: {value!r}"
        )

    return value


def _rounded(value: Decimal) -> Decimal:
    return value.quantize(
        CENT,
        rounding=ROUND_HALF_EVEN,
    )


def _compare(
    value: Decimal,
    limit: Decimal,
    operator: str,
) -> bool:
    if operator == "<=":
        return value <= limit

    if operator == ">=":
        return value >= limit

    if operator == "<":
        return value < limit

    if operator == ">":
        return value > limit

    return value == limit


def _source_id(
    record: Mapping[str, object],
) -> str:
    for key in (
        "report_id",
        "limit_id",
        "delivery_id",
        "comparison_id",
        "arm_id",
    ):
        value = record.get(key)

        if value:
            return str(value)

    return "<unknown source>"


def _json_number(
    value: Decimal | int | None,
) -> int | float | None:
    if value is None or isinstance(value, int):
        return value

    return float(value)
