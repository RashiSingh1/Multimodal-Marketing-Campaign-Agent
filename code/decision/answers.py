"""Answer the client's actual question, in plain sentences.

Everything here explains a decision that is already final. It reads the same
metrics and records the allocator used, and it cannot change an amount.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Mapping, Sequence

from analysis.metrics import PlacementMetrics
from data.evidence_retriever import CaseEvidence, DeliveryEvidence, ReportEvidence
from data.request_loader import MarketingRequest
from data.request_terms import audit_bounds, fixed_options, per_market_limit_pct
from decision.budget_allocator import BudgetAllocation, best_option_plan

_BREAKDOWN = re.compile(r"\bwhich breakdown matters\b", re.I)
_DISAGREE = re.compile(r"\bfinal result disagree\b", re.I)
_REFERENCE = re.compile(r"\buse (delivery_\w+) as the reference\b", re.I)
_SINGLE_CREDIT = re.compile(
    r"\bcredits? (?:a single creative edit|one creative)\b", re.I
)
_APPLY_EDIT = re.compile(r"\bapply the proposed creative edit\b", re.I)
_AFFECT_TODAY = re.compile(r"\bshould affect today[’']s spend\b", re.I)
_USABLE_SPEND = re.compile(r"\badditional spend can we actually use\b", re.I)
_WINDOW = re.compile(
    r"\s*Reporting window (\d{4}-\d\d-\d\d) through (\d{4}-\d\d-\d\d)\.?"
)
_DIMENSIONS = (
    ("country", "country"), ("region", "region"), ("audience", "audience"),
    ("platform", "platform"), ("channel", "placement"), ("device", "device"),
    ("os", "operating system"), ("language", "language"),
    ("age_band", "age band"),
)
_BLOCKED = (
    ("scope_ineligible", "its audience is not eligible"),
    ("zero_spend_cap", "its spend cap is zero"),
    ("no_remaining_capacity", "it has no fulfillment capacity left"),
    ("creative_production_rule_unmet", "it does not meet the production rule"),
    ("creative_requirement_not_met", "it does not meet the creative requirement"),
    ("creative_requirement_awaiting_human_clearance",
     "it awaits a person's creative clearance"),
    ("primary_not_confirmed", "its outcomes are not final"),
    ("secondary_not_confirmed", "its limit check is not final"),
    ("separate_zero_check_not_met", "it fails the separate zero-event check"),
    ("worst_case_limit_not_met", "its worst case is over the limit"),
    ("minimum_confirmed_outcomes_not_met", "it is below the outcome minimum"),
)

Sources = list[tuple[str, str]]


@dataclass(frozen=True)
class Answer:
    sentences: tuple[str, ...]
    sources: tuple[tuple[str, str], ...]


def answer_question(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    comparisons: Sequence[Mapping[str, object]] = (),
) -> Answer:
    """Return the direct answer to the request, with the records it rests on."""
    sentences: list[str] = []
    sources: Sources = []
    question = request.question

    reference = _REFERENCE.search(question)
    if reference is not None:
        sentences += _benchmark(request, evidence, reference.group(1), sources)
    if _DISAGREE.search(question):
        sentences += _funnel_gap(request, evidence, allocation, sources)
    if _APPLY_EDIT.search(question):
        sentences += _apply_edit(request, allocation, comparisons)
    elif _SINGLE_CREDIT.search(question):
        sentences += _edit_credit(evidence, allocation, comparisons)
    if _AFFECT_TODAY.search(question):
        sentences.append(
            "The proposed comparison should not affect today's spend, because it "
            "has not run."
        )

    if fixed_options(question):
        sentences += _booking_options(request, allocation)
    else:
        sentences += _funded_results(request, allocation)
        sentences += _alternatives(request, allocation)
    if not _funded(allocation):
        sentences += _why_nothing(request, allocation)
    sentences += _worst_case(request, allocation)
    sentences += _arm_results(allocation)

    if request.minimum_confirmed_outcomes is not None:
        sentences += _minimum(request, allocation)
    if _BREAKDOWN.search(question):
        sentences += _breakdown(request, allocation)
    if _USABLE_SPEND.search(question):
        sentences += _usable_spend(evidence, allocation)

    return Answer(tuple(dict.fromkeys(sentences)), tuple(sources))


# Results ---------------------------------------------------------------------
def _funded_results(request, allocation) -> list[str]:
    """State the primary result behind each funded placement."""
    result = []
    for item in _funded(allocation):
        text = _result(request, item, full=not result)
        if text:
            result.append(f"{_name(item)} {text}.")
    return result


def _result(request, item: PlacementMetrics, full: bool = False) -> str | None:
    if item.primary.status != "confirmed" or item.outcome_count is None:
        return None
    outcomes = f"{item.outcome_count} from {_money(item.measured_spend_usd)}"
    if request.objective == "cost_per_outcome" and item.primary.value is not None:
        return (
            f"cost {_money(item.primary.value)} "
            + (f"per {_words(request.success_event)} " if full else "each ")
            + f"({outcomes})"
        )
    if request.objective == "net_value" and item.primary.value is not None:
        return f"returned {_money(item.primary.value)} net ({outcomes})"
    return (
        f"produced {item.outcome_count} qualifying outcomes from "
        f"{_money(item.measured_spend_usd)}"
    )


def _why_nothing(request, allocation) -> list[str]:
    """Give the figure that stopped each ad in an eligible audience."""
    result = []
    for item in allocation.metrics.placements:
        if not _eligible(allocation, item):
            continue
        rate, value = item.secondary.value, item.primary.value
        if request.objective == "net_value" and value is not None and value <= 0:
            result.append(
                f"{_name(item)} would return {_money(value)} net, "
                "so it does not pay back its spend."
            )
        elif item.secondary.meets_limit is False and rate is not None:
            result.append(
                f"{_name(item)} is at {_number(rate)}% "
                f"{_words(request.secondary_metric)}, against the required "
                f"{request.secondary_operator} {_number(request.secondary_limit_pct)}%."
            )
    return result[:3]


def _alternatives(request, allocation) -> list[str]:
    """Say why the closest other ad in an eligible audience was not chosen."""
    funded = {_key(item) for item in _funded(allocation)}
    if not funded:
        return []
    result = []
    for item in allocation.metrics.placements:
        constraint = allocation.constraints.get((item.scope_id, item.ad_variant_id))
        if (
            _key(item) in funded
            or constraint is None
            or not constraint.eligible
            or item.secondary.meets_limit is False
        ):
            continue
        blocked = [text for key, text in _BLOCKED if key in constraint.reasons]
        text = _result(request, item)
        if blocked:
            result.append(
                f"{_name(item)} was not funded: {blocked[0]}"
                + (f". It {text}." if text else ".")
            )
        elif text:
            result.append(f"{_name(item)} also passed the limit and {text}.")
    return result[:2]


def _minimum(request, allocation) -> list[str]:
    minimum = request.minimum_confirmed_outcomes
    parts = [
        f"{item.ad_variant_id} has {item.outcome_count}"
        for item in allocation.metrics.placements
        if item.outcome_count is not None
        and _eligible(allocation, item)
        and item.primary.status == "confirmed"
    ]
    return [
        f"The minimum is {minimum} confirmed outcomes: {', '.join(parts)}."
    ] if parts else []


def _breakdown(request, allocation) -> list[str]:
    """Name the delivery dimensions that separate the usable result."""
    items = [
        item for item in allocation.metrics.placements
        if item.primary.status == "confirmed" and item.outcome_count is not None
    ]
    names = [
        label for field, label in _DIMENSIONS
        if len({str(item.scope.get(field)) for item in items}) > 1
    ]
    if len(items) < 2 or not names:
        return []
    excluded = [
        f"{item.ad_variant_id} in {_place(item, detail=True)} {text}"
        for item in items
        if not _eligible(allocation, item)
        and (text := _result(request, item)) is not None
    ]
    sentence = (
        f"The breakdown that matters is {_join(names)}, because eligibility and "
        "results differ by audience scope"
    )
    if excluded:
        sentence += f". Ineligible scopes do not count: {'; '.join(excluded[:2])}"
    return [sentence + "."]


def _usable_spend(evidence, allocation) -> list[str]:
    """Quote the binding cap for each eligible placement."""
    parts = []
    for item in allocation.metrics.placements:
        constraint = allocation.constraints.get((item.scope_id, item.ad_variant_id))
        if constraint is None or not constraint.eligible:
            continue
        if constraint.max_allocation_usd is not None:
            parts.append(
                f"{_name(item)} can take {_money(constraint.max_allocation_usd)}"
            )
    return [f"Under the caps in force today, {_join(parts)}."] if parts else []


def _booking_options(request, allocation) -> list[str]:
    """State the fixed options booked, with their planned counts."""
    plan = best_option_plan(
        request, allocation.metrics, allocation.constraints, request.budget_usd,
    )
    options = fixed_options(request.question)
    if not plan:
        return ["No fixed booking option stays inside every limit."]
    names = list(dict.fromkeys(option.name for option, _, _ in plan))
    legs = [leg for _, leg, _ in plan]
    bad, base = sum(x.limited_events for x in legs), sum(x.reviewed for x in legs)
    sentences = [
        f"Book {_join(names)}: {sum(x.outcomes for x in legs)} planned qualifying "
        f"outcomes for {_money(sum(x.spend_usd for x in legs))}, with a combined "
        f"projected rate of {bad}/{base} ({_number(Decimal(100 * bad) / base)}%)."
    ]
    market = per_market_limit_pct(request.question)
    for option in options:
        if option.name in names:
            continue
        over = [
            leg for leg in option.legs
            if market is not None
            and Decimal(100 * leg.limited_events) / leg.reviewed > market
        ]
        sentences.append(
            f"{option.name} is out: {over[0].region} would be at "
            f"{over[0].limited_events}/{over[0].reviewed}, over the "
            f"{_number(market)}% market cap."
            if over else
            f"{option.name} alone plans {option.outcomes} for "
            f"{_money(option.spend_usd)}."
        )
    return sentences


def _worst_case(request, allocation) -> list[str]:
    """Report the bounds of a cohort whose last results are still open."""
    bounds = audit_bounds(request.question)
    if bounds is None:
        return []
    for item in allocation.metrics.placements:
        if item.secondary.worst_case_pct is None:
            continue
        limit = request.secondary_limit_pct
        room = int(limit * bounds.cohort / 100) - bounds.recorded
        passes = bounds.worst_pct <= limit
        return [
            f"{item.ad_variant_id}'s {_words(request.secondary_metric)} is between "
            f"{_number(bounds.best_pct)}% and {_number(bounds.worst_pct)}%, with "
            f"{bounds.unresolved} of {bounds.cohort} results open. The worst case "
            f"{'meets' if passes else 'breaks'} the {_number(limit)}% limit.",
            f"It can take at most {max(room, 0)} more. "
            + (
                "A corrected audit with more failures would change the decision."
                if passes else
                f"It would qualify if no more than {max(room, 0)} of the open "
                "results fail."
            ),
        ]
    return []


def _arm_results(allocation) -> list[str]:
    """Give both arms of each completed test in one line."""
    sentences = []
    for comparison in allocation.metrics.comparisons:
        if not comparison.completed:
            continue
        arms = []
        for arm in comparison.arms:
            if arm.primary.value is None or arm.secondary.value is None:
                break
            first = (
                _money(arm.primary.value) if "usd" in arm.primary.unit.casefold()
                else _number(arm.primary.value)
            )
            arms.append(
                f"{arm.arm_id} {first} at {_number(arm.secondary.value)}% "
                f"({'passes' if arm.secondary.meets_limit else 'fails'})"
            )
        else:
            sentences.append(
                f"In {comparison.comparison_id}, {_words(comparison.arms[0].primary.name)} "
                f"and {_words(comparison.arms[0].secondary.name)} were: "
                f"{'; '.join(arms)}."
            )
    return sentences


# Funnel ----------------------------------------------------------------------
def _funnel_gap(request, evidence, allocation, sources: Sources) -> list[str]:
    """Explain why an early count and the qualifying count differ."""
    parts, reason = [], None
    funded = {_key(item) for item in _funded(allocation)}
    for item in allocation.metrics.placements:
        if not _eligible(allocation, item) or item.outcome_count is None:
            continue
        delivery = _delivery(evidence, item.delivery_ids)
        if delivery is None:
            continue
        early = [
            r for r in delivery.outcomes
            if r.record.get("stage") == "funnel"
            and r.record.get("count") is not None
            and r.record.get("event") != "outbound_click"
        ]
        if not early:
            continue
        first = early[0].record
        text = (
            f"{item.ad_variant_id} recorded {first['count']} "
            f"{_words(first['event'])} events but {item.outcome_count} final outcomes"
        )
        sources.append((
            str(first["report_id"]),
            f"{first['count']} {_words(first['event'])} events, an earlier funnel "
            "step than the qualifying outcome.",
        ))
        history = _snapshots(delivery, request.success_event)
        if len(history) > 1 and history[0].record.get("count") is not None:
            old, new = history[0].record, history[-1].record
            if old["count"] != new.get("count"):
                text += f" (a first snapshot of {old['count']} was replaced)"
                sources.append((
                    str(old["report_id"]),
                    f"Superseded snapshot of {old['count']}; not used.",
                ))
                definition = str(new.get("measurement_definition") or "")
                found = re.search(r"Exclusions include ([^.]+)", definition)
                if found:
                    reason = found.group(1)
        parts.append((_key(item) not in funded, text))
    if not parts:
        return []
    parts.sort(key=lambda part: part[0])
    sentence = (
        "The numbers disagree because they count different steps: "
        + "; ".join(text for _, text in parts[:2]) + "."
    )
    return [sentence] + (
        [f"The signed review excludes cases such as {reason}."] if reason else []
    )


# Benchmark -------------------------------------------------------------------
def _benchmark(request, evidence, delivery_id: str, sources: Sources) -> list[str]:
    """Compare a reference delivery with the client's current one, like for like."""
    reference = _delivery(evidence, (delivery_id,))
    if reference is None:
        return [f"{delivery_id} is not in this case's records, so it sets no benchmark."]
    current = _current_click_delivery(evidence, delivery_id, request.as_of)
    problems: list[str] = []
    click = _report(reference, "outbound_click")
    engaged = _report(reference, "engagement_interaction")
    session = _report(reference, "landing_engaged_session")
    outcome = " or ".join((_words(request.success_event),))

    if current is None:
        problems.append("the client has no matching click report")
    else:
        differing = [
            label for field, label in _DIMENSIONS
            if str(reference.scope.get(field)) != str(current.scope.get(field))
        ]
        if differing:
            problems.append(f"it ran in a different {_join(differing)}")
    if click is None:
        if engaged is not None:
            problems.append("it counts all interactions, not outbound clicks")
        elif session is not None:
            problems.append("it counts landing-page sessions, not outbound clicks")
        else:
            problems.append("it has no click report")
    measure = click or engaged or session
    ours = None if current is None else _report(current, "outbound_click")
    if measure is not None:
        definition = str(measure.record.get("measurement_definition") or "")
        sources.append((
            str(measure.record["report_id"]),
            f"Reference extract: {definition or _words(measure.record['event'])}",
        ))
        if "partial" in definition.casefold():
            problems.append("its last day is incomplete")
        if ours is not None:
            theirs_days, our_days = _days(definition), _days(
                str(ours.record.get("measurement_definition") or "")
            )
            if theirs_days and our_days and theirs_days != our_days:
                problems.append(
                    f"it covers {theirs_days} days against {our_days} for the client"
                )
            if click is not None and _basis(click) != _basis(ours):
                problems.append("it pools placements the client reports separately")
    if ours is not None:
        sources.append((
            str(ours.record["report_id"]),
            "Client click report compared with the reference extract.",
        ))

    if problems or current is None or click is None or ours is None:
        return [
            f"{delivery_id} is not a usable benchmark: "
            f"{'; '.join(dict.fromkeys(problems))}."
        ]
    theirs_rate, our_rate = _rate(reference, click), _rate(current, ours)
    if theirs_rate is None or our_rate is None:
        return [f"{delivery_id} is not a usable benchmark: a click rate is missing."]
    return [
        f"{delivery_id} is usable as a click-rate target only: "
        f"{_number(theirs_rate)}% against {_number(our_rate)}% for "
        f"{current.ad.get('ad_id')}, with the same audience, placement, metric, and "
        f"{_days(str(click.record.get('measurement_definition')))}-day window.",
        f"It does not show what a {outcome} costs, so it does not guide spend.",
    ]


