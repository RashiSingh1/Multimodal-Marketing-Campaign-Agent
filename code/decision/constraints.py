"""Eligibility and evidence checks for proposed campaign placements."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Mapping, Sequence

from analysis.creative_clearance import STATUS_MET, assess_creative_clearance
from analysis.creative_policy import assess_visual_production_rule
from analysis.metrics import (
    MetricAnalysis,
    STATUS_CONFIRMED,
    STATUS_PROJECTED,
)
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from data.request_terms import names_event, zero_event_check


class ConstraintError(ValueError):
    """Raised when a placement constraint is malformed or inconsistent."""


@dataclass(frozen=True)
class PlacementConstraint:
    """Hard limits and metric support applicable to an ad/scope pair."""

    ad_variant_id: str
    scope_id: str
    eligible: bool
    fundable: bool
    max_allocation_usd: Decimal | None
    remaining_capacity: int | None
    reasons: tuple[str, ...]
    source_ids: tuple[str, ...]


def assess_placement_constraints(
    request: MarketingRequest,
    evidence: CaseEvidence,
    metrics: MetricAnalysis,
) -> dict[tuple[str, str], PlacementConstraint]:
    """Evaluate every measured placement using request, scope, limit, and metric evidence.

    Dollar caps from the request scope and matching active ad-limit records are
    independent upper bounds. Positive ``remaining_capacity`` is retained as a
    unit-count constraint, not converted to dollars because the challenge does
    not define a spend-to-capacity conversion.
    """
    if evidence.case_id != request.case_id or evidence.as_of != request.as_of:
        raise ConstraintError("Evidence case and cutoff must match the request")
    if evidence.brief.campaign_id != request.campaign_id:
        raise ConstraintError("Evidence campaign must match the request")

    scopes = {
        _text(scope.scope, "scope_id", "scope"): scope
        for scope in evidence.scopes
    }
    results: dict[tuple[str, str], PlacementConstraint] = {}
    for placement in metrics.placements:
        key = (placement.scope_id, placement.ad_variant_id)
        if key in results:
            raise ConstraintError(f"Duplicate measured placement: {key!r}")
        scope_evidence = scopes.get(placement.scope_id)
        if scope_evidence is None:
            raise ConstraintError(
                f"Metrics reference unknown request scope {placement.scope_id!r}"
            )
        if str(scope_evidence.scope.get("case_id", "")) != request.case_id:
            raise ConstraintError(
                f"Scope {placement.scope_id!r} belongs to another case"
            )
        if str(scope_evidence.scope.get("scope_id", "")) != placement.scope_id:
            raise ConstraintError("Scope evidence identifier mismatch")
        if str(placement.scope.get("scope_id", "")) != placement.scope_id:
            raise ConstraintError("Metric placement scope identifier mismatch")

        scope_eligible = _eligibility(scope_evidence.scope)
        caps: list[Decimal] = []
        sources = set(placement.primary.source_ids)
        sources.update(placement.secondary.source_ids)
        reasons: list[str] = []
        if not scope_eligible:
            reasons.append("scope_ineligible")
        visual_rule = assess_visual_production_rule(
            request,
            evidence,
            placement.ad_variant_id,
        )
        if visual_rule is not None and not visual_rule.can_fund:
            reasons.append("creative_production_rule_unmet")
        clearance = assess_creative_clearance(
            request,
            evidence,
            placement.scope_id,
            placement.ad_variant_id,
        )
        if clearance is not None:
            sources.add(clearance.requirement.source_id)
            if clearance.status != STATUS_MET:
                reasons.append(f"creative_requirement_{clearance.status}")

        scope_cap = _optional_nonnegative_decimal(
            scope_evidence.scope.get("max_spend_usd"),
            f"scope {placement.scope_id} max_spend_usd",
        )
        if scope_cap is not None:
            caps.append(scope_cap)
            sources.add(placement.scope_id)

        active_limits = current_ad_limits(
            scope_evidence.ad_limits,
            placement.scope_id,
            placement.ad_variant_id,
            request.as_of,
        )
        ad_caps: list[Decimal] = []
        capacities: list[int] = []
        for record in active_limits:
            limit_id = _text(record, "limit_id", "ad limit")
            sources.add(limit_id)
            cap = _optional_nonnegative_decimal(
                record.get("max_spend_usd"),
                f"ad limit {limit_id} max_spend_usd",
            )
            if cap is not None:
                ad_caps.append(cap)
            capacity = record.get("remaining_capacity")
            if capacity is not None:
                if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
                    raise ConstraintError(
                        f"Invalid remaining_capacity in {limit_id!r}: {capacity!r}"
                    )
                capacities.append(capacity)
        if ad_caps:
            caps.append(min(ad_caps))

        remaining_capacity = min(capacities) if capacities else None
        if remaining_capacity == 0:
            reasons.append("no_remaining_capacity")
        if any(cap == 0 for cap in caps):
            reasons.append("zero_spend_cap")

        supported_projection = (
            request.uses_single_booking
            and placement.primary.status == STATUS_PROJECTED
        )
        if (
            placement.primary.status != STATUS_CONFIRMED
            and not supported_projection
        ) or placement.primary.value is None:
            reasons.append("primary_not_confirmed")
        if placement.outcome_count is None or placement.outcome_count <= 0:
            reasons.append("no_confirmed_qualifying_outcomes")
        if (
            request.minimum_confirmed_outcomes is not None
            and placement.outcome_count is not None
            and placement.outcome_count < request.minimum_confirmed_outcomes
        ):
            reasons.append("minimum_confirmed_outcomes_not_met")
        if (
            placement.primary.status in {STATUS_CONFIRMED, STATUS_PROJECTED}
            and request.objective == "net_value"
            and placement.primary.value is not None
            and placement.primary.value <= 0
        ):
            reasons.append("nonpositive_net_value")

        if placement.secondary.worst_case_pct is not None:
            if placement.secondary.meets_limit is not True:
                reasons.append("worst_case_limit_not_met")
        elif placement.secondary.status != STATUS_CONFIRMED:
            reasons.append("secondary_not_confirmed")
        elif placement.secondary.meets_limit is not True:
            reasons.append("secondary_limit_not_met")
        event = zero_event_check(request.question)
        if event is not None and not _shows_zero(scope_evidence, placement, event, sources):
            reasons.append("separate_zero_check_not_met")

        max_allocation = min(caps) if caps else None
        fundable = scope_eligible and not reasons
        results[key] = PlacementConstraint(
            ad_variant_id=placement.ad_variant_id,
            scope_id=placement.scope_id,
            eligible=scope_eligible,
            fundable=fundable,
            max_allocation_usd=max_allocation,
            remaining_capacity=remaining_capacity,
            reasons=tuple(dict.fromkeys(reasons)),
            source_ids=tuple(sorted(sources)),
        )
    return results


def _shows_zero(scope_evidence, placement, event: str, sources: set[str]) -> bool:
    """Return whether every delivery's latest separate review is final and zero."""
    checked = False
    for delivery in scope_evidence.deliveries:
        if str(delivery.delivery.get("delivery_id")) not in placement.delivery_ids:
            continue
        reviews = [
            r for r in delivery.secondary_reports
            if names_event(str(r.record.get("metric")), event)
        ]
        if not reviews:
            return False
        latest = max(reviews, key=lambda r: str(r.record.get("reported_on")))
        sources.add(str(latest.record["report_id"]))
        if not latest.settled_as_of or latest.record.get("numerator") != 0:
            return False
        checked = True
    return checked


