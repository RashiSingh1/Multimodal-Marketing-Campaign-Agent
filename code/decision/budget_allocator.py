"""Deterministic budget caps for campaign placement proposals."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN
from itertools import combinations
from typing import Sequence

from analysis.metrics import MetricAnalysis, PlacementMetrics, calculate_metrics
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from data.request_terms import (
    FixedOption,
    OptionLeg,
    fixed_options,
    per_market_limit_pct,
)
from decision.constraints import (
    PlacementConstraint,
    assess_placement_constraints,
)


CENT = Decimal("0.01")
ZERO = Decimal(0)


class AllocationError(ValueError):
    """Raised when proposed allocations cannot be interpreted safely."""


@dataclass(frozen=True)
class AllocationProposal:
    """Proposed amount and placement, in priority order.

    ``proposed_outcome_units`` is an independent caller-supplied count used only
    to check a finite fulfillment capacity. It is not derived from spend or
    treated as a forecast or confirmed result.
    """

    ad_variant_id: str
    scope_id: str
    amount_usd: Decimal
    proposed_outcome_units: int | None = None


@dataclass(frozen=True)
class Allocation:
    """A positive, capped USD allocation for one ad and request scope."""

    ad_variant_id: str
    scope_id: str
    allocation_usd: Decimal
    source_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "ad_variant_id": self.ad_variant_id,
            "scope": {"scope_id": self.scope_id},
            "allocation_usd": float(self.allocation_usd),
        }


@dataclass(frozen=True)
class AllocationDecision:
    """Audit record for one proposal, including rejected or capped amounts."""

    proposal: AllocationProposal
    requested_usd: Decimal
    allocated_usd: Decimal
    status: str
    reasons: tuple[str, ...]
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class BudgetAllocation:
    """Allocations, residual budget, metrics, and per-proposal audit decisions."""

    total_budget_usd: Decimal
    allocated_budget_usd: Decimal
    unallocated_budget_usd: Decimal
    allocations: tuple[Allocation, ...]
    decisions: tuple[AllocationDecision, ...]
    constraints: dict[tuple[str, str], PlacementConstraint]
    metrics: MetricAnalysis

    def allocations_json(self) -> list[dict[str, object]]:
        """Return the exact placement shape used in ``allocations_json``."""
        return [allocation.to_dict() for allocation in self.allocations]


def allocate_budget(
    request: MarketingRequest,
    evidence: CaseEvidence,
    proposals: Sequence[AllocationProposal] | None = None,
) -> BudgetAllocation:
    """Generate or validate proposals and cap them against available evidence.

    When proposals are omitted, fundable placements are ranked by the request's
    primary objective and stable IDs, then proposed up to their recorded spend
    caps. Placements that fail existing constraints remain in the audit trail
    as rejected proposals. Explicit proposal order remains the caller's
    priority. Funding requires confirmed primary and secondary metrics and a
    passing secondary limit. Spend is capped by the request budget, scope cap,
    and matching active ad-limit caps. Unsupported spend remains unallocated.
    Explicit proposals against a finite fulfillment capacity must state their
    unit count. Automatic proposals estimate it from the placement's confirmed
    outcomes per dollar and shrink to fit.
    """
    budget = _money(request.budget_usd, "request budget")
    if budget < ZERO:
        raise AllocationError("Request budget must not be negative")

    metrics = calculate_metrics(request, evidence)
    constraints = assess_placement_constraints(request, evidence, metrics)
    if proposals is None:
        proposals = (
            _reservation_proposals(request, metrics, constraints, budget)
            if request.uses_single_booking
            else _fixed_option_proposals(request, metrics, constraints, budget)
            if fixed_options(request.question)
            else _automatic_proposals(request, metrics, constraints, budget)
        )
    normalized = _validate_proposals(proposals, constraints)
    if request.uses_single_booking:
        if len(normalized) > 1:
            raise AllocationError(
                "Reservation and block requests permit at most one booking"
            )
        for proposal, amount in normalized:
            placement = next(
                (
                    item for item in metrics.placements
                    if item.scope_id == proposal.scope_id
                    and item.ad_variant_id == proposal.ad_variant_id
                ),
                None,
            )
            if (
                placement is None
                or placement.reservation_price_usd is None
                or amount != placement.reservation_price_usd
            ):
                raise AllocationError(
                    "Reservation proposal must use the full signed reservation price"
                )
    allocated_by_scope: dict[str, Decimal] = {}
    shared_cap = request.shared_spend_cap
    shared_remaining = None if shared_cap is None else shared_cap.max_spend_usd
    allocated_total = ZERO
    allocations: list[Allocation] = []
    decisions: list[AllocationDecision] = []

    for proposal, requested in normalized:
        key = (proposal.scope_id, proposal.ad_variant_id)
        constraint = constraints[key]
        reasons = list(constraint.reasons)
        allocated = ZERO
        capacity_eligible = True
        if requested > ZERO and constraint.remaining_capacity is not None:
            proposed_units = proposal.proposed_outcome_units
            if proposed_units is None:
                capacity_eligible = False
                reasons.append("capacity_demand_unspecified")
            elif proposed_units == 0:
                capacity_eligible = False
                reasons.append("zero_proposed_outcome_units")
            elif (
                proposed_units > constraint.remaining_capacity
            ): 
                capacity_eligible = False
                reasons.append("remaining_capacity_exceeded")

        if constraint.fundable and capacity_eligible and requested > ZERO:
            scope_cap = _scope_cap(evidence, proposal.scope_id)
            scope_remaining = None if scope_cap is None else max(
                ZERO,
                scope_cap - allocated_by_scope.get(proposal.scope_id, ZERO),
            )
            placement_cap = constraint.max_allocation_usd
            placement_remaining = (
                None
                if placement_cap is None
                else max(ZERO, placement_cap)
            )
            total_remaining = max(ZERO, budget - allocated_total)
            caps = [requested, total_remaining]
            if scope_remaining is not None:
                caps.append(scope_remaining)
            if placement_remaining is not None:
                caps.append(placement_remaining)
            shared = (
                shared_cap is not None
                and proposal.ad_variant_id in shared_cap.ad_ids
            )
            if shared:
                caps.append(shared_remaining)
            allocated = _floor_cent(min(caps))
            if allocated == ZERO:
                if total_remaining == ZERO:
                    reasons.append("request_budget_exhausted")
                elif min(caps) < CENT:
                    reasons.append("below_minimum_currency_unit")
                else:
                    reasons.append("spend_cap_exhausted")
            else:
                if allocated < requested:
                    reasons.append("proposal_capped")
                allocation = Allocation(
                    ad_variant_id=proposal.ad_variant_id,
                    scope_id=proposal.scope_id,
                    allocation_usd=allocated,
                    source_ids=constraint.source_ids,
                )
                allocations.append(allocation)
                allocated_total += allocated
                if shared:
                    shared_remaining -= allocated
                allocated_by_scope[proposal.scope_id] = (
                    allocated_by_scope.get(proposal.scope_id, ZERO) + allocated
                )
        elif requested == ZERO:
            reasons.append("zero_proposal")

        status = (
            "allocated"
            if allocated == requested and allocated > ZERO
            else "capped"
            if allocated > ZERO
            else "rejected"
        )
        decisions.append(
            AllocationDecision(
                proposal=proposal,
                requested_usd=requested,
                allocated_usd=allocated,
                status=status,
                reasons=tuple(dict.fromkeys(reasons)),
                source_ids=constraint.source_ids,
            )
        )

    return BudgetAllocation(
        total_budget_usd=budget,
        allocated_budget_usd=allocated_total,
        unallocated_budget_usd=budget - allocated_total,
        allocations=tuple(allocations),
        decisions=tuple(decisions),
        constraints=constraints,
        metrics=metrics,
    )


def _automatic_proposals(
    request: MarketingRequest,
    metrics: MetricAnalysis,
    constraints: dict[tuple[str, str], PlacementConstraint],
    budget: Decimal,
) -> tuple[AllocationProposal, ...]:
    """Rank measured placements and propose at most their recorded spend caps."""
    placements = sorted(
        metrics.placements,
        key=lambda placement: _placement_rank(
            request,
            placement,
            constraints[(placement.scope_id, placement.ad_variant_id)],
        ),
    )
    proposals = []
    for placement in placements:
        constraint = constraints[(placement.scope_id, placement.ad_variant_id)]
        amount = (
            budget
            if constraint.max_allocation_usd is None
            else min(budget, constraint.max_allocation_usd)
        )
        amount, units = _fit_fulfillment_capacity(placement, constraint, amount)
        proposals.append(
            AllocationProposal(
                ad_variant_id=placement.ad_variant_id,
                scope_id=placement.scope_id,
                amount_usd=amount,
                proposed_outcome_units=units,
            )
        )
    return tuple(proposals)


def _fit_fulfillment_capacity(
    placement: PlacementMetrics,
    constraint: PlacementConstraint,
    amount: Decimal,
) -> tuple[Decimal, int | None]:
    """Bound a proposal by finite fulfillment capacity.

    Demand is estimated at the placement's own confirmed outcomes per dollar
    and rounded up, so the planned units never exceed the remaining capacity.
    The estimate only limits spend; it is not reported as a forecast.
    """
    capacity = constraint.remaining_capacity
    outcomes = placement.outcome_count
    spend = placement.measured_spend_usd
    if (
        capacity is None
        or capacity <= 0
        or not constraint.fundable
        or not outcomes
        or spend <= ZERO
    ):
        return amount, None
    rate = Decimal(outcomes) / spend
    units = int((amount * rate).to_integral_value(rounding=ROUND_CEILING))
    if units > capacity:
        amount = _floor_cent(Decimal(capacity) / rate)
        units = capacity
    return amount, units


def _reservation_proposals(
    request: MarketingRequest,
    metrics: MetricAnalysis,
    constraints: dict[tuple[str, str], PlacementConstraint],
    budget: Decimal,
) -> tuple[AllocationProposal, ...]:
    candidates = []
    for placement in metrics.placements:
        constraint = constraints[(placement.scope_id, placement.ad_variant_id)]
        price = placement.reservation_price_usd
        value = placement.primary.value
        if (
            not constraint.fundable
            or placement.primary.status != "projected"
            or value is None
            or value <= ZERO
            or price is None
            or price > budget
            or (
                constraint.max_allocation_usd is not None
                and constraint.max_allocation_usd < price
            )
        ):
            continue
        candidates.append((placement, price, value))

    if not candidates:
        return ()

    placement, price, _ = min(
        candidates,
        key=lambda item: (
            -_money(item[2], "projected booking value"),
            item[1],
            item[0].scope_id,
            item[0].ad_variant_id,
        ),
    )
    return (
        AllocationProposal(
            ad_variant_id=placement.ad_variant_id,
            scope_id=placement.scope_id,
            amount_usd=price,
        ),
    )


def _fixed_option_proposals(
    request: MarketingRequest,
    metrics: MetricAnalysis,
    constraints: dict[tuple[str, str], PlacementConstraint],
    budget: Decimal,
) -> tuple[AllocationProposal, ...]:
    """Book the options with the most planned outcomes that pass every limit."""
    plan = best_option_plan(request, metrics, constraints, budget)
    return tuple(
        AllocationProposal(ad_variant_id=leg.ad_id, scope_id=scope_id,
                           amount_usd=leg.spend_usd)
        for _, leg, scope_id in plan
    )


def best_option_plan(
    request: MarketingRequest,
    metrics: MetricAnalysis,
    constraints: dict[tuple[str, str], PlacementConstraint],
    budget: Decimal,
) -> tuple[tuple[FixedOption, OptionLeg, str], ...]:
    """Try every set of options that do not share a market and ad."""
    options = fixed_options(request.question)
    market_limit = per_market_limit_pct(request.question)
    placements = {
        (item.ad_variant_id, str(item.scope.get("region"))): item.scope_id
        for item in metrics.placements
        if constraints[(item.scope_id, item.ad_variant_id)].fundable
    }

    def passes(events: int, reviewed: int, limit: Decimal) -> bool:
        rate = Decimal(100 * events) / reviewed
        return rate <= limit if request.secondary_operator == "<=" else rate >= limit

    best: tuple[tuple[int, Decimal], tuple] | None = None
    for size in range(1, len(options) + 1):
        for chosen in combinations(options, size):
            legs = [(option, leg) for option in chosen for leg in option.legs]
            keys = [(leg.ad_id, leg.region) for _, leg in legs]
            if len(set(keys)) != len(keys) or any(key not in placements for key in keys):
                continue
            spend = sum((leg.spend_usd for _, leg in legs), ZERO)
            if spend > budget:
                continue
            capped = False
            by_scope: dict[str, Decimal] = {}
            for (_, leg), key in zip(legs, keys):
                scope_id = placements[key]
                cap = constraints[(scope_id, leg.ad_id)].max_allocation_usd
                by_scope[scope_id] = by_scope.get(scope_id, ZERO) + leg.spend_usd
                capped |= cap is not None and by_scope[scope_id] > cap
            if capped or not passes(
                sum(leg.limited_events for _, leg in legs),
                sum(leg.reviewed for _, leg in legs),
                request.secondary_limit_pct,
            ):
                continue
            if market_limit is not None and not all(
                passes(leg.limited_events, leg.reviewed, market_limit) for _, leg in legs
            ):
                continue
            score = (-sum(leg.outcomes for _, leg in legs), spend)
            if best is None or score < best[0]:
                best = (
                    score,
                    tuple((option, leg, placements[key])
                          for (option, leg), key in zip(legs, keys)),
                )
    return () if best is None else best[1]


def _placement_rank(
    request: MarketingRequest,
    placement: PlacementMetrics,
    constraint: PlacementConstraint,
) -> tuple[object, ...]:
    eligible_rank = 0 if constraint.fundable else 1
    value = placement.primary.value
    if not constraint.fundable or value is None:
        objective_rank: Decimal | int = 0
    elif request.objective == "cost_per_outcome":
        objective_rank = _money(value, "primary cost per outcome")
    elif request.objective == "max_confirmed_outcomes":
        objective_rank = -int(value)
    else:
        spend = placement.measured_spend_usd
        objective_rank = (
            Decimal("Infinity")
            if spend <= ZERO
            else -_money(value, "primary net value") / spend
        )
    return (
        eligible_rank,
        objective_rank,
        constraint.scope_id,
        constraint.ad_variant_id,
    )


def _validate_proposals(
    proposals: Sequence[AllocationProposal],
    constraints: dict[tuple[str, str], PlacementConstraint],
) -> list[tuple[AllocationProposal, Decimal]]:
    if isinstance(proposals, (str, bytes)) or not isinstance(proposals, Sequence):
        raise AllocationError("Proposals must be a sequence of AllocationProposal values")
    result: list[tuple[AllocationProposal, Decimal]] = []
    seen: set[tuple[str, str]] = set()
    for index, proposal in enumerate(proposals):
        if not isinstance(proposal, AllocationProposal):
            raise AllocationError(
                f"Proposal {index} must be an AllocationProposal"
            )
        ad_id = _required_identifier(proposal.ad_variant_id, "ad_variant_id", index)
        scope_id = _required_identifier(proposal.scope_id, "scope_id", index)
        key = (scope_id, ad_id)
        if key in seen:
            raise AllocationError(f"Duplicate allocation proposal for {key!r}")
        seen.add(key)
        if key not in constraints:
            raise AllocationError(
                f"Proposal references an unmeasured or ineligible placement: {key!r}"
            )
        result.append((proposal, _money(proposal.amount_usd, f"proposal {index} amount")))
        if result[-1][1] < ZERO:
            raise AllocationError(f"Proposal {index} amount must not be negative")
        proposed_units = proposal.proposed_outcome_units
        if proposed_units is not None and (
            isinstance(proposed_units, bool)
            or not isinstance(proposed_units, int)
            or proposed_units < 0
        ):
            raise AllocationError(
                f"Proposal {index} proposed_outcome_units must be a "
                "nonnegative integer or None"
            )
    return result


def _scope_cap(evidence: CaseEvidence, scope_id: str) -> Decimal | None:
    for scope in evidence.scopes:
        if str(scope.scope.get("scope_id", "")) == scope_id:
            value = scope.scope.get("max_spend_usd")
            return None if value is None or value == "" else _money(
                value,
                f"scope {scope_id} max_spend_usd",
            )
    raise AllocationError(f"Unknown scope {scope_id!r}")


def _money(value: object, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise AllocationError(f"Missing or invalid {field}")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AllocationError(f"Invalid {field}: {value!r}") from exc
    if not parsed.is_finite():
        raise AllocationError(f"Non-finite {field}: {value!r}")
    return parsed


def _floor_cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_DOWN)


def _required_identifier(value: object, field: str, index: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AllocationError(f"Proposal {index} has invalid {field}")
    return value.strip()


__all__ = [
    "best_option_plan",
    "Allocation",
    "AllocationDecision",
    "AllocationError",
    "AllocationProposal",
    "BudgetAllocation",
    "allocate_budget",
]