def _current_click_delivery(evidence, reference_id: str, as_of: date):
    """The client's own eligible delivery that has a click report."""
    for scope in evidence.scopes:
        if scope.scope.get("eligible") not in (1, True):
            continue
        for delivery in scope.deliveries:
            if (
                str(delivery.delivery.get("delivery_id")) != reference_id
                and _report(delivery, "outbound_click") is not None
            ):
                return delivery
    return None


# Creative credit --------------------------------------------------------------
def _edit_credit(evidence, allocation, comparisons) -> list[str]:
    done = [item for item in comparisons if item.get("status") == "analyzed"]
    if not done:
        if evidence.comparisons:
            return [
                "No single edit can be credited: the comparison is not final."
            ]
        return [
            "No completed test isolates one creative element, so the credit goes "
            "to whole ads in the markets where they ran."
        ]
    varied = [str(value) for value in done[0].get("varied") or ()]
    held = [str(value) for value in done[0].get("held_fixed") or ()]
    where = _join(sorted({_place(item) for item in _funded(allocation)}))
    if len(varied) == 1:
        text = f"The test changed one thing ({_lower(varied[0])})"
        text += f" and held {len(held)} others fixed" if held else ""
        text += ", so the difference can be credited to that change for this audience."
        repeat = (
            f"Repeat it in {where}. It is not evidence for other markets."
            if where else "It is not evidence for other markets."
        )
        return [text, repeat]
    return [
        f"The credit belongs to the whole ad, not one edit: the arms differ in "
        f"{_join([_lower(value) for value in varied])}."
    ]