def _eligibility(scope: Mapping[str, object]) -> bool:
    value = scope.get("eligible")
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return value == 1
    raise ConstraintError(
        f"Invalid eligible value for {scope.get('scope_id')!r}: {value!r}"
    )


def current_ad_limits(
    ad_limits: Sequence[Mapping[str, object]],
    scope_id: str,
    ad_variant_id: str,
    as_of: date,
) -> list[Mapping[str, object]]:
    """Return the limit records in force for one placement at ``as_of``.

    Limits are dated revisions: a later effective record replaces the earlier
    one (for example a provisional ceiling replaced by a signed clearance).
    Records sharing the latest dates all apply, so the tightest one binds.
    """
    active = [
        record
        for record in ad_limits
        if str(record.get("scope_id", "")) == scope_id
        and str(record.get("ad_id", "")) == ad_variant_id
        and _limit_is_active(record, as_of)
    ]
    if not active:
        return []

    def revision(record: Mapping[str, object]) -> tuple[date, date]:
        return (
            _date(record.get("effective_on"), "effective_on", record),
            _date(record.get("reported_on"), "reported_on", record),
        )

    latest = max(revision(record) for record in active)
    return [record for record in active if revision(record) == latest]


def _limit_is_active(record: Mapping[str, object], as_of: date) -> bool:
    reported_on = _date(record.get("reported_on"), "reported_on", record)
    effective_on = _date(record.get("effective_on"), "effective_on", record)
    return reported_on <= as_of and effective_on <= as_of


def _date(value: object, field: str, record: Mapping[str, object]) -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ConstraintError(f"Missing {field} in {_source_id(record)!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ConstraintError(
            f"Invalid {field} in {_source_id(record)!r}: {value!r}"
        ) from exc


def _optional_nonnegative_decimal(value: object, field: str) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ConstraintError(f"Invalid {field}: {value!r}")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConstraintError(f"Invalid {field}: {value!r}") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ConstraintError(f"Invalid {field}: {value!r}")
    return parsed


def _text(record: Mapping[str, object], field: str, context: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ConstraintError(f"Missing {field} in {context}")
    return value.strip()


def _source_id(record: Mapping[str, object]) -> str:
    for field in ("limit_id", "scope_id", "ad_id"):
        if record.get(field):
            return str(record[field])
    return "<unknown source>"


__all__ = [
    "ConstraintError",
    "PlacementConstraint",
    "assess_placement_constraints",
    "current_ad_limits",
]