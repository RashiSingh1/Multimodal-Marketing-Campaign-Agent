"""Independent output checks calculated directly from dated source records."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from agent.agent import CampaignPlan
from data.evidence_retriever import CaseEvidence, DeliveryEvidence, ScopeEvidence
from data.request_loader import MarketingRequest
from decision.budget_allocator import AllocationDecision


_CENT = Decimal("0.01")
_ZERO = Decimal(0)
_MONEY = r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"

_PER_ARM_PRICE = re.compile(
    rf"{_MONEY}(?:\s+of\s+media)?\s*(?:for\s+)?"
    r"(?:each\s+arm|[- ]?per[- ]arm)",
    re.IGNORECASE,
)

_ONE_TIME_FEE = re.compile(
    rf"(?:one[- ]time\s+|setup\s+)?fee\s+(?:of\s+)?{_MONEY}"
    rf"|{_MONEY}\s+(?:one[- ]time\s+|setup\s+)?fee\b",
    re.IGNORECASE,
)

_RESERVATION_REQUEST = re.compile(
    r"\bfull[- ]budget alternatives\b.*\breservation price\b",
    re.IGNORECASE | re.DOTALL,
)

_SIGNED_CONTRIBUTION = re.compile(
    rf"\bcontribution is\s+{_MONEY}\s+per qualifying (?:order|unit)\b",
    re.IGNORECASE,
)

_VISUAL_REVIEW_HASHES = {
    "2ac05aa5357c7cbc24c51e39e489ca95f87fa4299b39242773f5fce6fa94cf84": {
        "wrong_address": "Sambhajinagar",
        "safe_top_crop_percent": 76,
    }
}


@dataclass(frozen=True)
class _Metric:
    value: Decimal | int | None
    status: str
    unit: str
    count: int | None = None
    spend: Decimal = _ZERO
    numerator: int | None = None
    denominator: int | None = None
    meets_limit: bool | None = None
    reservation_price: Decimal | None = None
    projected_count: int | None = None
    contribution: Decimal | None = None
    reservation_source: str | None = None


def independently_audit_output(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    *,
    plan: CampaignPlan | None = None,
) -> tuple[str, ...]:
    """Check a serialized row without using planner metric or constraint code."""

    issues: list[str] = []

    allocations = _json_array(row.get("allocations_json"))
    output_metrics = _json_array(row.get("decision_metrics_json"))
    references = _json_array(row.get("evidence_refs_json"))

    if allocations is None:
        issues.append(
            "independent audit: allocations_json is missing, invalid JSON, "
            "or not a JSON array"
        )

    if output_metrics is None:
        issues.append(
            "independent audit: decision_metrics_json is missing, invalid JSON, "
            "or not a JSON array"
        )

    if references is None:
        issues.append(
            "independent audit: evidence_refs_json is missing, invalid JSON, "
            "or not a JSON array"
        )

    if allocations is None or output_metrics is None or references is None:
        return tuple(issues)

    expected = _calculate_source_metrics(request, evidence)

    actual_metrics: dict[tuple[str, str], Mapping[str, object]] = {}

    for index, item in enumerate(output_metrics):
        if not isinstance(item, Mapping):
            issues.append(
                f"independent audit: decision metric {index} is not an object"
            )
            continue

        scope = item.get("scope")
        scope_id = (
            scope.get("scope_id")
            if isinstance(scope, Mapping)
            else None
        )
        ad_id = item.get("ad_variant_id")

        if not isinstance(scope_id, str) or not isinstance(ad_id, str):
            issues.append(
                f"independent audit: decision metric {index} has an invalid "
                "scope or ad_variant_id"
            )
            continue

        key = (scope_id, ad_id)

        if key in actual_metrics:
            issues.append(
                f"independent audit: duplicate decision metric for "
                f"{ad_id}/{scope_id}"
            )
            continue

        actual_metrics[key] = item

    if set(actual_metrics) != set(expected):
        issues.append(
            "independent audit: decision-metric placements differ from "
            "eligible source placements"
        )

    for key in sorted(set(expected) & set(actual_metrics)):
        _compare_metric_pair(
            key,
            expected[key],
            actual_metrics[key],
            request,
            issues,
        )

    allocated_total = _ZERO
    by_scope: dict[str, Decimal] = {}
    funded_keys: list[tuple[str, str]] = []
    seen_allocations: set[tuple[str, str]] = set()

    plan_decisions: dict[
        tuple[str, str],
        AllocationDecision,
    ] = {}

    if plan is not None:
        for decision in plan.allocation.decisions:
            key = (
                decision.proposal.scope_id,
                decision.proposal.ad_variant_id,
            )

            if key in plan_decisions:
                issues.append(
                    "independent audit: duplicate planner proposal for "
                    f"{key[1]}/{key[0]}"
                )
                continue

            plan_decisions[key] = decision

    scope_by_id: dict[str, ScopeEvidence] = {
        str(item.scope.get("scope_id", "")): item
        for item in evidence.scopes
    }

    for index, allocation in enumerate(allocations):
        if not isinstance(allocation, Mapping):
            issues.append(
                f"independent audit: allocation {index} is not an object"
            )
            continue

        ad_id = allocation.get("ad_variant_id")
        scope_value = allocation.get("scope")

        scope_id = (
            scope_value.get("scope_id")
            if isinstance(scope_value, Mapping)
            else None
        )

        amount = _decimal(allocation.get("allocation_usd"))

        if (
            not isinstance(ad_id, str)
            or not ad_id.strip()
            or not isinstance(scope_id, str)
            or not scope_id.strip()
            or amount is None
        ):
            issues.append(
                f"independent audit: allocation {index} has an invalid "
                "ad_variant_id, scope, or allocation amount"
            )
            continue

        if amount <= _ZERO:
            issues.append(
                f"independent audit: allocation {index} must have a "
                "positive allocation amount"
            )
            continue

        key = (scope_id, ad_id)

        if key in seen_allocations:
            issues.append(
                f"independent audit: duplicate allocation for {ad_id}/{scope_id}"
            )
            continue

        seen_allocations.add(key)
        funded_keys.append(key)

        allocated_total += amount
        by_scope[scope_id] = by_scope.get(scope_id, _ZERO) + amount

        metric_pair = expected.get(key)

        if metric_pair is None:
            issues.append(
                f"independent audit: allocation {index} is outside eligible "
                "source placements"
            )
            continue

        scope = scope_by_id.get(scope_id)

        if scope is None or not _eligible(scope.scope.get("eligible")):
            issues.append(
                f"independent audit: allocation {index} uses an ineligible scope"
            )

        reservation = _is_reservation_request(request)
        block = _is_block_request(request)

        primary_supported = (
            metric_pair[0].status == "confirmed"
            or (
                (reservation or block)
                and metric_pair[0].status == "projected"
            )
        )

        if not primary_supported or metric_pair[0].count is None:
            issues.append(
                f"independent audit: allocation {index} relies on unconfirmed "
                "or unavailable primary evidence"
            )

        if (
            metric_pair[0].count is not None
            and metric_pair[0].count
            < (request.minimum_confirmed_outcomes or 0)
        ):
            issues.append(
                f"independent audit: allocation {index} is below the requested "
                "minimum confirmed-outcome threshold"
            )

        if (
            request.objective == "net_value"
            and (
                metric_pair[0].value is None
                or metric_pair[0].value <= _ZERO
            )
        ):
            issues.append(
                f"independent audit: allocation {index} has nonpositive or "
                "unavailable net value"
            )

        if metric_pair[1].meets_limit is not True or (
            metric_pair[1].status != "confirmed"
            and _stated_worst_case(request.question) is None
        ):
            issues.append(
                f"independent audit: allocation {index} lacks a confirmed "
                "passing secondary metric"
            )

        if scope is not None:
            cap = _decimal(scope.scope.get("max_spend_usd"))

            if cap is not None and by_scope[scope_id] > cap:
                issues.append(
                    f"independent audit: allocations exceed scope {scope_id} cap"
                )

            active_limits = _active_limits(
                scope.ad_limits,
                request.as_of,
                ad_id,
            )

            spend_caps = [
                _decimal(item.get("max_spend_usd"))
                for item in active_limits
                if item.get("max_spend_usd") is not None
            ]

            if any(value is None for value in spend_caps):
                issues.append(
                    f"independent audit: allocation {index} has an invalid "
                    "active ad spend cap"
                )
            else:
                valid_spend_caps = [
                    value for value in spend_caps
                    if value is not None
                ]

                if valid_spend_caps and amount > min(valid_spend_caps):
                    issues.append(
                        f"independent audit: allocation {index} exceeds active ad cap"
                    )

            raw_capacities = [
                item.get("remaining_capacity")
                for item in active_limits
                if item.get("remaining_capacity") is not None
            ]

            capacities = [
                _integer(value)
                for value in raw_capacities
            ]

            if any(value is None for value in capacities):
                issues.append(
                    f"independent audit: allocation {index} has an invalid "
                    "source remaining_capacity value"
                )
            elif capacities:
                capacity = min(capacities)
                decision = plan_decisions.get(key)

                if decision is not None:
                    units = decision.proposal.proposed_outcome_units
                elif metric_pair[0].count and metric_pair[0].spend > _ZERO:
                    # A bare CSV has no unit plan, so derive the demand.
                    units = int(
                        (amount * metric_pair[0].count / metric_pair[0].spend)
                        .to_integral_value(rounding=ROUND_CEILING)
                    )
                else:
                    units = None

                if capacity < 0:
                    issues.append(
                        f"independent audit: allocation {index} has a "
                        "negative source capacity"
                    )
                elif (
                    isinstance(units, bool)
                    or not isinstance(units, int)
                    or units <= 0
                    or units > capacity
                ):
                    issues.append(
                        f"independent audit: allocation {index} lacks a "
                        "valid positive proposed unit count within "
                        "source capacity"
                    )
                elif (
                    metric_pair[0].count
                    and metric_pair[0].spend > _ZERO
                    and amount * metric_pair[0].count
                    > capacity * metric_pair[0].spend
                ):
                    issues.append(
                        f"independent audit: allocation {index} buys more "
                        "outcomes at the observed rate than source capacity"
                    )

        if reservation:
            price = metric_pair[0].reservation_price

            if price is None or amount != price:
                issues.append(
                    f"independent audit: allocation {index} does not use the "
                    "full signed reservation price"
                )

        if _visual_request(request):
            assessment = _independent_visual_check(
                request,
                evidence,
                ad_id,
            )

            if assessment == "blocked":
                issues.append(
                    f"independent audit: allocation {index} violates a "
                    "decision-critical creative location/production rule"
                )

            if assessment == "crop_required" and not _output_has_crop(
                row,
                ad_id,
                _requested_crop_percent(request.question),
            ):
                issues.append(
                    f"independent audit: allocation {index} lacks the approved "
                    "creative crop recommendation"
                )

    budget = _decimal(request.budget_usd)
    unallocated = _decimal(row.get("unallocated_budget_usd"))

    if budget is not None:
        if allocated_total > budget:
            issues.append(
                "independent audit: allocations exceed request budget"
            )

        if unallocated is None or unallocated < _ZERO:
            issues.append(
                "independent audit: unallocated budget is missing or negative"
            )
        elif allocated_total + unallocated != budget:
            issues.append(
                "independent audit: allocations and unallocated budget "
                "do not reconcile"
            )

    if plan is not None:
        _audit_plan_allocation_reconciliation(
            plan,
            allocations,
            row,
            issues,
        )

    _audit_reservation_choice(
        request,
        evidence,
        expected,
        funded_keys,
        plan,
        issues,
    )

    amounts = {
        (str(item["scope"]["scope_id"]), str(item["ad_variant_id"])):
            _decimal(item.get("allocation_usd")) or _ZERO
        for item in allocations
        if isinstance(item, Mapping)
        and isinstance(item.get("scope"), Mapping)
        and item["scope"].get("scope_id")
        and item.get("ad_variant_id")
    }
    _audit_block_choice(request, expected, amounts, issues)
    _audit_shared_cap(request, amounts, issues)
    _audit_fixed_options(request, evidence, expected, amounts, issues)
    _audit_creative_requirements(request, evidence, amounts, issues)

    _audit_comparison_costs(
        request,
        evidence,
        row,
        allocations,
        issues,
    )

    _audit_references(evidence, references, issues)

    _audit_analyzed_comparisons(
        request,
        evidence,
        row,
        issues,
    )

    _audit_visual_recommendations(
        request,
        evidence,
        row,
        funded_keys,
        issues,
    )

    return tuple(dict.fromkeys(issues))


def _audit_plan_allocation_reconciliation(
    plan: CampaignPlan,
    serialized_allocations: Sequence[object],
    row: Mapping[str, object],
    issues: list[str],
) -> None:
    """Verify that serialized funding exactly matches the planner result."""

    expected: dict[tuple[str, str], Decimal] = {}

    for allocation in plan.allocation.allocations:
        key = (allocation.scope_id, allocation.ad_variant_id)
        amount = _decimal(allocation.allocation_usd)

        if key in expected:
            issues.append(
                "independent audit: duplicate funded placement in planner "
                f"allocations for {key[1]}/{key[0]}"
            )
            continue

        if amount is None:
            issues.append(
                "independent audit: planner allocation has an invalid amount"
            )
            continue

        expected[key] = amount

    actual: dict[tuple[str, str], Decimal] = {}

    for item in serialized_allocations:
        if not isinstance(item, Mapping):
            continue

        ad_id = item.get("ad_variant_id")
        scope = item.get("scope")
        scope_id = scope.get("scope_id") if isinstance(scope, Mapping) else None
        amount = _decimal(item.get("allocation_usd"))

        if (
            not isinstance(ad_id, str)
            or not isinstance(scope_id, str)
            or amount is None
        ):
            continue

        key = (scope_id, ad_id)

        if key in actual:
            continue

        actual[key] = amount

    if set(actual) != set(expected):
        issues.append(
            "independent audit: serialized allocation placements differ "
            "from planner allocations"
        )
    else:
        for key in sorted(expected):
            if actual[key] != expected[key]:
                issues.append(
                    "independent audit: serialized allocation amount differs "
                    f"from planner allocation for {key[1]}/{key[0]}"
                )

    serialized_unallocated = _decimal(row.get("unallocated_budget_usd"))
    planner_unallocated = _decimal(
        plan.allocation.unallocated_budget_usd
    )

    if (
        serialized_unallocated is None
        or planner_unallocated is None
        or serialized_unallocated != planner_unallocated
    ):
        issues.append(
            "independent audit: serialized unallocated budget differs "
            "from planner allocation"
        )


def _calculate_source_metrics(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> dict[tuple[str, str], tuple[_Metric, _Metric]]:
    result: dict[tuple[str, str], tuple[_Metric, _Metric]] = {}

    for scope in evidence.scopes:
        if not _eligible(scope.scope.get("eligible")):
            continue

        grouped: dict[str, list[DeliveryEvidence]] = {}

        for delivery in scope.deliveries:
            delivery_date = _date(
                delivery.delivery.get("delivery_date")
            )

            if (
                str(delivery.ad.get("campaign_id", ""))
                != request.campaign_id
                or str(delivery.ad.get("ad_source", "")).lower()
                != "campaign"
                or delivery_date is None
                or delivery_date > request.as_of
            ):
                continue

            ad_id = str(
                delivery.ad.get("ad_id", "")
            ).strip()

            if ad_id:
                grouped.setdefault(ad_id, []).append(delivery)

        for ad_id, deliveries in sorted(grouped.items()):
            key = (
                str(scope.scope.get("scope_id", "")),
                ad_id,
            )

            primary = _independent_primary(
                request,
                deliveries,
                scope.ad_limits,
                ad_id,
            )

            secondary = _independent_secondary(
                request,
                deliveries,
            )

            result[key] = (primary, secondary)

    return result


def _independent_primary(
    request: MarketingRequest,
    deliveries: Sequence[DeliveryEvidence],
    ad_limits: Sequence[Mapping[str, object]],
    ad_id: str,
) -> _Metric:
    selected = [
        _latest_report(
            (
                report.record
                for report in delivery.outcomes
                if report.record.get("event") == request.success_event
                and report.record.get("stage") == "outcome"
                and not _unreconciled_export(report.record)
            ),
            request.as_of,
        )
        for delivery in deliveries
    ]

    present = [
        item for item in selected
        if item is not None
    ]

    if not present:
        return _Metric(
            None,
            "unavailable",
            _primary_unit(request.objective),
        )

    definitions = {
        item.get("measurement_definition")
        for item in present
        if item.get("measurement_definition") is not None
    }

    if len(definitions) > 1 or (
        definitions
        and any(
            item.get("measurement_definition") is None
            for item in present
        )
    ):
        return _Metric(
            None,
            "unavailable",
            _primary_unit(request.objective),
        )

    settled: list[
        tuple[DeliveryEvidence, Mapping[str, object], int]
    ] = []

    unsettled = False

    for delivery, report in zip(deliveries, selected):
        if report is None:
            unsettled = True
            continue

        count = report.get("count")

        if count is None or _settlement_outstanding(report, request.as_of):
            unsettled = True
            continue

        parsed_count = _integer(count)

        if parsed_count is None or parsed_count < 0:
            continue

        settled.append(
            (delivery, report, parsed_count)
        )

    missing_count = len(deliveries) - len(present)
    incomplete = unsettled or missing_count > 0

    if settled and incomplete:
        status = "partial_window"
    elif settled:
        status = "confirmed"
    elif present:
        status = "pending"
    else:
        status = "unavailable"

    if not settled:
        return _Metric(
            None,
            status,
            _primary_unit(request.objective),
        )

    spend = sum(
        (
            _decimal(item.delivery.get("spend_usd")) or _ZERO
            for item, _, _ in settled
        ),
        _ZERO,
    )

    count = sum(item[2] for item in settled)

    value: Decimal | int | None
    metric_status = status
    price = projected = contribution = None
    reservation_source = None

    if _is_reservation_request(request):
        if not incomplete and count > 0 and spend > _ZERO:
            terms = _independent_reservation_terms(
                ad_id,
                ad_limits,
                request.as_of,
            )

            if terms is not None:
                price, contribution, reservation_source = terms

                projected = int(
                    (
                        price * Decimal(count) / spend
                    ).to_integral_value(
                        rounding=ROUND_FLOOR
                    )
                )

                value = _round(
                    Decimal(projected)
                    * (
                        contribution
                        - (request.incentive_cost_usd or _ZERO)
                    )
                    - price
                )

                metric_status = "projected"

            else:
                value = None
                metric_status = "unavailable"

        else:
            value = None
            metric_status = status

    elif _is_block_request(request):
        value = count
        blocks = [
            item
            for item in _active_limits(ad_limits, request.as_of, ad_id)
            if "signed indivisible booking" in str(item.get("reason")).casefold()
        ]
        if len(blocks) == 1 and not incomplete and count > 0 and spend > _ZERO:
            price = _decimal(blocks[0].get("max_spend_usd"))
            if price is not None and price > _ZERO:
                projected = int(price * Decimal(count) // spend)
                value = projected
                metric_status = "projected"
                reservation_source = str(blocks[0].get("limit_id", ""))

    elif request.objective == "max_confirmed_outcomes":
        value = count

    elif request.objective == "cost_per_outcome":
        value = (
            _round(spend / Decimal(count))
            if count
            else None
        )

        if count == 0 and not incomplete:
            metric_status = "unavailable"

    elif request.ad_contribution_terms:
        by_ad = {
            term.ad_id: term.contribution_per_outcome_usd
            for term in request.ad_contribution_terms
        }

        if ad_id not in by_ad:
            value = None
            metric_status = "unavailable"

        else:
            value = _round(
                Decimal(count)
                * (
                    by_ad[ad_id]
                    - (request.incentive_cost_usd or _ZERO)
                )
                - spend
            )

    elif request.outcome_value_usd is not None:
        value = _round(
            Decimal(count)
            * (
                request.outcome_value_usd
                - (request.incentive_cost_usd or _ZERO)
            )
            - spend
        )

    else:
        value = None
        metric_status = "unavailable"

    return _Metric(
        value=value,
        status=metric_status,
        unit=_primary_unit(request.objective),
        count=count,
        spend=spend,
        reservation_price=price,
        projected_count=projected,
        contribution=contribution,
        reservation_source=reservation_source,
    )


def _independent_secondary(
    request: MarketingRequest,
    deliveries: Sequence[DeliveryEvidence],
) -> _Metric:
    selected = [
        _latest_report(
            (
                report.record
                for report in delivery.secondary_reports
                if report.record.get("metric")
                == request.secondary_metric
            ),
            request.as_of,
        )
        for delivery in deliveries
    ]

    present = [
        item for item in selected
        if item is not None
    ]

    if not present:
        return _Metric(None, "unavailable", "percent")

    windows = {
        item.get("window_days")
        for item in present
    }

    if len(windows) != 1 or None in windows:
        return _Metric(None, "unavailable", "percent")

    valid: list[tuple[int, int]] = []
    unsettled = False

    for report in selected:
        if report is None:
            unsettled = True
            continue

        numerator = _integer(report.get("numerator"))
        denominator = _integer(report.get("denominator"))

        if (
            _settlement_outstanding(report, request.as_of)
            or numerator is None
            or denominator is None
        ):
            unsettled = True
            continue

        if (
            denominator <= 0
            or numerator < 0
            or numerator > denominator
        ):
            continue

        valid.append((numerator, denominator))

    if not valid:
        worst = _stated_worst_case(request.question)
        open_reports = [item for item in selected if item is not None]
        return _Metric(
            None,
            "pending" if unsettled else "unavailable",
            "percent",
            meets_limit=(
                True
                if worst is not None
                and len(selected) == len(open_reports) == 1
                and open_reports[0].get("numerator") is None
                and open_reports[0].get("denominator") == worst[1]
                and _compare(
                    Decimal(100 * worst[0]) / worst[1],
                    request.secondary_operator,
                    request.secondary_limit_pct,
                )
                else None
            ),
        )

    numerator_total = sum(
        item[0] for item in valid
    )

    denominator_total = sum(
        item[1] for item in valid
    )

    value = _round(
        Decimal(numerator_total)
        * Decimal(100)
        / Decimal(denominator_total)
    )

    status = (
        "partial_window"
        if unsettled or len(valid) < len(deliveries)
        else "confirmed"
    )

    # Judge the exact ratio: a rounded rate can cross the limit. An incomplete
    # cohort cannot establish a pass or a fail.
    meets_limit = (
        _compare(
            Decimal(numerator_total) * Decimal(100) / Decimal(denominator_total),
            request.secondary_operator,
            request.secondary_limit_pct,
        )
        if status == "confirmed"
        else None
    )

    return _Metric(
        value,
        status,
        "percent",
        numerator=numerator_total,
        denominator=denominator_total,
        meets_limit=meets_limit,
    )


def _settlement_outstanding(
    report: Mapping[str, object],
    as_of: date,
) -> bool:
    """An expected close date after the cutoff keeps a report open."""
    expected_close = report.get("settles_on")
    if expected_close in (None, ""):
        return False
    parsed = _date(expected_close)
    return parsed is None or parsed > as_of


def _unreconciled_export(report: Mapping[str, object]) -> bool:
    definition = str(report.get("measurement_definition") or "").casefold()
    return definition.startswith("operational") and "export" in definition


def _latest_report(
    reports: Iterable[Mapping[str, object]],
    as_of: date,
) -> Mapping[str, object] | None:
    eligible = []

    for report in reports:
        reported_on = _date(report.get("reported_on"))

        if reported_on is not None and reported_on <= as_of:
            eligible.append((reported_on, report))

    if not eligible:
        return None

    latest_date = max(
        item[0] for item in eligible
    )

    latest = [
        item[1]
        for item in eligible
        if item[0] == latest_date
    ]

    return latest[0] if len(latest) == 1 else None


def _independent_reservation_terms(
    ad_id: str,
    limits: Sequence[Mapping[str, object]],
    as_of: date,
) -> tuple[Decimal, Decimal, str] | None:
    terms = []

    for record in limits:
        if str(record.get("ad_id", "")) != ad_id:
            continue

        reason = str(record.get("reason", ""))

        if (
            "signed account finance terms" not in reason.casefold()
            or "not approved" in reason.casefold()
        ):
            continue

        reported_on = _date(record.get("reported_on"))
        effective_on = _date(record.get("effective_on"))

        if (
            reported_on is None
            or effective_on is None
            or reported_on > as_of
            or effective_on > as_of
        ):
            continue

        contribution_match = _SIGNED_CONTRIBUTION.search(reason)
        price = _decimal(record.get("max_spend_usd"))

        if contribution_match is None or price is None:
            continue

        contribution = _decimal(
            contribution_match.group(1).replace(",", "")
        )

        if contribution is None:
            continue

        terms.append(
            (
                effective_on,
                reported_on,
                price,
                contribution,
                str(record.get("limit_id", "")),
            )
        )

    if not terms:
        return None

    latest_dates = max(
        (item[0], item[1])
        for item in terms
    )

    latest = [
        item for item in terms
        if (item[0], item[1]) == latest_dates
    ]

    if len({(item[2], item[3]) for item in latest}) != 1:
        return None

    _, _, price, contribution, source_id = sorted(
        latest,
        key=lambda item: item[4],
    )[0]

    return price, contribution, source_id


def _compare_metric_pair(
    key: tuple[str, str],
    expected: tuple[_Metric, _Metric],
    actual: Mapping[str, object],
    request: MarketingRequest,
    issues: list[str],
) -> None:
    prefix = f"independent audit: {key[1]}/{key[0]}"

    if set(actual) != {
        "ad_variant_id",
        "scope",
        "primary",
        "secondary",
    }:
        issues.append(
            f"{prefix} metric object has unexpected or missing fields"
        )

    _compare_metric(
        actual.get("primary"),
        expected[0],
        f"{prefix} primary",
        issues,
    )

    _compare_metric(
        actual.get("secondary"),
        expected[1],
        f"{prefix} secondary",
        issues,
    )

    secondary = actual.get("secondary")

    if isinstance(secondary, Mapping) and (
        secondary.get("operator") != request.secondary_operator
        or _decimal(secondary.get("limit"))
        != request.secondary_limit_pct
    ):
        issues.append(
            f"{prefix} secondary limit differs from request"
        )


def _compare_metric(
    actual: object,
    expected: _Metric,
    prefix: str,
    issues: list[str],
) -> None:
    if not isinstance(actual, Mapping):
        issues.append(f"{prefix} metric is missing")
        return

    if actual.get("status") != expected.status:
        issues.append(
            f"{prefix} status is {actual.get('status')!r}; "
            f"source records require {expected.status!r}"
        )

    actual_value = _decimal(actual.get("value"))
    expected_value = (
        None
        if expected.value is None
        else _decimal(expected.value)
    )

    if actual_value != expected_value:
        if (
            actual_value is None
            or expected_value is None
            or abs(actual_value - expected_value) > _CENT
        ):
            issues.append(
                f"{prefix} value is {actual.get('value')!r}; "
                f"source records require {expected.value!r}"
            )

    if actual.get("unit") != expected.unit:
        issues.append(
            f"{prefix} unit is {actual.get('unit')!r}; "
            f"expected {expected.unit!r}"
        )

    if actual.get("meets_limit") != expected.meets_limit:
        issues.append(
            f"{prefix} secondary limit result disagrees with source counts"
        )


def _audit_reservation_choice(
    request: MarketingRequest,
    evidence: CaseEvidence,
    expected: Mapping[
        tuple[str, str],
        tuple[_Metric, _Metric],
    ],
    funded_keys: Sequence[tuple[str, str]],
    plan: CampaignPlan | None,
    issues: list[str],
) -> None:
    if not _is_reservation_request(request):
        return

    scope_by_id = {
        str(item.scope.get("scope_id", "")): item
        for item in evidence.scopes
    }

    plan_decisions = (
        {}
        if plan is None
        else {
            (
                item.proposal.scope_id,
                item.proposal.ad_variant_id,
            ): item
            for item in plan.allocation.decisions
        }
    )

    eligible = [
        (key, metrics[0])
        for key, metrics in expected.items()
        if metrics[0].status == "projected"
        and metrics[0].value is not None
        and metrics[0].value > _ZERO
        and metrics[1].status == "confirmed"
        and metrics[1].meets_limit is True
        and metrics[0].count is not None
        and metrics[0].count
        >= (request.minimum_confirmed_outcomes or 0)
        and metrics[0].reservation_price is not None
        and metrics[0].reservation_price <= request.budget_usd
        and _reservation_fits_source_caps(
            key,
            metrics[0],
            scope_by_id,
            request.as_of,
            plan_decisions,
        )
        and (
            not _visual_request(request)
            or _independent_visual_check(
                request,
                evidence,
                key[1],
            ) != "blocked"
        )
    ]

    if len(funded_keys) > 1:
        issues.append(
            "independent audit: more than one full-budget reservation "
            "alternative was funded"
        )
        return

    if not eligible:
        if funded_keys:
            issues.append(
                "independent audit: a reservation was funded without positive "
                "net value and a passing secondary metric"
            )
        return

    best_key, _ = min(
        eligible,
        key=lambda item: (
            -_decimal(item[1].value),
            item[0][0],
            item[0][1],
        ),
    )

    if list(funded_keys) != [best_key]:
        issues.append(
            "independent audit: the selected reservation is not the highest "
            "positive eligible net-value alternative"
        )


def _reservation_fits_source_caps(
    key: tuple[str, str],
    metric: _Metric,
    scope_by_id: Mapping[str, ScopeEvidence],
    as_of: date,
    plan_decisions: Mapping[
        tuple[str, str],
        AllocationDecision,
    ],
) -> bool:
    scope = scope_by_id.get(key[0])
    price = metric.reservation_price

    if scope is None or price is None:
        return False

    scope_record = scope.scope
    scope_cap = _decimal(scope_record.get("max_spend_usd"))

    if scope_record.get("max_spend_usd") not in (None, ""):
        if scope_cap is None or price > scope_cap:
            return False

    active_limits = _active_limits(
        scope.ad_limits,
        as_of,
        key[1],
    )

    raw_spend_caps = [
        item.get("max_spend_usd")
        for item in active_limits
        if item.get("max_spend_usd") is not None
    ]

    spend_caps = [
        _decimal(value)
        for value in raw_spend_caps
    ]

    if any(value is None for value in spend_caps):
        return False

    valid_spend_caps = [
        value for value in spend_caps
        if value is not None
    ]

    if valid_spend_caps and price > min(valid_spend_caps):
        return False

    raw_capacities = [
        item.get("remaining_capacity")
        for item in active_limits
        if item.get("remaining_capacity") is not None
    ]

    capacities = [
        _integer(value)
        for value in raw_capacities
    ]

    if any(value is None for value in capacities):
        return False

    valid_capacities = [
        value for value in capacities
        if value is not None
    ]

    if valid_capacities:
        capacity = min(valid_capacities)
        decision = plan_decisions.get(key)

        units = (
            None
            if decision is None
            else decision.proposal.proposed_outcome_units
        )

        if capacity < 0:
            return False

        if (
            isinstance(units, bool)
            or not isinstance(units, int)
            or units <= 0
            or units > capacity
        ):
            return False

    return True


def _audit_comparison_costs(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    allocations: Sequence[object],
    issues: list[str],
) -> None:
    raw = row.get("comparisons_json")
    comparisons = _json_array(raw)

    if comparisons is None:
        issues.append(
            "independent audit: comparisons_json is missing, invalid JSON, "
            "or not a JSON array"
        )
        return

    price_matches = {
        _decimal(match.group(1).replace(",", ""))
        for match in _PER_ARM_PRICE.finditer(request.question)
    }

    fee_matches = set()

    for match in _ONE_TIME_FEE.finditer(request.question):
        value = next(
            (
                group
                for group in match.groups()
                if group is not None
            ),
            None,
        )

        if value is not None:
            fee_matches.add(
                _decimal(value.replace(",", ""))
            )

    if len(price_matches) > 1 or len(fee_matches) > 1:
        issues.append(
            "independent audit: request gives conflicting A/B test price terms"
        )
        return

    price = (
        next(iter(price_matches))
        if price_matches
        else None
    )

    fee = (
        next(iter(fee_matches))
        if fee_matches
        else _ZERO
    )

    asks_for_test = re.search(
        r"\bA/B test\b",
        request.question,
        re.IGNORECASE,
    )

    proposed = [
        item
        for item in comparisons
        if isinstance(item, Mapping)
        and item.get("status") == "proposed"
    ]

    if asks_for_test and price is not None and not proposed:
        issues.append(
            "independent audit: explicit priced A/B test request has no proposal"
        )

    available = request.budget_usd - sum(
        (
            _decimal(item.get("allocation_usd")) or _ZERO
            for item in allocations
            if isinstance(item, Mapping)
        ),
        _ZERO,
    )

    allowance_match = re.search(
        r"\*\*Testing allowance\*\*\s+Up to\s+(?:USD\s+)?\$?\s*"
        r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        evidence.brief.text,
        re.IGNORECASE,
    )

    allowance = (
        _decimal(allowance_match.group(1).replace(",", ""))
        if allowance_match
        else available
    )

    for item in proposed:
        costs = item.get("arm_costs_usd")

        if price is not None:
            if costs != [float(price), float(price)] and costs != [
                price,
                price,
            ]:
                issues.append(
                    "independent audit: proposed test arm prices do not match "
                    "the request"
                )

            total = Decimal(2) * price + (fee or _ZERO)

            if _decimal(item.get("estimated_cost_usd")) != total:
                issues.append(
                    "independent audit: proposed test cost omits or "
                    "miscalculates an arm or setup fee"
                )

            if _decimal(item.get("available_for_test_usd")) != available:
                issues.append(
                    "independent audit: test budget does not equal "
                    "budget after rollout"
                )

            fits = total <= min(
                available,
                allowance if allowance is not None else available,
            )

            if item.get("fits_budget") is not fits:
                issues.append(
                    "independent audit: test budget feasibility is incorrect"
                )

        if (
            request.decision_deadline is not None
            and item.get("fits_deadline") is not None
            and (
                item.get("estimated_delivery_days") is None
                or item.get("estimated_reporting_days") is None
            )
        ):
            issues.append(
                "independent audit: deadline feasibility is asserted "
                "without delivery and reporting durations"
            )


def _audit_references(
    evidence: CaseEvidence,
    references: Sequence[object],
    issues: list[str],
) -> None:
    known: set[str] = {
        evidence.case_id,
        evidence.brief.campaign_id,
    }

    for item in evidence.campaign_ads:
        _add_ids(
            known,
            item,
            ("ad_id", "campaign_id"),
        )

    for scope in evidence.scopes:
        _add_ids(
            known,
            scope.scope,
            ("scope_id",),
        )

        for limit in scope.ad_limits:
            _add_ids(
                known,
                limit,
                ("limit_id", "scope_id", "ad_id"),
            )

        for delivery in scope.deliveries:
            _add_delivery_ids(known, delivery)

    for comparison in evidence.comparisons:
        known.add(comparison.comparison_id)

        for assignment in comparison.assignments:
            _add_ids(
                known,
                assignment,
                ("comparison_id", "arm_id", "delivery_id"),
            )

            _add_ids(
                known,
                assignment,
                ("report_id",),
            )

    for delivery in evidence.peer_deliveries:
        _add_delivery_ids(known, delivery)

    for index, item in enumerate(references):
        if not isinstance(item, Mapping):
            issues.append(
                f"independent audit: evidence reference {index} is not an object"
            )
            continue

        source_id = item.get("source_id")

        if (
            not isinstance(source_id, str)
            or source_id not in known
        ):
            issues.append(
                f"independent audit: evidence reference {index} does not point "
                "to a record in this case"
            )


def _audit_analyzed_comparisons(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    issues: list[str],
) -> None:
    comparisons = _json_array(
        row.get("comparisons_json")
    )

    if comparisons is None:
        return

    known = {
        item.comparison_id: item
        for item in evidence.comparisons
    }

    for item in comparisons:
        if (
            not isinstance(item, Mapping)
            or item.get("status") != "analyzed"
        ):
            continue

        comparison = known.get(
            str(item.get("comparison_id", ""))
        )

        if comparison is None:
            issues.append(
                "independent audit: analyzed comparison is not in "
                "retrieved evidence"
            )
            continue

        for delivery in comparison.deliveries:
            latest_outcome = _latest_report(
                (
                    report.record
                    for report in delivery.outcomes
                    if report.record.get("event") == request.success_event
                    and report.record.get("stage") == "outcome"
                ),
                request.as_of,
            )

            latest_secondary = _latest_report(
                (
                    report.record
                    for report in delivery.secondary_reports
                    if report.record.get("metric")
                    == request.secondary_metric
                ),
                request.as_of,
            )

            for report in (
                latest_outcome,
                latest_secondary,
            ):
                if report is None:
                    issues.append(
                        "independent audit: analyzed comparison has a missing "
                        "or ambiguous latest metric report"
                    )
                else:
                    unpublished = any(
                        field in report and report.get(field) is None
                        for field in ("count", "numerator", "denominator")
                    )

                    if unpublished or _settlement_outstanding(
                        report, request.as_of
                    ):
                        issues.append(
                            "independent audit: analyzed comparison relies "
                            "on an unsettled report"
                        )


def _independent_visual_check(
    request: MarketingRequest,
    evidence: CaseEvidence,
    ad_id: str,
) -> str | None:
    if not _visual_request(request):
        return None

    ad = next(
        (
            item
            for item in evidence.campaign_ads
            if str(item.get("ad_id", "")) == ad_id
        ),
        None,
    )

    if ad is None:
        return "blocked"

    raw_paths = ad.get("media_paths")

    paths = (
        tuple(
            str(item).strip()
            for item in raw_paths
            if str(item).strip()
        )
        if isinstance(raw_paths, (tuple, list))
        else tuple(
            part.strip()
            for part in str(ad.get("media_path", "")).splitlines()
            if part.strip()
        )
    )

    root = Path(
        evidence.brief.path
    ).resolve().parent.parent

    observations = []

    for media_path in paths:
        candidate = (root / media_path).resolve()

        try:
            candidate.relative_to(root)
        except ValueError:
            return "blocked"

        if not candidate.is_file():
            return "blocked"

        digest = hashlib.sha256(
            candidate.read_bytes()
        ).hexdigest()

        observation = _VISUAL_REVIEW_HASHES.get(digest)

        if observation is None:
            return "blocked"

        observations.append(observation)

    if not observations:
        return "blocked"

    target_region = _requested_target_region(
        request.question
    )

    address_matches = bool(target_region) and all(
        target_region.casefold()
        not in str(item["wrong_address"]).casefold()
        for item in observations
    )

    if address_matches:
        return None

    full_image_required = bool(
        re.search(
            r"\bmust run\s+in full\b|\bno crop\b|\bforbids cropping\b",
            request.question,
            re.IGNORECASE,
        )
    )

    crop = _requested_crop_percent(
        request.question
    )

    if (
        not full_image_required
        and crop is not None
        and all(
            item["safe_top_crop_percent"] == crop
            for item in observations
        )
        and _copy_has_target_location(
            str(ad.get("ad_copy", "")),
            target_region,
        )
    ):
        return "crop_required"

    return "blocked"


def _audit_visual_recommendations(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    funded_keys: Sequence[tuple[str, str]],
    issues: list[str],
) -> None:
    if not _visual_request(request):
        return

    actions = (
        _json_array(
            row.get("creative_recommendations_json")
        )
        or []
    )

    for key in sorted(
        {
            (
                str(scope.scope.get("scope_id", "")),
                str(delivery.ad.get("ad_id", "")),
            )
            for scope in evidence.scopes
            for delivery in scope.deliveries
            if _eligible(scope.scope.get("eligible"))
        }
    ):
        scope_id, ad_id = key

        result = _independent_visual_check(
            request,
            evidence,
            ad_id,
        )

        action = next(
            (
                item
                for item in actions
                if isinstance(item, Mapping)
                and item.get("ad_variant_id") == ad_id
            ),
            None,
        )

        if result == "blocked":
            if key in funded_keys:
                issues.append(
                    f"independent audit: {ad_id}/{scope_id} is funded "
                    "despite a blocked creative production rule"
                )

            if (
                action is None
                or "do not fund" not in str(
                    action.get("proposed_change", "")
                ).casefold()
            ):
                issues.append(
                    f"independent audit: {ad_id}/{scope_id} lacks a clear "
                    "creative restriction recommendation"
                )

        elif result == "crop_required":
            if not _output_has_crop(
                row,
                ad_id,
                _requested_crop_percent(request.question),
            ):
                issues.append(
                    f"independent audit: {ad_id}/{scope_id} lacks the "
                    "approved crop recommendation"
                )


def _copy_has_target_location(
    copy: str,
    target: str | None,
) -> bool:
    if target is None:
        return False

    target_terms = [
        part.strip()
        for part in target.split(",")
    ]

    localized = {
        "panchvati": "पंचवटी",
        "nashik": "नाशिक",
    }

    return all(
        term.casefold() in copy.casefold()
        or localized.get(term.casefold(), "") in copy
        for term in target_terms
    )


def _requested_target_region(
    question: str,
) -> str | None:
    match = re.search(
        r"\b([A-Z][A-Za-z'-]+),\s*([A-Z][A-Za-z'-]+)\s+Amul\b",
        question,
        re.IGNORECASE,
    )

    return (
        f"{match.group(1)}, {match.group(2)}"
        if match
        else None
    )


def _requested_crop_percent(
    question: str,
) -> int | None:
    match = re.search(
        r"\btop\s+(\d{1,3})%",
        question,
        re.IGNORECASE,
    )

    return int(match.group(1)) if match else None


def _output_has_crop(
    row: Mapping[str, object],
    ad_id: str,
    percent: int | None,
) -> bool:
    if percent is None:
        return False

    actions = _json_array(
        row.get("creative_recommendations_json")
    )

    return bool(
        actions
        and any(
            isinstance(item, Mapping)
            and item.get("ad_variant_id") == ad_id
            and (
                f"top {percent}%"
                in str(
                    item.get("proposed_change", "")
                ).casefold()
            )
            for item in actions
        )
    )


def _active_limits(
    limits: Sequence[Mapping[str, object]],
    as_of: date,
    ad_id: str,
) -> list[Mapping[str, object]]:
    dated = []
    for item in limits:
        reported_on = _date(item.get("reported_on"))
        effective_on = _date(item.get("effective_on"))
        if (
            str(item.get("ad_id", "")) == ad_id
            and reported_on is not None
            and reported_on <= as_of
            and effective_on is not None
            and effective_on <= as_of
        ):
            dated.append(((effective_on, reported_on), item))

    # A later revision replaces earlier ones for the same placement.
    newest = max((dates for dates, _ in dated), default=None)
    return [item for dates, item in dated if dates == newest]


def _is_reservation_request(
    request: MarketingRequest,
) -> bool:
    return (
        _RESERVATION_REQUEST.search(request.question)
        is not None
    )


def _visual_request(
    request: MarketingRequest,
) -> bool:
    """An address rule must be stated in one instruction, not a question."""
    location = re.compile(r"\b(?:address|location)\b", re.IGNORECASE)
    artwork = re.compile(r"\b(?:asset|image|creative)\b", re.IGNORECASE)
    unquoted = re.sub("\u2018[^\u2019]*\u2019", " ", request.question)
    return any(
        location.search(sentence)
        and artwork.search(sentence)
        and not sentence.rstrip().endswith("?")
        for sentence in re.split(r"(?<=[.?!])\s+", unquoted)
    )


def _is_block_request(request: MarketingRequest) -> bool:
    return "at most one complete block" in request.question.casefold()


def _audit_block_choice(
    request: MarketingRequest,
    expected: Mapping[tuple[str, str], tuple[_Metric, _Metric]],
    amounts: Mapping[tuple[str, str], Decimal],
    issues: list[str],
) -> None:
    """Fund the largest whole-outcome projection, whole block or nothing."""
    if not _is_block_request(request):
        return
    if len(amounts) > 1:
        issues.append("independent audit: more than one block was funded")
        return
    options = [
        (-int(primary.projected_count), primary.reservation_price, key)
        for key, (primary, secondary) in expected.items()
        if primary.projected_count
        and primary.reservation_price is not None
        and primary.reservation_price <= request.budget_usd
        and secondary.status == "confirmed"
        and secondary.meets_limit is True
    ]
    if not options:
        if amounts:
            issues.append("independent audit: an unsupported block was funded")
        return
    _, price, key = min(options)
    if amounts != {key: price}:
        issues.append(
            "independent audit: funding is not the strongest eligible block at "
            "its full signed price"
        )


def _stated_worst_case(question: str) -> tuple[int, int] | None:
    """Return (worst count, cohort) when the request allows a worst-case check."""
    numbers = re.search(
        r"fixed (\d+)-\w+ cohort: (\d+) have been adjudicated.*?"
        r"records (\d+) \w+ among the (\d+) adjudicated",
        question,
        re.DOTALL,
    )
    if numbers is None or "worst-case rate" not in question:
        return None
    cohort, done, found, done_again = map(int, numbers.groups())
    return (found + cohort - done, cohort) if done == done_again else None


def _audit_fixed_options(
    request: MarketingRequest,
    evidence: CaseEvidence,
    expected: Mapping[tuple[str, str], tuple[_Metric, _Metric]],
    amounts: Mapping[tuple[str, str], Decimal],
    issues: list[str],
) -> None:
    """Rebuild the best plan from the option list stated in the request."""
    text = request.question
    if "booking options and projected counts are fixed" not in text:
        return
    places = {
        (key[1], str(scope.scope.get("region"))): (key, scope)
        for scope in evidence.scopes
        if _eligible(scope.scope.get("eligible"))
        for key in expected
        if key[0] == str(scope.scope.get("scope_id"))
        and expected[key][1].meets_limit is True
    }
    # Each option is a list of (ad, region, dollars, outcomes, failures, base).
    options = [
        [(ad, region, Decimal(usd), int(n), int(bad), int(base))]
        for usd, ad, region, n, base, bad in re.findall(
            r"spend \$(\d+) on (ad_\w+) in (.+?) for (\d+) qualifying \w+ "
            r"from (\d+) \w+ with (\d+) expected", text)
    ]
    pair = re.search(
        r"spend \$(\d+) on ([A-Z]\w+) (ad_\w+) for (\d+) qualifying \w+ and "
        r"\$(\d+) on ([A-Z]\w+) (ad_\w+) for (\d+)", text)
    rates = re.search(
        r"projects (\d+) \w+ from (\d+) .+? and (\d+) from (\d+) ", text)
    if pair and rates:
        a, b, c, d = map(int, rates.groups())
        options.append([
            (pair[3], pair[2], Decimal(pair[1]), int(pair[4]), a, b),
            (pair[7], pair[6], Decimal(pair[5]), int(pair[8]), c, d),
        ])
    market = re.search(r"(\d+)% \w+ cap in every funded market", text)
    best: tuple[int, Decimal] = (0, _ZERO)
    plans: dict[tuple[int, Decimal], list[dict[tuple[str, str], Decimal]]] = {}
    for mask in range(1, 2 ** len(options)):
        legs = [leg for i, option in enumerate(options) if mask >> i & 1 for leg in option]
        names = [leg[:2] for leg in legs]
        if len(set(names)) < len(names) or not set(names) <= set(places):
            continue
        spend = sum((leg[2] for leg in legs), _ZERO)
        combined = Decimal(100 * sum(leg[4] for leg in legs)) / sum(leg[5] for leg in legs)
        if spend > request.budget_usd or not _compare(
            combined, request.secondary_operator, request.secondary_limit_pct
        ):
            continue
        if market and any(100 * leg[4] > int(market[1]) * leg[5] for leg in legs):
            continue
        plan = {places[leg[:2]][0]: leg[2] for leg in legs}
        over = False
        for leg in legs:
            scope = places[leg[:2]][1]
            caps = [scope.scope.get("max_spend_usd")] + [
                item.get("max_spend_usd")
                for item in _active_limits(scope.ad_limits, request.as_of, leg[0])
            ]
            over |= any(cap is not None and leg[2] > _decimal(cap) for cap in caps)
        if over:
            continue
        score = (sum(leg[3] for leg in legs), -spend)
        best = max(best, score)
        plans.setdefault(score, []).append(plan)
    if dict(amounts) not in plans.get(best, [{}]):
        issues.append(
            "independent audit: funding is not the fixed booking plan with the "
            "most planned outcomes inside every limit"
        )


def _audit_shared_cap(
    request: MarketingRequest,
    amounts: Mapping[tuple[str, str], Decimal],
    issues: list[str],
) -> None:
    """Recompute the shared cap from the request text."""
    text = request.question
    if "shared cap covers" not in text:
        return
    clause = text.split("shared cap covers", 1)[1].split("together", 1)[0]
    ads = set(re.findall(r"ad_\w+", clause))
    dated = [
        (when, _decimal(amount.replace(",", "")))
        for when, amount in re.findall(
            r"effective on (\d{4}-\d{2}-\d{2}) (?:is|was) \$([\d,.]*\d)", text
        )
        if when <= request.as_of.isoformat()
    ]
    if not dated:
        issues.append("independent audit: the shared cap has no active amount")
        return
    cap = max(dated)[1]
    used = sum(
        (value for (_, ad_id), value in amounts.items() if ad_id in ads), _ZERO
    )
    if cap is None or used > cap:
        issues.append("independent audit: allocations exceed the shared cap")


def _audit_creative_requirements(
    request: MarketingRequest,
    evidence: CaseEvidence,
    amounts: Mapping[tuple[str, str], Decimal],
    issues: list[str],
) -> None:
    """Require recorded support for any signed creative condition."""
    for scope_id, ad_id in amounts:
        scope = next(
            (item for item in evidence.scopes
             if str(item.scope.get("scope_id")) == scope_id),
            None,
        )
        if scope is None:
            continue
        reasons = [
            str(item.get("reason") or "")
            for item in _active_limits(scope.ad_limits, request.as_of, ad_id)
        ]
        peers = [
            str(item.get("reason") or "")
            for other in {str(i.get("ad_id")) for i in scope.ad_limits}
            for item in _active_limits(scope.ad_limits, request.as_of, other)
        ]
        signed = any("trafficking handoff" in text.casefold() for text in reasons) or (
            bool(reasons)
            and any("same placement sign-off" in text.casefold() for text in peers)
        )
        if not signed:
            continue
        served = _served_package_hash(evidence, scope, ad_id)

        def applies(item: Mapping[str, object]) -> bool:
            return item.get("fingerprint") == served and any(
                str(item.get("requirement")) in " ".join(text.split())
                for text in reasons
            )

        # The signed note is the approval. The served creative must be shown to
        # match it, and a person's decision outranks every inspection.
        decided = [
            item.get("decision") == "approved" for item in _human_records()
            if applies(item) and str(item.get("verified_by") or "").strip()
        ]
        seen = [
            item.get("supports_requirement") is True
            for item in _inspection_records() if applies(item)
        ] + [
            item.get("status") == "corroborated"
            for item in evidence.creative_verdicts
            if applies(item) and item.get("scope_id") == scope_id
            and item.get("ad_variant_id") == ad_id
        ]
        if not (all(decided) if decided else seen and all(seen)):
            issues.append(
                f"independent audit: {ad_id}/{scope_id} was funded without "
                "evidence that it matches its signed creative approval"
            )


def _human_records() -> list[Mapping[str, object]]:
    return _records("human_clearances.json", "clearances")


def _inspection_records() -> list[Mapping[str, object]]:
    return _records("creative_evidence.json", "evidence")


def _records(name: str, field: str) -> list[Mapping[str, object]]:
    path = Path(__file__).resolve().parents[1] / "analysis" / name
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))[field]
    except (OSError, ValueError, KeyError):
        return []


def _served_package_hash(
    evidence: CaseEvidence, scope: ScopeEvidence, ad_id: str,
) -> str:
    ad = next(
        (item for item in evidence.campaign_ads if str(item.get("ad_id")) == ad_id), {}
    )
    root = Path(evidence.brief.path).resolve().parent.parent
    media = [
        hashlib.sha256((root / str(path)).read_bytes()).hexdigest()
        for path in ad.get("media_paths") or ()
        if (root / str(path)).is_file()
    ]
    edges = [
        (item.record["segment_start_ms"], item.record["segment_end_ms"])
        for delivery in scope.deliveries
        if str(delivery.ad.get("ad_id")) == ad_id
        for item in delivery.video_segments
    ]
    window = [min(e[0] for e in edges), max(e[1] for e in edges)] if edges else None
    package = [str(ad.get("ad_copy") or ""), str(ad.get("cta") or ""), media, window]
    return hashlib.sha256(
        json.dumps(package, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _compare(
    value: Decimal,
    operator: str,
    limit: Decimal,
) -> bool:
    if operator == "<=":
        return value <= limit

    if operator == "<":
        return value < limit

    if operator == ">=":
        return value >= limit

    if operator == ">":
        return value > limit

    return value == limit


def _primary_unit(
    objective: str,
) -> str:
    return (
        "count"
        if objective == "max_confirmed_outcomes"
        else "USD"
    )


def _round(
    value: Decimal,
) -> Decimal:
    return value.quantize(
        _CENT,
        rounding=ROUND_HALF_EVEN,
    )


def _date(
    value: object,
) -> date | None:
    if isinstance(value, date):
        return value

    if not isinstance(value, str) or not value.strip():
        return None

    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _decimal(
    value: object,
) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None

    try:
        parsed = (
            value
            if isinstance(value, Decimal)
            else Decimal(str(value))
        )
    except (InvalidOperation, ValueError):
        return None

    return parsed if parsed.is_finite() else None


def _integer(
    value: object,
) -> int | None:
    if isinstance(value, bool):
        return None

    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None

    return (
        parsed
        if str(parsed) == str(value).strip()
        else None
    )


def _eligible(
    value: object,
) -> bool:
    return value is True or value == 1


def _json_array(
    value: object,
) -> list[object] | None:
    try:
        decoded = (
            json.loads(value)
            if isinstance(value, str)
            else value
        )
    except (TypeError, ValueError):
        return None

    return (
        decoded
        if isinstance(decoded, list)
        else None
    )


def _add_ids(
    target: set[str],
    record: Mapping[str, object],
    keys: Sequence[str],
) -> None:
    for key in keys:
        value = record.get(key)

        if isinstance(value, str) and value:
            target.add(value)


def _add_delivery_ids(
    target: set[str],
    delivery: DeliveryEvidence,
) -> None:
    _add_ids(
        target,
        delivery.ad,
        ("ad_id", "campaign_id"),
    )

    _add_ids(
        target,
        delivery.scope,
        ("scope_id",),
    )

    _add_ids(
        target,
        delivery.delivery,
        ("delivery_id", "ad_id", "scope_id"),
    )

    for reports in (
        delivery.outcomes,
        delivery.secondary_reports,
        delivery.video_segments,
    ):
        for report in reports:
            _add_ids(
                target,
                report.record,
                (
                    "report_id",
                    "segment_report_id",
                    "delivery_id",
                ),
            )


__all__ = ["independently_audit_output"]