def _apply_edit(request, allocation, comparisons) -> list[str]:
    funded = {item.ad_variant_id for item in allocation.allocations}
    for comparison in allocation.metrics.comparisons:
        if not comparison.completed:
            waiting = sorted({
                _words(metric.name)
                for arm in comparison.arms for metric in (arm.primary, arm.secondary)
                if metric.status != "confirmed"
            })
            return [
                "Do not apply the edit yet: "
                f"{_join(waiting) or 'part of the result'} is not final for both arms."
            ]
        failed = [
            arm for arm in comparison.arms if arm.secondary.meets_limit is False
        ]
        assigned = {
            str(row.get("ad_id") or "") for arm in failed for row in arm.assignments
        }
        if failed:
            return [
                f"Do not apply the version in {_join([a.arm_id for a in failed])}: it "
                f"fails the {_words(request.secondary_metric)} limit."
            ] if not assigned & funded else []
        return ["Both arms are final and pass the limit, so the better arm can run."]
    return ["No comparison is on record for this edit, so do not apply it yet."]


# Helpers ----------------------------------------------------------------------
def _funded(allocation) -> list[PlacementMetrics]:
    placements = {_key(item): item for item in allocation.metrics.placements}
    return [
        placements[(item.scope_id, item.ad_variant_id)]
        for item in allocation.allocations
        if (item.scope_id, item.ad_variant_id) in placements
    ]


def _key(item: PlacementMetrics) -> tuple[str, str]:
    return item.scope_id, item.ad_variant_id


def _eligible(allocation, item: PlacementMetrics) -> bool:
    constraint = allocation.constraints.get((item.scope_id, item.ad_variant_id))
    return constraint is not None and constraint.eligible


def _name(item: PlacementMetrics) -> str:
    return f"{item.ad_variant_id} in {_place(item)}"


def _place(item: PlacementMetrics, detail: bool = False) -> str:
    region = str(item.scope.get("region") or item.scope_id)
    if not detail:
        return region
    extra = [str(item.scope[f]) for f in ("device", "os") if item.scope.get(f)]
    return f"{region} ({', '.join(extra)})" if extra else region


def _delivery(evidence, delivery_ids) -> DeliveryEvidence | None:
    for delivery in (
        *(item for scope in evidence.scopes for item in scope.deliveries),
        *evidence.peer_deliveries,
    ):
        if str(delivery.delivery.get("delivery_id")) in delivery_ids:
            return delivery
    return None


def _report(delivery, event: str) -> ReportEvidence | None:
    return next(
        (r for r in delivery.outcomes
         if r.record.get("event") == event and r.record.get("count") is not None),
        None,
    )


def _snapshots(delivery, event: str) -> list[ReportEvidence]:
    return sorted(
        (r for r in delivery.outcomes
         if r.record.get("event") == event and r.record.get("stage") == "outcome"),
        key=lambda r: str(r.record.get("reported_on")),
    )


def _days(definition: str) -> int | None:
    found = _WINDOW.search(definition)
    if found is None:
        return None
    start, end = (date.fromisoformat(value) for value in found.groups())
    return (end - start).days + 1


def _basis(report: ReportEvidence) -> str:
    """The measurement definition without its dates."""
    text = str(report.record.get("measurement_definition") or "")
    return _WINDOW.sub("", text).strip().casefold()


def _rate(delivery, report) -> Decimal | None:
    shown = delivery.delivery.get("impressions")
    if not shown:
        return None
    return Decimal(int(report.record["count"])) * 100 / Decimal(int(shown))


def _words(value: object) -> str:
    return str(value).replace("_", " ")


def _lower(value: str) -> str:
    return value[:1].lower() + value[1:] if value[1:2].islower() else value


def _join(values: Sequence[str]) -> str:
    values = list(dict.fromkeys(values))
    if len(values) < 3:
        return " and ".join(values)
    return f"{', '.join(values[:-1])}, and {values[-1]}"


def _money(value: object) -> str:
    amount = Decimal(str(value)).quantize(Decimal("0.01"))
    sign, amount = ("-" if amount < 0 else ""), abs(amount)
    text = f"{amount:,.0f}" if amount == amount.to_integral() else f"{amount:,.2f}"
    return f"{sign}${text}"


def _number(value: object) -> str:
    text = f"{Decimal(str(value)).quantize(Decimal('0.01')):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
