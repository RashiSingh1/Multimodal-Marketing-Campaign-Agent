"""Source-grounded creative, comparison, citation, and rationale output."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from analysis.metrics import (
    ComparisonArmMetrics,
    ComparisonMetrics,
    MetricAnalysis,
    MetricValue,
    calculate_metrics,
)
from analysis.creative_clearance import (
    STATUS_AWAITING,
    STATUS_MET,
    CreativeClearance,
    assess_creative_clearance,
    played_window,
    render_rule,
)
from analysis.creative_policy import assess_visual_production_rule, inspect_asset_locally
from data.evidence_retriever import (
    CaseEvidence,
    ComparisonEvidence,
    DeliveryEvidence,
)
from data.request_loader import MarketingRequest
from data.request_terms import TestSlot, month_day, signed_test_slots
from decision.answers import answer_question
from decision.budget_allocator import BudgetAllocation
from decision.constraints import current_ad_limits
from decision.creative_brief import new_creative_brief
from decision.evidence_notes import record_notes


_PER_ARM_PRICE = re.compile(
    r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
    r"(?:\s+of\s+media)?\s*(?:for\s+)?(?:each\s+arm|[- ]?per[- ]arm)",
    re.IGNORECASE,
)
_ONE_TIME_FEE = re.compile(
    r"(?:one[- ]time\s+|setup\s+)?fee\s+(?:of\s+)?"
    r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
    r"|\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
    r"\s+(?:one[- ]time\s+|setup\s+)?fee\b",
    re.IGNORECASE,
)
_TESTING_ALLOWANCE = re.compile(
    r"\*\*Testing allowance\*\*\s+Up to\s+(?:USD\s+)?\$?\s*"
    r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
    re.IGNORECASE,
)
_ACTION_TERMS = re.compile(
    r"\b(test|testing|testable|experiment|follow[- ]?up|try|draft|propose)\b",
    re.IGNORECASE,
)
_TIMESTAMP_TERMS = re.compile(
    r"\b(opening|opening shot|opening[- ]shot|opening scene|timestamp)\b",
    re.IGNORECASE,
)
_COPY_TERMS = re.compile(
    r"\b(copy|sentence|message|headline|wording|verification|delivery|"
    r"prompt|compatibility|booking cue)\b",
    re.IGNORECASE,
)
_CREATIVE_TERMS = re.compile(
    r"\b(?:creatives?|images?|videos?|copy|ads?)\b", re.IGNORECASE
)
_KEEP_REQUEST = re.compile(
    r"\b(?:what|which)\b[^.?!]*\b(?:keep|retain|remain|survive|carry over|stay)\b",
    re.IGNORECASE,
)
_DRAFT_QUESTION = re.compile(
    "\\bdraft creative question is \u2018(?P<idea>[^\u2019]+)\u2019", re.IGNORECASE
)
_IDEA_QUESTION = re.compile(
    r"(?:^|[.?!]\s+)(?P<idea>(?:Would|Should|Does|Could)\s+[^.?!]+)\?"
)
_TEST_INSTRUCTION = re.compile(
    r"\b(?:Propose|Recommend|Draft|Design|Sketch|Suggest|Write)\s+"
    r"(?:a|an|one)\s+(?P<idea>[^.?!]*\b(?:test(?:able)?|A/B|experiment)\b[^.?!]*)[.?!]",
    re.IGNORECASE,
)
_ZERO_COUNT_TEST = re.compile(
    r"\bRecommend a follow-up creative test for (?P<ad>ad_[A-Za-z0-9]+) only if "
    r"the current cohort has a settled count of zero\b",
    re.IGNORECASE,
)
_CHANGED_PAIR = re.compile(
    r"\bchanged in both (?P<first>[^.]+?) and (?P<second>[^.]+?)\.", re.IGNORECASE
)
_ASSIGNMENT_DEFECT = re.compile(
    r"[^.]*\b(?:never used the [^.]*assignment roster|cannot clear [^.]*overlap|"
    r"contains repeat shoppers|unlinked roster|cannot be joined back)\b[^.]*\.",
    re.IGNORECASE,
)
_PEER_IDEA = re.compile(r"\bidea from the peer creative\b", re.IGNORECASE)
_TEST_TIMING_TERMS = re.compile(
    r"\b(?:settle|readout|review date|result(?:s)? by|deadline for the test)\b",
    re.IGNORECASE,
)
_ZERO = Decimal("0")
_CENT = Decimal("0.01")


class RecommendationError(ValueError):
    """Raised when a recommendation cannot be tied safely to request evidence."""


@dataclass(frozen=True)
class CreativeAction:
    """A proposed or retained creative action with source references.

    Callers supplying visual observations must inspect the referenced asset
    themselves; this layer validates source IDs and asset availability but does
    not infer visual content from a filename.
    """

    ad_variant_id: str | None
    element: str
    proposed_change: str
    source_ids: tuple[str, ...]
    reference: str | None = None
    reason: str | None = None
    source_id: str | None = None


@dataclass(frozen=True)
class ProposedComparison:
    """A caller-defined, future two-arm comparison."""

    arms: tuple[str, str]
    varied: tuple[str, ...]
    held_fixed: tuple[str, ...]
    decision_rule: str
    source_ids: tuple[str, ...]
    arm_costs_usd: tuple[Decimal, Decimal] | None = None
    one_time_fees_usd: Decimal | None = None
    delivery_days: int | None = None
    reporting_days: int | None = None
    sample_size_per_arm: int | None = None
    report_unknown_timing: bool = True
    slot: TestSlot | None = None
    result_deadline: date | None = None


@dataclass(frozen=True)
class RecommendationOutput:
    """Task 5 output fields, ready to combine with Tasks 3 and 4."""

    creative_recommendations: tuple[Mapping[str, object], ...]
    comparisons: tuple[Mapping[str, object], ...]
    evidence_refs: tuple[Mapping[str, str], ...]
    rationale: str

    def to_csv_fields(self) -> dict[str, str]:
        """Return compact JSON cells for the four Task 5 CSV columns."""
        return {
            "creative_recommendations_json": _compact_json(
                self.creative_recommendations
            ),
            "comparisons_json": _compact_json(self.comparisons),
            "evidence_refs_json": _compact_json(self.evidence_refs),
            "rationale": self.rationale,
        }


def build_recommendation_layer(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    *,
    creative_actions: Sequence[CreativeAction] = (),
    proposed_comparisons: Sequence[ProposedComparison] = (),
    model_actions: Sequence[CreativeAction] = (),
    model_tests: Sequence[Mapping[str, object]] = (),
    model_claims: Sequence[tuple[str, str]] = (),
) -> RecommendationOutput:
    """Build the four Task 5 output fields from validated, dated evidence.

    Completed A/B findings are rendered only when every arm's primary and
    secondary metrics are confirmed. Caller-provided creative/test proposals
    must cite records from this case. A conservative video-opening test can be
    suggested when the request explicitly asks for one and an eligible,
    available video segment has reported engagement.
    """
    metrics = _validate_inputs(request, evidence, allocation)
    evidence_refs = _EvidenceReferences(request, evidence, metrics, allocation)
    for constraint in allocation.constraints.values():
        for source_id in constraint.source_ids if constraint.eligible else ():
            evidence_refs.add(source_id, "Used to check whether this placement can run.")
    creative_records: list[Mapping[str, object]] = []
    comparison_records: list[Mapping[str, object]] = []

    if isinstance(creative_actions, (str, bytes)) or not isinstance(
        creative_actions, Sequence,
    ):
        raise RecommendationError("creative_actions must be a sequence")

    if isinstance(proposed_comparisons, (str, bytes)) or not isinstance(
        proposed_comparisons, Sequence,
    ):
        raise RecommendationError("proposed_comparisons must be a sequence")

    for action in creative_actions:
        if not isinstance(action, CreativeAction):
            raise RecommendationError(
                "creative_actions must contain CreativeAction values"
            )
        creative_records.append(
            _validate_creative_action(action, evidence_refs, evidence)
        )

    for action in _visual_production_actions(request, evidence, metrics):
        creative_records.append(
            _validate_creative_action(action, evidence_refs, evidence)
        )

    explicit_proposals = list(proposed_comparisons)

    if any(not isinstance(item, ProposedComparison) for item in explicit_proposals):
        raise RecommendationError(
            "proposed_comparisons must contain ProposedComparison values"
        )

    # Approval notes describe the current version. Only a supplied edit or a
    # production-rule action already answers what to change next.
    needs_suggestion = not creative_records
    clearances = _placement_clearances(request, evidence, metrics)
    for action in _clearance_actions(request, evidence, allocation, clearances):
        creative_records.append(
            _validate_creative_action(action, evidence_refs, evidence)
        )

    zero_count_request = _ZERO_COUNT_TEST.search(request.question)
    zero_count_note: str | None = None

    if zero_count_request is not None and not explicit_proposals:
        action, test, zero_count_note = _zero_count_test(
            request, evidence, metrics, zero_count_request.group("ad"),
        )
        if action is not None and test is not None:
            creative_records.append(
                _validate_creative_action(action, evidence_refs, evidence)
            )
            explicit_proposals.append(replace(test, report_unknown_timing=False))

    elif not explicit_proposals and needs_suggestion:
        automatic_action, automatic_test = _suggest_new_creative(
            request, evidence, allocation, metrics,
        )
        if automatic_action is None:
            automatic_action, automatic_test = _suggest_signed_slot_test(
                request, evidence, allocation, metrics,
            )
        if automatic_action is None:
            automatic_action, automatic_test = _suggest_video_opening_test(
                request, evidence, metrics, allocation,
            )

        for suggest in (
            _suggest_clean_retest,
            _suggest_isolating_followup,
            _suggest_client_idea,
            _suggest_named_copy_test,
            _suggest_requested_test,
            _suggest_copy_test,
        ):
            if automatic_action is None:
                automatic_action, automatic_test = suggest(
                    request, evidence, allocation, metrics,
                )

        if automatic_action is not None:
            creative_records.append(
                _validate_creative_action(
                    automatic_action, evidence_refs, evidence,
                )
            )
        elif not creative_records:
            for action in _suggest_keep_actions(request, evidence, allocation):
                creative_records.append(
                    _validate_creative_action(action, evidence_refs, evidence)
                )

        if automatic_test is not None:
            explicit_proposals.append(
                replace(
                    automatic_test,
                    report_unknown_timing=(
                        _TEST_TIMING_TERMS.search(request.question) is not None
                    ),
                )
            )

    elif not creative_records:
        automatic_action = _suggest_keep_actions(
            request, evidence, allocation,
        )
        for action in automatic_action:
            creative_records.append(
                _validate_creative_action(action, evidence_refs, evidence)
            )

    peer_idea = _peer_creative_idea(request, evidence)
    if peer_idea is not None:
        creative_records.append(
            _validate_creative_action(peer_idea, evidence_refs, evidence)
        )

    # Model hypotheses add to the evidence-based recommendations; they never
    # replace them. One per ad keeps a gallery from flooding the plan.
    hypotheses: dict[str | None, CreativeAction] = {}
    for action in model_actions:
        if not isinstance(action, CreativeAction):
            raise RecommendationError("model_actions must contain CreativeAction values")
        hypotheses.setdefault(action.ad_variant_id, action)
    for action in hypotheses.values():
        try:
            record = _validate_creative_action(action, evidence_refs, evidence)
        except RecommendationError:
            # An unusable model suggestion is dropped; it must not cost the plan.
            continue
        creative_records.append(record)
        if not explicit_proposals and _ACTION_TERMS.search(request.question):
            explicit_proposals.append(_hypothesis_test(request, action))

    # A model's test is used only where the evidence rules proposed none.
    if not explicit_proposals and model_tests and _ACTION_TERMS.search(request.question):
        explicit_proposals.append(_model_test(request, metrics, model_tests[0]))

    for comparison in metrics.comparisons:
        if comparison.completed:
            comparison_records.append(
                _completed_comparison(
                    request,
                    evidence,
                    comparison,
                    evidence_refs,
                )
            )
        else:
            _cite_incomplete_comparison(comparison, evidence, evidence_refs)

    for proposal in explicit_proposals:
        comparison_records.append(
            _proposed_comparison(
                request,
                evidence,
                allocation,
                proposal,
                evidence_refs,
            )
        )

    if not creative_records and _ASKS_ABOUT_CREATIVE.search(request.question):
        for action in _result_based_actions(request, evidence, allocation, metrics):
            creative_records.append(
                _validate_creative_action(action, evidence_refs, evidence)
            )
    if not any(item.get("status") == "proposed" for item in comparison_records):
        followup = _separate_bundled_changes(request, allocation, comparison_records)
        if followup is not None:
            comparison_records.append(
                _proposed_comparison(
                    request, evidence, allocation, followup, evidence_refs,
                )
            )

    peer_note = _cite_requested_peer_evidence(
        request, evidence, evidence_refs,
    )

    answer = answer_question(request, evidence, allocation, comparison_records)
    for source_id, detail in answer.sources:
        evidence_refs.claim(source_id, detail)
    for source_id, detail in model_claims:
        if evidence_refs.has(source_id):
            evidence_refs.claim(source_id, detail)

    rationale = _build_rationale(
        request,
        evidence,
        allocation,
        creative_records,
        comparison_records,
        clearances,
        answer.sentences,
    )

    if zero_count_note:
        rationale = f"{rationale} {zero_count_note}"

    for proposal in explicit_proposals:
        if proposal.slot is not None:
            rationale = f"{rationale} {_slot_note(request, evidence, allocation, proposal)}"

    if peer_note:
        rationale = f"{rationale} {peer_note}".strip()

    return RecommendationOutput(
        creative_recommendations=tuple(creative_records),
        comparisons=tuple(comparison_records),
        evidence_refs=tuple(evidence_refs.to_records()),
        rationale=rationale,
    )


def _validate_inputs(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
) -> MetricAnalysis:
    if evidence.case_id != request.case_id:
        raise RecommendationError("Evidence case_id does not match the request")

    if evidence.as_of != request.as_of:
        raise RecommendationError("Evidence as_of does not match the request")

    if evidence.brief.campaign_id != request.campaign_id:
        raise RecommendationError("Evidence campaign does not match the request")

    expected_metrics = calculate_metrics(request, evidence)

    if allocation.metrics != expected_metrics:
        raise RecommendationError(
            "Task 4 allocation metrics do not match current Task 2 evidence"
        )

    if allocation.total_budget_usd != request.budget_usd:
        raise RecommendationError("Allocation budget does not match the request")

    allocated_sum = sum(
        (item.allocation_usd for item in allocation.allocations),
        _ZERO,
    )

    if (
        allocated_sum != allocation.allocated_budget_usd
        or allocation.allocated_budget_usd + allocation.unallocated_budget_usd
        != request.budget_usd
        or allocation.allocated_budget_usd < _ZERO
        or allocation.unallocated_budget_usd < _ZERO
    ):
        raise RecommendationError("Task 4 budget totals do not reconcile")

    for item in allocation.allocations:
        key = (item.scope_id, item.ad_variant_id)
        constraint = allocation.constraints.get(key)

        if (
            constraint is None
            or not constraint.fundable
            or item.allocation_usd <= _ZERO
        ):
            raise RecommendationError(
                f"Task 4 allocation is not backed by a fundable placement: {key!r}"
            )

    return expected_metrics


class _EvidenceReferences:
    def __init__(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
        metrics: MetricAnalysis,
        allocation: BudgetAllocation,
    ) -> None:
        self.request = request
        self.evidence = evidence
        self.metrics = metrics
        self._details: dict[str, list[str]] = {}
        self._notes = record_notes(request, evidence)
        self._claims: dict[str, list[str]] = {}
        self._known_ids = _known_source_ids(request, evidence)
        self._ads = _all_ads(evidence)

        self.add(
            request.case_id,
            f"Request objective {request.objective}, {request.success_event} outcome, "
            f"{request.secondary_metric} {request.secondary_operator} "
            f"{_format_decimal(request.secondary_limit_pct)}%, budget "
            f"${_format_money(request.budget_usd)}, as of {request.as_of.isoformat()}.",
        )

        self._add_metric_and_delivery_sources(allocation)

    def claim(self, source_id: str, detail: str) -> None:
        """Cite a record for one specific claim, kept beside its own note."""
        self.add(source_id, detail)
        self._claims.setdefault(source_id, []).append(detail)

    def add(self, source_id: str, detail: str) -> None:
        if source_id not in self._known_ids:
            raise RecommendationError(
                f"Evidence reference {source_id!r} is not present in this case"
            )

        details = self._details.setdefault(source_id, [])

        if detail and detail not in details:
            details.append(detail)

    def has(self, source_id: str) -> bool:
        return source_id in self._known_ids

    def ad(self, ad_id: str) -> Mapping[str, object] | None:
        return self._ads.get(ad_id)

    def to_records(self) -> list[dict[str, str]]:
        return [
            {
                "source_id": source_id,
                "detail": (
                    " ".join((self._notes[source_id], *self._claims.get(source_id, ())))
                    if source_id in self._notes else "; ".join(details)
                ),
            }
            for source_id, details in sorted(self._details.items())
        ]

    def _add_metric_and_delivery_sources(
        self,
        allocation: BudgetAllocation,
    ) -> None:
        for scope in self.evidence.scopes:
            scope_id = _text(scope.scope.get("scope_id"))

            for placement in self.metrics.placements:
                if placement.scope_id != str(scope.scope.get("scope_id", "")):
                    continue

                self.add(
                    placement.scope_id,
                    "Placement scope and eligibility dimensions for "
                    f"{placement.ad_variant_id}.",
                )

                self._add_metric_sources(
                    placement.primary,
                    placement.ad_variant_id,
                    placement.scope_id,
                )

                placement_deliveries = [
                    delivery
                    for delivery in scope.deliveries
                    if str(delivery.delivery.get("delivery_id", ""))
                    in placement.delivery_ids
                ]

                for delivery in placement_deliveries:
                    delivery_id = _text(delivery.delivery.get("delivery_id"))

                    self.add(
                        delivery_id,
                        f"Delivery of {placement.ad_variant_id} in scope "
                        f"{scope_id} on {delivery.delivery.get('delivery_date')}; "
                        f"spend ${_format_money(_decimal(delivery.delivery.get('spend_usd'), 'delivery spend'))}.",
                    )

                    self.add(
                        placement.ad_variant_id,
                        _ad_detail(delivery.ad),
                    )

                self._add_metric_sources(
                    placement.secondary,
                    placement.ad_variant_id,
                    placement.scope_id,
                )

                constraint = allocation.constraints.get(
                    (placement.scope_id, placement.ad_variant_id)
                )

                if constraint is not None:
                    for limit in scope.ad_limits:
                        limit_id = str(limit.get("limit_id", ""))

                        if limit_id in constraint.source_ids:
                            self.add(
                                limit_id,
                                "Dated ad-specific spend or fulfillment limit.",
                            )

    def _add_metric_sources(
        self,
        metric: MetricValue,
        ad_id: str,
        scope_id: str,
    ) -> None:
        summary = (
            f"{ad_id} in {scope_id}: {metric.name} "
            f"{_metric_value_text(metric)} ({metric.status})."
        )

        for source_id in metric.source_ids:
            self.add(source_id, summary)


def _cite_requested_peer_evidence(
    request: MarketingRequest,
    evidence: CaseEvidence,
    references: _EvidenceReferences,
) -> str | None:
    if not re.search(
        r"\b(peer|competitor|benchmark)\b",
        request.question,
        re.IGNORECASE,
    ):
        return None

    peer_ads = {
        str(ad.get("ad_id", "")): ad
        for ad in evidence.campaign_ads
        if ad.get("ad_id")
        and str(ad.get("ad_source", "")).lower() == "peer"
        and str(ad.get("campaign_id", "")) == request.campaign_id
    }

    mentioned_brands = {
        str(ad.get("brand", "")).strip().casefold()
        for ad in peer_ads.values()
        if isinstance(ad.get("brand"), str)
        and ad.get("brand", "").strip()
        and re.search(
            re.escape(str(ad.get("brand", "")).strip()),
            request.question,
            re.IGNORECASE,
        )
    }

    if mentioned_brands:
        peer_ads = {
            ad_id: ad
            for ad_id, ad in peer_ads.items()
            if str(ad.get("brand", "")).strip().casefold() in mentioned_brands
        }

    if not peer_ads:
        return None

    peer_deliveries = [
        delivery
        for delivery in evidence.peer_deliveries
        if str(delivery.ad.get("ad_id", "")) in peer_ads
        and _delivery_available(delivery, request.as_of)
    ]

    notes: list[str] = []

    for ad_id, ad in peer_ads.items():
        references.add(
            ad_id,
            "Peer ad catalog record; "
            + _ad_detail(ad)
            + "; creative copy is context, not a client placement.",
        )

    for delivery in peer_deliveries:
        ad_id = str(delivery.ad.get("ad_id", ""))
        ad = peer_ads.get(ad_id, {})
        delivery_id = str(delivery.delivery.get("delivery_id", ""))
        scope_id = str(delivery.scope.get("scope_id", ""))
        scope = delivery.scope

        references.add(
            scope_id,
            "Peer delivery scope dimensions: "
            + ", ".join(
                f"{field}={scope.get(field)}"
                for field in (
                    "country",
                    "region",
                    "audience",
                    "platform",
                    "channel",
                    "device",
                    "os",
                    "language",
                )
            )
            + ".",
        )

        references.add(
            delivery_id,
            f"Peer delivery for {ad_id} on "
            f"{delivery.delivery.get('delivery_date')}; kept separate from "
            "client placement metrics.",
        )

        matching_scopes = [
            item.scope
            for item in evidence.scopes
            if all(
                str(item.scope.get(field, "")).casefold()
                == str(scope.get(field, "")).casefold()
                for field in ("region", "audience", "platform", "channel", "device")
            )
        ]

        if not matching_scopes:
            notes.append(
                f"{ad.get('brand', 'Peer')} has no client scope matching its "
                "region, audience, platform, channel, and device"
            )
        else:
            client_languages = {
                str(item.get("language", "")) for item in matching_scopes
            }
            peer_language = str(scope.get("language", ""))

            if peer_language not in client_languages:
                notes.append(
                    f"its language setting ({peer_language}) differs from the "
                    f"matching client scope ({', '.join(sorted(client_languages))})"
                )

        target_outcomes = [
            report
            for report in delivery.outcomes
            if str(report.record.get("event", "")) == request.success_event
            and _report_available(report.record, request.as_of)
        ]

        if not target_outcomes:
            notes.append(
                f"no peer report measures the requested {request.success_event} outcome"
            )

        for report in target_outcomes:
            report_id = _report_source_id(report.record)
            status = "settled" if report.settled_as_of else "pending settlement"

            if report_id:
                references.add(
                    report_id,
                    f"Peer {request.success_event} report published "
                    f"{report.record.get('reported_on')}; {status} by "
                    f"{request.as_of.isoformat()}.",
                )

            if not report.settled_as_of:
                notes.append(
                    f"its {request.success_event} result is pending settlement "
                    f"as of {request.as_of.isoformat()}"
                )

        for report in (*delivery.secondary_reports, *delivery.video_segments):
            if not _report_available(report.record, request.as_of):
                continue

            source_id = _report_source_id(report.record)

            if source_id:
                references.add(
                    source_id,
                    f"Peer report for {delivery_id}, published "
                    f"{report.record.get('reported_on')}; not pooled with "
                    "client metrics.",
                )

    for ad in peer_ads.values():
        if not any(
            str(delivery.ad.get("ad_id", "")) == str(ad.get("ad_id", ""))
            for delivery in peer_deliveries
        ):
            notes.append(
                f"{ad.get('brand', 'Peer')} has no eligible peer delivery by "
                f"{request.as_of.isoformat()}"
            )

    if notes:
        return (
            "Peer performance is not used as a like-for-like benchmark: "
            + "; ".join(dict.fromkeys(notes))
            + ". Peer creative is cited as context only."
        )

    return "Peer records are cited as context only and are not pooled with client metrics."


def _known_source_ids(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> set[str]:
    result = {request.case_id}

    for ad in evidence.campaign_ads:
        if ad.get("ad_id"):
            result.add(str(ad["ad_id"]))
        result.update(_media_paths(ad))

    for scope in evidence.scopes:
        if scope.scope.get("scope_id"):
            result.add(str(scope.scope["scope_id"]))

        for limit in scope.ad_limits:
            if (
                limit.get("limit_id")
                and _date_available(
                    limit, request.as_of, ("reported_on", "effective_on")
                )
            ):
                result.add(str(limit["limit_id"]))

        for delivery in scope.deliveries:
            if not _delivery_available(delivery, request.as_of):
                continue

            for source in (delivery.delivery, delivery.ad, delivery.scope):
                for key in ("delivery_id", "ad_id", "scope_id"):
                    if source.get(key):
                        result.add(str(source[key]))

            result.update(_media_paths(delivery.ad))

            for report in (
                *delivery.outcomes,
                *delivery.secondary_reports,
                *delivery.video_segments,
            ):
                if not _report_available(report.record, request.as_of):
                    continue

                source_id = _report_source_id(report.record)

                if source_id:
                    result.add(source_id)

    for delivery in evidence.peer_deliveries:
        if (
            str(delivery.ad.get("campaign_id", "")) != request.campaign_id
            or str(delivery.ad.get("ad_source", "")).lower() != "peer"
            or not _delivery_available(delivery, request.as_of)
        ):
            continue

        for source in (delivery.delivery, delivery.ad, delivery.scope):
            for key in ("delivery_id", "ad_id", "scope_id"):
                if source.get(key):
                    result.add(str(source[key]))

        result.update(_media_paths(delivery.ad))

        for report in (
            *delivery.outcomes,
            *delivery.secondary_reports,
            *delivery.video_segments,
        ):
            if _report_available(report.record, request.as_of):
                source_id = _report_source_id(report.record)

                if source_id:
                    result.add(source_id)

    for comparison in evidence.comparisons:
        eligible_delivery_ids = {
            str(delivery.delivery.get("delivery_id", ""))
            for delivery in comparison.deliveries
            if _delivery_available(delivery, request.as_of)
        }

        eligible_assignments = [
            assignment
            for assignment in comparison.assignments
            if _date_available(assignment, request.as_of, ("reported_on",))
            and str(assignment.get("delivery_id", "")) in eligible_delivery_ids
        ]

        if eligible_assignments:
            result.add(comparison.comparison_id)

        for assignment in eligible_assignments:
            for key in ("comparison_id", "arm_id", "delivery_id"):
                if assignment.get(key):
                    result.add(str(assignment[key]))

        for delivery in comparison.deliveries:
            if not _delivery_available(delivery, request.as_of):
                continue

            for source in (delivery.delivery, delivery.ad, delivery.scope):
                for key in ("delivery_id", "ad_id", "scope_id"):
                    if source.get(key):
                        result.add(str(source[key]))

            result.update(_media_paths(delivery.ad))

            for report in (
                *delivery.outcomes,
                *delivery.secondary_reports,
                *delivery.video_segments,
            ):
                if not _report_available(report.record, request.as_of):
                    continue

                source_id = _report_source_id(report.record)

                if source_id:
                    result.add(source_id)

    return result


def known_evidence_source_ids(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> frozenset[str]:
    """Return source IDs this case may cite at the request's evidence cutoff."""
    return frozenset(_known_source_ids(request, evidence))


def _delivery_available(delivery: DeliveryEvidence, as_of: date) -> bool:
    delivery_id = str(delivery.delivery.get("delivery_id", ""))

    return (
        _record_date(
            delivery.delivery.get("delivery_date"),
            "delivery_date",
            delivery_id,
        )
        <= as_of
    )


def _report_available(record: Mapping[str, object], as_of: date) -> bool:
    return _date_available(record, as_of, ("reported_on",))


def _date_available(
    record: Mapping[str, object],
    as_of: date,
    fields: Sequence[str],
) -> bool:
    for field in fields:
        value = record.get(field)

        if value is None or value == "":
            return False

        if _record_date(value, field, _report_source_id(record)) > as_of:
            return False

    return True


def _all_ads(evidence: CaseEvidence) -> dict[str, Mapping[str, object]]:
    result: dict[str, Mapping[str, object]] = {}

    for ad in evidence.campaign_ads:
        ad_id = str(ad.get("ad_id", ""))

        if ad_id:
            result[ad_id] = ad

    for scope in evidence.scopes:
        for delivery in scope.deliveries:
            ad_id = str(delivery.ad.get("ad_id", ""))

            if ad_id:
                result.setdefault(ad_id, delivery.ad)

    for comparison in evidence.comparisons:
        for delivery in comparison.deliveries:
            ad_id = str(delivery.ad.get("ad_id", ""))

            if ad_id:
                result.setdefault(ad_id, delivery.ad)

    for delivery in evidence.peer_deliveries:
        ad_id = str(delivery.ad.get("ad_id", ""))

        if ad_id:
            result.setdefault(ad_id, delivery.ad)

    return result


def _validate_creative_action(
    action: CreativeAction,
    references: _EvidenceReferences,
    evidence: CaseEvidence,
) -> Mapping[str, object]:
    element = _nonempty(action.element, "creative element")
    proposed_change = _nonempty(
        action.proposed_change, "creative proposed_change",
    )

    source_ids = _validate_source_ids(
        action.source_ids, references, "creative action",
    )

    if not source_ids:
        raise RecommendationError("Creative action must cite at least one source")

    if action.ad_variant_id is not None:
        ad_id = _nonempty(action.ad_variant_id, "creative ad_variant_id")

        if not any(
            str(item.get("ad_id", "")) == ad_id
            for item in evidence.campaign_ads
        ):
            raise RecommendationError(
                f"Creative action ad_variant_id {ad_id!r} is not a campaign ad"
            )
    else:
        ad_id = None

    if action.reference is not None:
        reference = _nonempty(action.reference, "creative reference")

        if not _reference_is_supported(
            reference, source_ids, references, evidence,
        ):
            raise RecommendationError(
                "Creative reference is not present in cited copy, a reported "
                "video segment, or an available referenced asset"
            )
    else:
        reference = None

    reason = (
        _nonempty(action.reason, "creative reason")
        if action.reason is not None
        else None
    )

    selected_source_id = (
        _nonempty(action.source_id, "creative source_id")
        if action.source_id is not None
        else None
    )

    if selected_source_id is not None and selected_source_id not in source_ids:
        raise RecommendationError(
            "Creative source_id must be included in the action source_ids"
        )

    for source_id in source_ids:
        detail = _creative_source_detail(
            source_id, element, proposed_change, evidence,
        )
        references.add(source_id, detail)

    result: dict[str, object] = {
        "ad_variant_id": ad_id,
        "element": element,
        "proposed_change": proposed_change,
        "reference": reference,
    }

    if reason is not None:
        result["reason"] = reason

    if action.source_id is not None:
        result["source_id"] = selected_source_id

    return result


def _creative_source_detail(
    source_id: str,
    element: str,
    proposed_change: str,
    evidence: CaseEvidence,
) -> str:
    for delivery in (
        *(item for scope in evidence.scopes for item in scope.deliveries),
        *evidence.peer_deliveries,
    ):
        for report in delivery.video_segments:
            if _report_source_id(report.record) == source_id:
                bounds = _segment_bounds(report.record)

                timestamp = (
                    f"{_format_timestamp(bounds[0])}–"
                    f"{_format_timestamp(bounds[1])}"
                    if bounds is not None
                    else "invalid segment range"
                )

                return (
                    f"Video segment {timestamp} recorded "
                    f"{report.record.get('cta_clicks')} CTA clicks from "
                    f"{report.record.get('playbacks_at_start')} playbacks at "
                    f"segment start; used as a {element} test cue only."
                )

    ad = _all_ads(evidence).get(source_id)

    if ad is not None:
        return _ad_detail(ad) + f"; supports {element}: {proposed_change}"

    return f"Supports the {element} creative recommendation: {proposed_change}"


def _reference_is_supported(
    reference: str,
    source_ids: Sequence[str],
    references: _EvidenceReferences,
    evidence: CaseEvidence,
) -> bool:
    cited = set(source_ids)

    for ad_id in cited:
        ad = references.ad(ad_id)

        if ad is None:
            continue

        copy = ad.get("ad_copy")

        if isinstance(copy, str) and reference in copy:
            return True

        for media_path in _media_paths(ad):
            if reference == media_path:
                if _resolve_media_asset(evidence, media_path) is None:
                    raise RecommendationError(
                        f"Referenced creative asset is missing: {media_path}"
                    )
                return True

    timestamp = _parse_timestamp_reference(reference)

    if timestamp is None:
        return False

    if any(
        played_window(scope, ad_id) == timestamp
        for scope in evidence.scopes
        for ad_id in cited
    ):
        return True

    if timestamp is not None:
        for scope in evidence.scopes:
            for delivery in scope.deliveries:
                for segment in delivery.video_segments:
                    if (
                        _report_source_id(segment.record) in cited
                        and _segment_bounds(segment.record) == timestamp
                    ):
                        return True

    for comparison in evidence.comparisons:
        for delivery in comparison.deliveries:
            for segment in delivery.video_segments:
                if (
                    _report_source_id(segment.record) in cited
                    and _segment_bounds(segment.record) == timestamp
                ):
                    return True

    return False


def _comparison_short_media_label(delivery: DeliveryEvidence | None) -> str:
    if delivery is None:
        return ""

    media_path = str(delivery.ad.get("media_path", "") or "").strip().lower()
    if media_path.endswith((".mp4", ".mov", ".webm", ".m4v")):
        return "Video"
    if media_path.endswith((".jpg", ".jpeg", ".png", ".webp")):
        return "Image"
    if not media_path and delivery.delivery.get("video_starts") is None:
        return "Text"

    video_starts = delivery.delivery.get("video_starts")
    if video_starts is not None and _decimal(video_starts, "video starts") > _ZERO:
        return "Video"

    return ""


def _completed_comparison(
    request: MarketingRequest,
    evidence: CaseEvidence,
    comparison: ComparisonMetrics,
    references: _EvidenceReferences,
) -> Mapping[str, object]:
    source = next(
        (
            item
            for item in evidence.comparisons
            if item.comparison_id == comparison.comparison_id
        ),
        None,
    )

    if source is None:
        raise RecommendationError(
            f"Metric analysis references missing comparison {comparison.comparison_id!r}"
        )

    eligible_pairs = {
        (arm.arm_id, delivery_id)
        for arm in comparison.arms
        for delivery_id in arm.delivery_ids
    }

    assignments = [
        item
        for item in source.assignments
        if (
            str(item.get("arm_id", "")),
            str(item.get("delivery_id", "")),
        )
        in eligible_pairs
        and _date_available(item, request.as_of, ("reported_on",))
    ]

    delivery_by_id = {
        str(item.delivery.get("delivery_id", "")): item
        for item in source.deliveries
    }

    media_labels = []
    for arm in comparison.arms:
        for delivery_id in arm.delivery_ids:
            delivery = delivery_by_id.get(delivery_id)
            if delivery is None:
                continue

            media_path = str(delivery.ad.get("media_path", "") or "").strip().lower()
            video_starts = delivery.delivery.get("video_starts")

            if media_path.endswith((".mp4", ".mov", ".webm", ".m4v")):
                label = "video attached"
            elif media_path.endswith((".jpg", ".jpeg", ".png", ".webp")):
                label = "image attached"
            elif not media_path and video_starts is None:
                label = "text only"
            elif video_starts is not None and _decimal(video_starts, "video starts") > _ZERO:
                label = "video attached"
            else:
                label = "creative format unavailable"

            if label not in media_labels:
                media_labels.append(label)

    if len(media_labels) > 1 and "creative format unavailable" not in media_labels:
        varied = [" versus ".join(media_labels)]
    else:
        # Some logs defer to the served records instead of naming the change.
        deferred = any(
            "verify the treatment" in str(item.get("changed_element") or "")
            for item in assignments
        )
        varied = (
            [] if deferred else _recorded_changes(assignments)
        ) or _delivered_differences(comparison, source)

    held_fixed = _held_labels(assignments)

    if not held_fixed:
        held_fixed = _unique_texts(
            str(item.get("held_fixed", "")).strip()
            for item in assignments
        )

    conflict = _has_design_conflict(assignments)
    arms = [arm.arm_id for arm in comparison.arms]

    arm_findings = [
        _arm_finding(request, arm, source)
        for arm in comparison.arms
    ]

    finding = " ".join(arm_findings)
    concise_summary = False

    if (
        len(comparison.arms) == 2
        and request.objective == "cost_per_outcome"
        and "uninstall" in request.secondary_metric.lower()
        and all(
            arm.primary.status == "confirmed"
            and arm.secondary.status == "confirmed"
            and arm.primary.value is not None
            and arm.secondary.value is not None
            and arm.secondary.meets_limit is not None
            for arm in comparison.arms
        )
    ):
        arm_details = []
        for arm in comparison.arms:
            labels = [
                _comparison_short_media_label(delivery_by_id.get(delivery_id))
                for delivery_id in arm.delivery_ids
                if delivery_by_id.get(delivery_id) is not None
            ]
            label = next((item for item in labels if item), arm.arm_id)
            arm_details.append((arm, label))

        failing = next(
            (item for item in arm_details if item[0].secondary.meets_limit is False),
            None,
        )
        passing = next(
            (item for item in arm_details if item[0].secondary.meets_limit is True),
            None,
        )

        if failing and passing:
            failed_arm, failed_label = failing
            passed_arm, passed_label = passing

            if Decimal(str(failed_arm.primary.value)) <= Decimal(str(passed_arm.primary.value)):
                metric_label = "uninstalls"
                finding = (
                    f"{failed_label} was cheaper at "
                    f"${_metric_value_text(failed_arm.primary)} per fulfilled order, "
                    f"but {_metric_value_text(failed_arm.secondary)}% {metric_label} "
                    f"missed the {_format_decimal(request.secondary_limit_pct)}% limit. "
                    f"{passed_label} passed at "
                    f"{_metric_value_text(passed_arm.secondary)}% and cost "
                    f"${_metric_value_text(passed_arm.primary)} per order."
                )
                arm_findings = []
                concise_summary = True

    if conflict:
        finding += (
            " Recorded design details conflict within an arm; no specific "
            "creative element is attributed."
        )
    elif not varied or not held_fixed:
        finding += (
            " The recorded design does not fully identify what varied or "
            "stayed fixed, so no specific creative effect is attributed."
        )

    if len(varied) > 1 or any(
        _CHANGED_PAIR.search(f"{item}.") for item in varied
    ):
        finding += (
            " More than one element changed, so the difference belongs to the "
            "full ads as tested, not to any single element."
        )

    defect = _assignment_defect(source.assignments)
    if defect is not None:
        finding += (
            f" The assignment audit does not support crediting the change: {defect} "
            "The arms are reported as delivered and are not pooled across rosters."
        )

    if not concise_summary:
        finding += (
            " Results are descriptive; no statistical significance or winner is inferred."
        )

    references.add(
        comparison.comparison_id,
        "Completed comparison design and assignment record.",
    )

    for item in assignments:
        varied_text = item.get("changed_element")
        held_text = item.get("held_fixed")

        if isinstance(varied_text, str) and varied_text.strip():
            references.add(
                comparison.comparison_id,
                f"Recorded changed_element: {varied_text.strip()}",
            )

        if isinstance(held_text, str) and held_text.strip():
            references.add(
                comparison.comparison_id,
                f"Recorded held_fixed: {held_text.strip()}",
            )

    for assignment in assignments:
        arm_id = str(assignment.get("arm_id", ""))
        delivery_id = str(assignment.get("delivery_id", ""))

        if arm_id:
            references.add(
                arm_id,
                f"Arm in completed comparison {comparison.comparison_id}.",
            )

        if delivery_id:
            references.add(
                delivery_id,
                f"Delivery assigned to arm {arm_id} in {comparison.comparison_id}.",
            )

    for arm in comparison.arms:
        for source_id in (*arm.primary.source_ids, *arm.secondary.source_ids):
            references.add(
                source_id,
                f"Confirmed {arm.arm_id} comparison metric evidence.",
            )

        for scope_id in arm.scope_ids:
            references.add(
                scope_id,
                f"Eligible scope represented in comparison arm {arm.arm_id}.",
            )

    # Completed historical comparisons must not contain proposed-test
    # deadline fields. Those fields belong only to proposed comparisons.
    return {
        "status": "analyzed",
        "comparison_id": comparison.comparison_id,
        "arms": arms,
        "varied": varied,
        "held_fixed": held_fixed,
        "finding": finding,
    }


def _held_labels(assignments: Sequence[Mapping[str, object]]) -> list[str]:
    """Name the conditions the test log says stayed fixed."""
    held_text = " ".join(
        str(item.get("held_fixed", "")).strip()
        for item in assignments
    ).lower()

    return [
        label for label, pattern in (
            ("original body copy", r"\boriginal body copy\b"),
            ("copy", r"(?<!body )\bcopy\b"),
            ("caption", r"\bcaption\b(?! opens)"),
            ("media asset", r"\b(?:media asset|same media)\b"),
            ("CTA", r"\bcta\b"),
            ("offer", r"\boffer\b"),
            ("audience", r"\baudience\b"),
            ("market", r"\bsame market\b"),
            ("placement", r"\b(?:placement|channel)\b"),
            ("delivery dates", r"\bdelivery dates\b"),
            ("spend", r"\bspend\b"),
        )
        if re.search(pattern, held_text)
    ]


def _assignment_defect(
    assignments: Sequence[Mapping[str, object]],
) -> str | None:
    """Return the audit sentence that breaks random assignment, if any."""
    for item in assignments:
        match = _ASSIGNMENT_DEFECT.search(str(item.get("assignment_method") or ""))
        if match is not None:
            return " ".join(match.group(0).split())
    return None


def _recorded_changes(
    assignments: Sequence[Mapping[str, object]],
) -> list[str]:
    """Return only the sentences that state what the test changed."""
    boilerplate = re.compile(
        r"^(?:This is the |The caption opens with |The button reads |"
        r"The ad has no CTA label|Arm B contains the change|"
        r"The planned comparison changed |Use the |"
        r"The incumbent retains )",
        re.IGNORECASE,
    )
    changes: list[str] = []
    for item in assignments:
        text = str(item.get("changed_element") or "")
        # Quoted copy can hold sentence breaks of its own.
        quotes: list[str] = []

        def hold(match: re.Match[str]) -> str:
            quotes.append(match.group(0))
            return f"\x00{len(quotes) - 1}\x00"

        held = re.sub("\u201c[^\u201d]*\u201d", hold, text)
        # A quote that ends a sentence still ends it.
        held = re.sub(r"(\x00\d+\x00) (?=[A-Z])", r"\1. ", held)
        for sentence in re.split(r"(?<=[.])\s+", held):
            sentence = re.sub(
                r"\x00(\d+)\x00", lambda m: quotes[int(m.group(1))], sentence,
            ).strip()
            if sentence and not boilerplate.match(sentence):
                changes.append(sentence.rstrip("."))
    return _unique_texts(changes)


def _delivered_differences(
    comparison: ComparisonMetrics,
    source: ComparisonEvidence,
) -> list[str]:
    """Compare what each arm served when the test log does not say."""
    deliveries = {
        str(item.delivery.get("delivery_id", "")): item for item in source.deliveries
    }
    served: dict[str, list[tuple[object, ...]]] = {
        "ad copy": [], "CTA label": [], "media asset": [], "played video window": [],
    }
    for arm in comparison.arms:
        items = [deliveries[key] for key in arm.delivery_ids if key in deliveries]
        served["ad copy"].append(tuple(sorted({str(i.ad.get("ad_copy")) for i in items})))
        served["CTA label"].append(tuple(sorted({str(i.ad.get("cta")) for i in items})))
        served["media asset"].append(
            tuple(sorted({str(i.ad.get("media_path")) for i in items}))
        )
        served["played video window"].append(
            tuple(
                sorted(
                    bounds
                    for i in items
                    for segment in i.video_segments
                    if (bounds := _segment_bounds(segment.record)) is not None
                )
            )
        )
    different = [name for name, values in served.items() if len(set(values)) > 1]
    if "media asset" in different and "played video window" in different:
        different.remove("played video window")
    return different or ["not identified by the test log or the served catalog"]


def _arm_finding(
    request: MarketingRequest,
    arm: ComparisonArmMetrics,
    comparison: ComparisonEvidence,
) -> str:
    deliveries = {
        str(item.delivery.get("delivery_id", "")): item
        for item in comparison.deliveries
    }

    outcome_ids = set(arm.primary.source_ids)
    secondary_ids = set(arm.secondary.source_ids)
    spend = _ZERO
    outcome_count = 0

    for delivery_id in arm.delivery_ids:
        delivery = deliveries.get(delivery_id)

        if delivery is None:
            continue

        selected_outcomes = [
            item
            for item in delivery.outcomes
            if _report_source_id(item.record) in outcome_ids
        ]

        if selected_outcomes:
            spend += _decimal(
                delivery.delivery.get("spend_usd"), "comparison spend",
            )

            outcome_count += sum(
                _nonnegative_int(item.record.get("count"), "outcome count")
                for item in selected_outcomes
            )

    result = (
        f"{arm.arm_id}: primary {_metric_value_text(arm.primary)} "
        f"{arm.primary.unit} ({arm.primary.status})"
    )

    if request.objective == "cost_per_outcome":
        result += (
            f", spend ${_format_money(spend)} across {outcome_count} "
            f"confirmed qualifying outcomes"
        )

    secondary_counts: tuple[int, int] | None = None
    numerator_total = 0
    denominator_total = 0

    for delivery_id in arm.delivery_ids:
        delivery = deliveries.get(delivery_id)

        if delivery is None:
            continue

        for report in delivery.secondary_reports:
            if _report_source_id(report.record) not in secondary_ids:
                continue

            numerator_total += _nonnegative_int(
                report.record.get("numerator"),
                "secondary numerator",
            )

            denominator_total += _nonnegative_int(
                report.record.get("denominator"),
                "secondary denominator",
            )

    if denominator_total > 0:
        secondary_counts = (numerator_total, denominator_total)

    secondary = (
        f"; secondary {_metric_value_text(arm.secondary)} "
        f"{arm.secondary.unit} "
        f"({arm.secondary.status}"
    )

    if secondary_counts is not None:
        secondary += (
            f", counts {secondary_counts[0]}/{secondary_counts[1]}"
        )

    if arm.secondary.meets_limit is True:
        secondary += ", meets limit"
    elif arm.secondary.meets_limit is False:
        secondary += ", fails limit"
    else:
        secondary += ", limit result unavailable"

    if arm.secondary.operator and arm.secondary.limit is not None:
        secondary += (
            f" {arm.secondary.operator} "
            f"{_format_decimal(arm.secondary.limit)}%"
        )

    return result + secondary + ")."


def _cite_incomplete_comparison(
    comparison: ComparisonMetrics,
    evidence: CaseEvidence,
    references: _EvidenceReferences,
) -> None:
    source = next(
        (
            item
            for item in evidence.comparisons
            if item.comparison_id == comparison.comparison_id
        ),
        None,
    )

    if source is None:
        return

    references.add(
        comparison.comparison_id,
        "Comparison is incomplete as of the request cutoff; it is not reported "
        "as a completed finding.",
    )

    assignments = [
        assignment
        for arm in comparison.arms
        for assignment in arm.assignments
    ]

    for assignment in assignments:
        arm_id = str(assignment.get("arm_id", ""))
        delivery_id = str(assignment.get("delivery_id", ""))

        if arm_id:
            references.add(
                arm_id,
                f"Incomplete arm in {comparison.comparison_id}.",
            )

        if delivery_id:
            references.add(
                delivery_id,
                f"Delivery assigned to an incomplete comparison arm in "
                f"{comparison.comparison_id}.",
            )

    for arm in comparison.arms:
        for metric in (arm.primary, arm.secondary):
            for source_id in metric.source_ids:
                references.add(
                    source_id,
                    f"{arm.arm_id} {metric.name} is {metric.status}; not treated "
                    "as a completed comparison result.",
                )


def _proposed_comparison(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    proposal: ProposedComparison,
    references: _EvidenceReferences,
) -> Mapping[str, object]:
    if isinstance(proposal.arms, (str, bytes)) or not isinstance(
        proposal.arms, Sequence,
    ):
        raise RecommendationError("Proposed comparison arms must be a sequence")

    arms = tuple(
        _nonempty(item, "comparison arm")
        for item in proposal.arms
    )

    if len(arms) != 2 or len(set(arms)) != 2:
        raise RecommendationError("A proposed A/B comparison needs two distinct arms")

    varied = _validate_text_list(proposal.varied, "varied")
    held_fixed = _validate_text_list(proposal.held_fixed, "held_fixed")
    decision_rule = _nonempty(proposal.decision_rule, "decision_rule")

    source_ids = _validate_source_ids(
        proposal.source_ids,
        references,
        "comparison proposal",
    )

    if not source_ids:
        raise RecommendationError("Proposed comparison must cite source evidence")

    result: dict[str, object] = {
        "status": "proposed",
        "comparison_id": None,
        "arms": list(arms),
        "varied": list(varied),
        "held_fixed": list(held_fixed),
        "decision_rule": decision_rule,
    }

    for source_id in source_ids:
        references.add(
            source_id,
            "Evidence supporting the proposed future comparison; not a result.",
        )

    costs, fees, parsed_price = _comparison_costs(request, proposal)

    if costs is not None:
        estimate = sum(costs, _ZERO) + fees
        allowance = _testing_allowance(evidence)
        available = max(_ZERO, allocation.unallocated_budget_usd)

        effective_available = (
            min(available, allowance)
            if allowance is not None
            else available
        )

        result.update(
            {
                "arm_costs_usd": [_json_number(value) for value in costs],
                "one_time_fees_usd": _json_number(fees),
                "estimated_cost_usd": _json_number(estimate),
                "available_for_test_usd": _json_number(available),
                "fits_budget": estimate <= effective_available,
            }
        )

        if estimate <= effective_available:
            result["room_above_minimum_usd"] = _json_number(
                effective_available - estimate
            )
        else:
            result["shortfall_usd"] = _json_number(
                max(_ZERO, estimate - available)
            )

        per_arm_available = max(
            _ZERO, effective_available - fees,
        ) / Decimal(2)

        result["available_per_arm_usd"] = _json_number(per_arm_available)

        result["per_arm_shortfall_usd"] = _json_number(
            max(_ZERO, max(costs) - per_arm_available)
        )

        if allowance is not None:
            result["testing_allowance_usd"] = _json_number(allowance)
            result["allowed_test_budget_usd"] = _json_number(effective_available)

            result["testing_allowance_shortfall_usd"] = _json_number(
                max(_ZERO, estimate - allowance)
            )

        references.add(
            request.case_id,
            "Request specifies test media costs"
            + (" per arm." if parsed_price else "."),
        )

    timing = (
        _comparison_timing(request, proposal)
        if proposal.slot is None
        else _slot_timing(proposal.slot, proposal.result_deadline)
    )

    if timing:
        result.update(timing)

    return result


def _comparison_timing(
    request: MarketingRequest,
    proposal: ProposedComparison,
) -> dict[str, object]:
    result: dict[str, object] = {}

    delivery_days = _optional_nonnegative_int(
        proposal.delivery_days,
        "delivery_days",
    )

    reporting_days = _optional_nonnegative_int(
        proposal.reporting_days,
        "reporting_days",
    )

    sample_size = _optional_nonnegative_int(
        proposal.sample_size_per_arm,
        "sample_size_per_arm",
    )

    if sample_size == 0:
        raise RecommendationError("sample_size_per_arm must be positive")

    if delivery_days is not None:
        result["estimated_delivery_days"] = delivery_days

    if reporting_days is not None:
        result["estimated_reporting_days"] = reporting_days

    if sample_size is not None:
        result["sample_size_per_arm"] = sample_size

    if request.decision_deadline is None:
        return result

    available_days = (request.decision_deadline - request.as_of).days

    result["available_days_before_deadline"] = available_days

    if (
        delivery_days is None
        and reporting_days is None
        and not proposal.report_unknown_timing
    ):
        result.pop("available_days_before_deadline")
        return result

    if delivery_days is None or reporting_days is None:
        result["fits_deadline"] = None
        result["timing_note"] = (
            "A result deadline is supplied, but both delivery and reporting "
            "durations are needed to determine feasibility."
        )
        return result

    total_days = delivery_days + reporting_days

    result["estimated_total_days"] = total_days
    result["fits_deadline"] = total_days <= available_days

    return result


def _comparison_costs(
    request: MarketingRequest,
    proposal: ProposedComparison,
) -> tuple[tuple[Decimal, Decimal] | None, Decimal, bool]:
    parsed_arm_price = _parse_per_arm_price(request.question)
    parsed_fee = _parse_one_time_fee(request.question)

    fees = (
        _ZERO
        if proposal.one_time_fees_usd is None
        else _decimal(proposal.one_time_fees_usd, "one-time test fee")
    )

    if fees < _ZERO:
        raise RecommendationError("One-time test fee must not be negative")

    if parsed_fee is not None:
        if proposal.one_time_fees_usd is not None and fees != parsed_fee:
            raise RecommendationError(
                "Proposed test fee conflicts with the request's stated fee"
            )
        fees = parsed_fee

    costs = proposal.arm_costs_usd
    parsed = False

    if costs is not None:
        if (
            isinstance(costs, (str, bytes))
            or not isinstance(costs, Sequence)
            or len(costs) != 2
        ):
            raise RecommendationError("Exactly two test arm costs are required")

        normalized = tuple(
            _decimal(item, "test arm cost")
            for item in costs
        )

        if any(value < _ZERO for value in normalized):
            raise RecommendationError("Test arm costs must not be negative")

        if parsed_arm_price is not None and any(
            value != parsed_arm_price for value in normalized
        ):
            raise RecommendationError(
                "Proposed arm costs conflict with the request's stated price"
            )

        costs = (normalized[0], normalized[1])

    elif parsed_arm_price is not None:
        costs = (parsed_arm_price, parsed_arm_price)
        parsed = True

    elif proposal.one_time_fees_usd is None and parsed_fee is None:
        return None, _ZERO, False

    else:
        raise RecommendationError(
            "A test fee is specified but both arm media costs are unavailable"
        )

    return costs, fees, parsed


def _parse_per_arm_price(question: str) -> Decimal | None:
    matches = {
        _parse_money(match.group(1))
        for match in _PER_ARM_PRICE.finditer(question)
    }

    if len(matches) > 1:
        raise RecommendationError(
            "Request gives conflicting per-arm test prices"
        )

    return next(iter(matches)) if matches else None


def _parse_one_time_fee(question: str) -> Decimal | None:
    matches: set[Decimal] = set()

    for match in _ONE_TIME_FEE.finditer(question):
        raw = match.group(1) or match.group(2)

        if raw:
            matches.add(_parse_money(raw))

    if len(matches) > 1:
        raise RecommendationError("Request gives conflicting one-time test fees")

    return next(iter(matches)) if matches else None


def _testing_allowance(evidence: CaseEvidence) -> Decimal | None:
    matches = list(_TESTING_ALLOWANCE.finditer(evidence.brief.text))

    if len(matches) > 1:
        raise RecommendationError("Campaign brief has multiple testing allowances")

    return _parse_money(matches[0].group(1)) if matches else None


_SLOT_IDEAS = (
    re.compile(r"\btest that (?P<idea>[^.?!]+)[.?!]", re.I),
    re.compile(r"\bto try (?P<idea>an? [^.?!]+)[.?!]", re.I),
    re.compile(r"\bcan \w+ (?P<idea>put [^.?!]+?) and have a result\b", re.I),
    re.compile(r"\bA/B design for (?P<idea>an? [^.?!]+)[.?!]", re.I),
    re.compile(r"\bthe (?P<idea>[\w-]+ opening) test\b", re.I),
    re.compile(r"\bmeaningful (?P<idea>[\w-]+) test\b", re.I),
)


def _suggest_signed_slot_test(request, evidence, allocation, metrics):
    """Price and date the requested test from the signed placement note."""
    for item in allocation.allocations:
        scope = next(
            s for s in evidence.scopes if str(s.scope.get("scope_id")) == item.scope_id
        )
        for limit in current_ad_limits(
            scope.ad_limits, item.scope_id, item.ad_variant_id, request.as_of,
        ):
            slots = signed_test_slots(str(limit.get("reason") or ""), request.as_of.year)
            deadline = month_day(request.question, request.as_of.year)
            if not slots or deadline is None:
                continue
            slot = _best_slot(slots, deadline, allocation.unallocated_budget_usd)
            idea = next(
                (found["idea"] for p in _SLOT_IDEAS
                 if (found := p.search(request.question))),
                "the change the request describes",
            )
            placement = next(
                p for p in metrics.placements
                if (p.scope_id, p.ad_variant_id) == (item.scope_id, item.ad_variant_id)
            )
            action, test = _single_change_test(
                request,
                placement,
                element="requested creative cue",
                change=f"Test one edit, and nothing else: {idea}.",
                arm=f"{item.ad_variant_id} with the requested cue",
                held=("Same offer, CTA, destination, and all other creative elements",),
                reason="No completed test isolates this change.",
                extra_sources=(str(limit["limit_id"]),),
            )
            return action, replace(
                test,
                arm_costs_usd=(slot.arm_cost_usd, slot.arm_cost_usd),
                one_time_fees_usd=slot.fee_usd,
                sample_size_per_arm=slot.needed_per_arm,
                slot=slot,
                result_deadline=deadline,
            )
    return None, None


def _best_slot(slots, deadline: date, available: Decimal) -> TestSlot:
    """Prefer slots that work, then the larger sample."""
    return max(
        slots,
        key=lambda s: (
            s.has_sample and s.result_on <= deadline and s.total_usd <= available,
            s.needed_per_arm,
        ),
    )


def _slot_timing(slot: TestSlot, deadline: date) -> dict[str, object]:
    return {
        "estimated_delivery_days": slot.delivery_days,
        "estimated_reporting_days": slot.review_days,
        "estimated_total_days": slot.delivery_days + slot.review_days,
        "sample_size_per_arm": slot.needed_per_arm,
        "available_sample_per_arm": slot.available_per_arm,
        "starts_on": slot.starts_on.isoformat(),
        "result_on": slot.result_on.isoformat(),
        "result_deadline": deadline.isoformat(),
        "fits_deadline": slot.result_on <= deadline,
    }


def _slot_note(request, evidence, allocation, proposal) -> str:
    """Say whether a signed test slot works and, if not, what would have to change."""
    available, deadline = allocation.unallocated_budget_usd, proposal.result_deadline
    slots = next(
        found
        for scope in evidence.scopes for limit in scope.ad_limits
        if proposal.slot in (found := signed_test_slots(
            str(limit.get("reason") or ""), request.as_of.year))
    )

    def problems(slot: TestSlot) -> list[str]:
        result = []
        if slot.total_usd > available:
            result.append(
                f"it costs ${_format_money(slot.total_usd)} and "
                f"${_format_money(available)} is left, so it is "
                f"${_format_money(slot.total_usd - available)} short"
            )
        if slot.result_on > deadline:
            result.append(
                f"it reports on {slot.result_on.isoformat()}, after "
                f"{deadline.isoformat()}"
            )
        if not slot.has_sample:
            result.append(
                f"it has {slot.available_per_arm} people per arm and needs "
                f"{slot.needed_per_arm}"
            )
        return result

    def name(slot: TestSlot) -> str:
        return "The signed test slot" if slot.name == "test" else f"The {slot.name} slot"

    notes = []
    for slot in sorted(slots, key=lambda s: s != proposal.slot):
        issues = problems(slot)
        notes.append(
            f"{name(slot)} does not work: {'; '.join(issues)}."
            if issues else
            f"{name(slot)} works: {slot.needed_per_arm} people per arm for "
            f"${_format_money(slot.total_usd)}, with "
            f"${_format_money(available - slot.total_usd)} to spare and results on "
            f"{slot.result_on.isoformat()}."
        )
    if all(problems(slot) for slot in slots):
        notes.append("Defer the test until that changes. The rollout is unaffected.")
    return " ".join(notes)


def _suggest_new_creative(request, evidence, allocation, metrics):
    """Write a brief for a new still when the client asks for one."""
    brief = new_creative_brief(request, evidence, allocation)
    placement = _test_placement(request, evidence, allocation, metrics)
    if brief is None or placement is None:
        return None, None
    _, test = _single_change_test(
        request,
        placement,
        element="still image",
        change=brief.text,
        arm="new still from this brief",
        held=("Same copy, CTA, offer, and destination",),
        extra_sources=brief.source_ids,
    )
    return CreativeAction(
        ad_variant_id=None,
        element="new still-image brief",
        proposed_change=brief.text,
        source_ids=(*_placement_sources(placement), *brief.source_ids),
        reference=brief.reference,
        reason=brief.reason,
        source_id=brief.source_ids[0],
    ), test


def _suggest_video_opening_test(
    request: MarketingRequest,
    evidence: CaseEvidence,
    metrics: MetricAnalysis,
    allocation: BudgetAllocation,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    question = request.question

    if not _ACTION_TERMS.search(question) or not _TIMESTAMP_TERMS.search(question):
        return None, None

    eligible_placements = {
        (placement.scope_id, placement.ad_variant_id)
        for placement in metrics.placements
    }
    funded = {
        (item.scope_id, item.ad_variant_id) for item in allocation.allocations
    } or set(_nearly_funded(request, evidence, allocation, metrics))
    if funded:
        # A follow-up edit belongs on the version the plan actually runs.
        eligible_placements &= funded

    candidates = _eligible_video_segments(
        request, evidence, eligible_placements,
    )

    if not candidates:
        return None, None

    candidate = max(
        candidates,
        key=lambda item: (
            item[0],
            item[1],
            item[2],
            item[3],
        ),
    )

    _, segment_id, ad_id, scope_id, delivery_id, bounds, scope_record = candidate

    if not any(
        item[4] == delivery_id and item[5][0] < bounds[0] for item in candidates
    ):
        # The strongest segment already opens the served window.
        return None, None

    reference = (
        f"{_format_timestamp(bounds[0])}–"
        f"{_format_timestamp(bounds[1])}"
    )

    opening_segments = sorted(
        (
            item
            for item in candidates
            if item[2] == ad_id
            and item[4] == delivery_id
            and item[5][0] < bounds[0]
        ),
        key=lambda item: item[5][0],
    )

    source_ids = tuple(
        dict.fromkeys(
            (
                ad_id,
                *(item[1] for item in opening_segments),
                segment_id,
                delivery_id,
                scope_id,
            )
        )
    )

    reason = None

    opening_segment = next(
        (item for item in opening_segments if item[5][0] == 0),
        None,
    )

    if opening_segment is not None:
        selected_rate = _format_decimal(
            (candidate[0] * 100).quantize(Decimal("0.01"))
        )

        opening_rate = _format_decimal(
            (opening_segment[0] * 100).quantize(Decimal("0.01"))
        )

        reason = (
            f"The selected segment recorded {selected_rate} CTA clicks per 100 "
            f"playbacks at segment start, versus {opening_rate} in the opening "
            "segment. Segment engagement is a test cue, not proof of "
            "qualifying-outcome lift."
        )

    proposed_change = (
        "Test moving the observed video segment to the opening against the "
        "current opening; segment engagement is a test cue, not proof of "
        "qualifying-outcome lift."
    )
    comparison_arm = f"segment at {reference} moved to the opening"

    matching_ad = next(
        (
            item for item in evidence.campaign_ads
            if str(item.get("ad_id", "")) == ad_id
            and str(item.get("campaign_id", "")) == request.campaign_id
        ),
        None,
    )

    if matching_ad is not None:
        for media_path in _media_paths(matching_ad):
            asset_path = _resolve_media_asset(evidence, media_path)
            if asset_path is None:
                continue

            observation = inspect_asset_locally(asset_path) or {}
            moment = next(
                (m for m in observation.get("moments") or ()
                 if m["window"] == reference), None,
            )
            if moment is not None:
                line = f"\u201c{moment['on_screen']}\u201d"
                proposed_change = (
                    f"Open with the {moment['shot']} and the on-screen line {line}"
                )
                reason = (
                    f"The {moment['shot']} gives viewers a clear next step. "
                    "Test it up front and measure completed orders."
                )
                comparison_arm = f"{moment['shot']} with {line} first"
                break

    action = CreativeAction(
        ad_variant_id=ad_id,
        element="video opening",
        proposed_change=proposed_change,
        source_ids=source_ids,
        reference=reference,
        reason=reason,
        source_id=segment_id,
    )

    held_fixed = _held_fixed_scope(scope_record)

    held_fixed.extend(
        (
            "Same copy, CTA, and offer",
            "Equal media spend per arm",
            "Same delivery and reporting windows",
        )
    )

    proposal = ProposedComparison(
        arms=(
            "current opening",
            comparison_arm,
        ),
        varied=("opening scene",),
        held_fixed=tuple(held_fixed),
        decision_rule=_decision_rule(request),
        source_ids=source_ids,
    )

    return action, proposal


def _suggest_copy_test(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    if (
        not _ACTION_TERMS.search(request.question)
        or not _COPY_TERMS.search(request.question)
        or _TIMESTAMP_TERMS.search(request.question)
    ):
        return None, None

    requested_region = _requested_test_region(request.question)
    matching_placements = sorted(
        (
            item
            for item in metrics.placements
            if _scope_matches_test_region(item.scope, requested_region)
        ),
        key=lambda item: (item.scope_id, item.ad_variant_id),
    )
    if not matching_placements:
        return None, None

    placement = next(
        (
            candidate
            for candidate in matching_placements
            if any(
                item.scope_id == candidate.scope_id
                and item.ad_variant_id == candidate.ad_variant_id
                for item in allocation.allocations
            )
        ),
        matching_placements[0],
    )
    if placement is None:
        return None, None

    ad = next(
        (
            item
            for item in evidence.campaign_ads
            if str(item.get("ad_id", "")) == placement.ad_variant_id
        ),
        None,
    )

    if placement is None or ad is None:
        return None, None

    copy = ad.get("ad_copy")

    if not isinstance(copy, str) or not copy.strip():
        return None, None

    element, cue, match = _copy_test_direction(
        request.question, copy,
    )

    if match is None:
        return None, None

    references = [
        placement.ad_variant_id,
        placement.scope_id,
        *placement.delivery_ids,
        *placement.primary.source_ids,
        *placement.secondary.source_ids,
    ]

    source_ids = tuple(
        dict.fromkeys(source_id for source_id in references if source_id)
    )

    changed = f"{element} wording"

    proposed_change = (
        f"Test one revised {element} that makes {cue} explicit; keep the "
        "remaining copy, CTA, offer, and media unchanged."
    )

    creative = CreativeAction(
        ad_variant_id=placement.ad_variant_id,
        element=element,
        proposed_change=proposed_change,
        reference=match,
        source_ids=source_ids,
    )

    held_fixed = _held_fixed_scope(placement.scope)

    held_fixed.extend(
        (
            "Same remaining copy, CTA, offer, and media",
            "Equal media spend per arm",
            "Same delivery and reporting windows",
        )
    )

    comparison = ProposedComparison(
        arms=(
            f"current {element} ({placement.ad_variant_id})",
            f"revised {element} ({placement.ad_variant_id})",
        ),
        varied=(changed,),
        held_fixed=tuple(held_fixed),
        decision_rule=_decision_rule(request),
        source_ids=source_ids,
    )

    return creative, comparison


def _nearly_funded(request, evidence, allocation, metrics) -> list[tuple[str, str]]:
    return [
        (item.scope_id, item.ad_variant_id)
        for item in _supported_awaiting(
            allocation, _placement_clearances(request, evidence, metrics)
        )
    ]


def _test_placement(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
):
    """Pick the placement to test, honoring a requested test market.

    That is a funded one or, when none is funded, one that lacks only a
    person's creative clearance.
    """
    region = _requested_test_region(request.question)
    funded = [
        (item.scope_id, item.ad_variant_id) for item in allocation.allocations
    ] or _nearly_funded(request, evidence, allocation, metrics)
    matching = [
        item for item in metrics.placements
        if (item.scope_id, item.ad_variant_id) in funded
        and _scope_matches_test_region(item.scope, region)
    ]
    return min(
        matching,
        key=lambda item: (item.scope_id, item.ad_variant_id),
        default=None,
    )


def _placement_sources(placement) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            (
                placement.ad_variant_id,
                placement.scope_id,
                *placement.delivery_ids,
                *placement.primary.source_ids,
                *placement.secondary.source_ids,
            )
        )
    )


def _single_change_test(
    request: MarketingRequest,
    placement,
    *,
    element: str,
    change: str,
    arm: str,
    held: Sequence[str],
    reason: str | None = None,
    extra_sources: Sequence[str] = (),
) -> tuple[CreativeAction, ProposedComparison]:
    sources = tuple(
        dict.fromkeys((*_placement_sources(placement), *extra_sources))
    )
    action = CreativeAction(
        ad_variant_id=placement.ad_variant_id,
        element=element,
        proposed_change=change,
        source_ids=sources,
        reason=reason,
    )
    test = ProposedComparison(
        arms=(f"current {placement.ad_variant_id}", arm),
        varied=(element,),
        held_fixed=(
            *_held_fixed_scope(placement.scope),
            *held,
            "Equal media spend per arm",
            "Same delivery and reporting windows",
        ),
        decision_rule=_decision_rule(request),
        source_ids=sources,
    )
    return action, test


def _client_idea(question: str) -> str | None:
    """Return the edit the client asks about, quoted from the request."""
    draft = _DRAFT_QUESTION.search(question)
    if draft is not None:
        return " ".join(draft.group("idea").split())
    if _KEEP_REQUEST.search(question):
        ideas = [
            item for item in _IDEA_QUESTION.finditer(question)
            if not _KEEP_REQUEST.search(item.group("idea"))
        ]
        if ideas:
            return " ".join(ideas[0].group("idea").split()) + "?"
    return None


def _suggest_client_idea(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    """Turn the client's own open creative question into a one-variable test."""
    idea = _client_idea(request.question)
    placement = _test_placement(request, evidence, allocation, metrics)
    if idea is None or placement is None:
        return None, None
    return _requested_change(
        request, placement, f"Test one edit that answers this and nothing else: {idea}",
    )


def _suggest_requested_test(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    """Design the test the client instructs us to propose."""
    match = _TEST_INSTRUCTION.search(request.question)
    placement = _test_placement(request, evidence, allocation, metrics)
    if match is None or placement is None:
        return None, None
    purpose = re.search(
        r"\b(?P<link>that|to|of|for)\s+(?P<purpose>.+?)(?:\s+and specify\b.*)?$",
        " ".join(match.group("idea").split()),
    )
    if purpose is None or re.match(
        r"(?:follow-up|useful|clean)\b", match.group("idea"), re.IGNORECASE
    ):
        return _single_change_test(
            request,
            placement,
            element="first line of copy",
            change=(
                "Test one revised first line that states the qualifying action "
                f"({request.success_event.replace('_', ' ')}) before the benefit."
            ),
            arm=f"{placement.ad_variant_id} with a revised first line",
            held=("Same remaining copy, CTA, offer, and media",),
            reason="No completed test isolates this line.",
        )
    goal = purpose.group("purpose")
    return _requested_change(
        request,
        placement,
        f"Test one edit, and nothing else, so the ad {goal}."
        if purpose.group("link") == "that"
        else f"Test one edit, and nothing else, for this goal: {goal}.",
    )


def _requested_change(
    request: MarketingRequest, placement, change: str,
) -> tuple[CreativeAction, ProposedComparison]:
    return _single_change_test(
        request,
        placement,
        element="requested creative cue",
        change=change,
        arm=f"{placement.ad_variant_id} with the requested cue",
        held=("Same offer, CTA, destination, and all other creative elements",),
        reason=(
            "No completed test isolates this change, so it cannot affect "
            "today's allocation."
        ),
    )


def _suggest_named_copy_test(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    """Use a copy test only when the request names which line to change."""
    action, test = _suggest_copy_test(request, evidence, allocation, metrics)
    if action is None or action.element == "copy sentence":
        return None, None
    return action, test


def _suggest_clean_retest(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    """Repeat a test whose assignment audit failed, on one clean roster."""
    for comparison in evidence.comparisons:
        defect = _assignment_defect(comparison.assignments)
        changes = _recorded_changes(comparison.assignments)
        if defect is None or not changes:
            continue
        ids = {
            str(item.get("delivery_id", "")): str(item.get("arm_id", ""))
            for item in comparison.assignments
        }
        treatment = next(
            (
                item for item in metrics.placements
                if any(
                    _recorded_changes(
                        [a for a in comparison.assignments
                         if str(a.get("delivery_id")) == key]
                    )
                    for key in item.delivery_ids if key in ids
                )
            ),
            None,
        )
        if treatment is None:
            continue
        return _single_change_test(
            request,
            treatment,
            element="opening line",
            change=(
                f"Repeat the test of {treatment.ad_variant_id}'s added line on one "
                "roster randomized before launch, with no refill audience."
            ),
            arm=f"{treatment.ad_variant_id} with the added line",
            held=(
                "One deduplicated roster with exclusive arms",
                "Same original body copy, CTA, offer, and media",
            ),
            reason=f"{comparison.comparison_id} cannot credit the line: {defect}",
            extra_sources=(comparison.comparison_id,),
        )
    return None, None


def _suggest_isolating_followup(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction | None, ProposedComparison | None]:
    """Separate two elements that a completed test changed together."""
    if not _ACTION_TERMS.search(request.question):
        return None, None
    placement = _test_placement(request, evidence, allocation, metrics)
    if placement is None:
        return None, None
    completed = {
        item.comparison_id for item in metrics.comparisons if item.completed
    }
    for comparison in evidence.comparisons:
        if comparison.comparison_id not in completed:
            continue
        for change in _recorded_changes(comparison.assignments):
            pair = _CHANGED_PAIR.search(f"{change}.")
            if pair is None:
                continue
            first, second = pair.group("first").strip(), pair.group("second").strip()
            words = {word[:4] for word in re.findall(r"[a-z]{3,}", request.question.lower())}
            # Isolate the element the client is making a claim about.
            overlap = [
                sum(word[:4] in words for word in re.findall(r"[a-z]{3,}", text.lower()))
                for text in (first, second)
            ]
            if overlap[1] > overlap[0]:
                first, second = second, first
            return _single_change_test(
                request,
                placement,
                element=first,
                change=(
                    f"Make one version of {placement.ad_variant_id} that changes "
                    f"only the {first}; keep the {second} and everything else as "
                    "served."
                ),
                arm=f"{placement.ad_variant_id} with only the {first} changed",
                held=(f"Same {second}", "Same caption, CTA, and offer"),
                reason=(
                    f"{comparison.comparison_id} changed the {first} and the "
                    f"{second} together, so it cannot credit either one."
                ),
                extra_sources=(comparison.comparison_id,),
            )
    return None, None


def _zero_count_test(
    request: MarketingRequest,
    evidence: CaseEvidence,
    metrics: MetricAnalysis,
    ad_id: str,
) -> tuple[CreativeAction | None, ProposedComparison | None, str]:
    """Apply an account rule that ties a follow-up test to a settled zero."""
    placements = [
        item for item in metrics.placements if item.ad_variant_id == ad_id
    ]
    if not placements:
        return None, None, (
            f"No follow-up test is recommended: {ad_id} has no eligible current "
            "cohort."
        )
    unsettled = [
        item for item in placements
        if item.outcome_count is None or item.primary.status in {
            "pending", "partial_window",
        }
    ]
    if unsettled:
        return None, None, (
            f"No follow-up test is recommended for {ad_id} yet: its qualifying "
            "count has not settled, and a missing count is not a zero."
        )
    zero = [item for item in placements if item.outcome_count == 0]
    if len(zero) != len(placements):
        total = sum(item.outcome_count or 0 for item in placements)
        return None, None, (
            f"No follow-up test is recommended for {ad_id}: its settled count "
            f"is {total}, not zero."
        )
    placement = min(zero, key=lambda item: item.scope_id)
    action, test = _single_change_test(
        request,
        placement,
        element="first line of copy",
        change=(
            "Test one revised first line that states the qualifying action "
            f"({request.success_event.replace('_', ' ')}) before the benefit."
        ),
        arm=f"{ad_id} with a revised first line",
        held=("Same remaining copy, CTA, offer, and media",),
        reason=f"The current {ad_id} cohort settled at zero qualifying outcomes.",
    )
    return action, test, (
        f"{ad_id} settled at a measured zero, which meets the account's "
        "condition for a follow-up creative test."
    )


def _peer_creative_idea(
    request: MarketingRequest, evidence: CaseEvidence,
) -> CreativeAction | None:
    """Borrow one structural idea from the named peer's own copy."""
    if not _PEER_IDEA.search(request.question):
        return None
    question = request.question.casefold()
    for ad in sorted(evidence.campaign_ads, key=lambda item: str(item.get("ad_id"))):
        brand = str(ad.get("brand") or "").strip()
        copy = str(ad.get("ad_copy") or "").strip()
        if (
            str(ad.get("ad_source", "")).lower() != "peer"
            or not brand
            or brand.casefold() not in question
            or not copy
        ):
            continue
        line = re.split(r"(?<=[.!?])\s+|\n", copy)[0].strip()
        return CreativeAction(
            ad_variant_id=None,
            element="peer-inspired opening line",
            proposed_change=(
                f"Draft a client-approved opening that plays the same role as "
                f"{brand}'s first line, using only the client's own offer and facts."
            ),
            source_ids=(str(ad["ad_id"]),),
            reference=line,
            reason=(
                f"{brand}'s copy opens this way. It is an idea to test, not a "
                "performance benchmark."
            ),
            source_id=str(ad["ad_id"]),
        )
    return None


def _hypothesis_test(
    request: MarketingRequest, action: CreativeAction,
) -> ProposedComparison:
    """Give a model's edit idea the same decision rule as any other test."""
    return ProposedComparison(
        arms=(
            f"current {action.ad_variant_id}",
            f"{action.ad_variant_id} with the proposed edit",
        ),
        varied=(action.element,),
        held_fixed=(
            "Same audience and placement",
            "Same offer and all other creative elements",
            "Equal media spend per arm",
            "Same delivery and reporting windows",
        ),
        decision_rule=_decision_rule(request),
        source_ids=action.source_ids,
        report_unknown_timing=False,
    )


def _placement_clearances(
    request: MarketingRequest,
    evidence: CaseEvidence,
    metrics: MetricAnalysis,
) -> list[CreativeClearance]:
    return [
        clearance
        for placement in metrics.placements
        if (
            clearance := assess_creative_clearance(
                request, evidence, placement.scope_id, placement.ad_variant_id,
            )
        ) is not None
    ]


def _model_test(
    request: MarketingRequest, metrics: MetricAnalysis, item: Mapping[str, object],
) -> ProposedComparison:
    """Build a two-arm test from a checked model proposal.

    The decision rule stays the code's own, so both client metrics always apply.
    """
    placement = next(
        p for p in metrics.placements
        if (p.scope_id, p.ad_variant_id) == (item["scope_id"], item["ad_id"])
    )
    _, test = _single_change_test(
        request, placement, element=str(item["changed_element"]),
        change=str(item["new_version"]), arm=str(item["new_version"]),
        held=tuple(str(value) for value in item["held_fixed"]),
    )
    return replace(test, report_unknown_timing=False)


def _result_based_actions(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    metrics: MetricAnalysis,
) -> list[CreativeAction]:
    """Name the exact creative detail to keep in each funded ad, and why.

    Only catalog facts are used: copy, button, and asset. The reason always says
    whether the result belongs to that detail or to the whole ad.
    """
    ads = _all_ads(evidence)
    placements = {(p.scope_id, p.ad_variant_id): p for p in metrics.placements}
    isolated = {
        arm: _is_single_change(comparison)
        for comparison in metrics.comparisons if comparison.completed
        for arm in {
            str(row.get("ad_id") or "") for side in comparison.arms
            for row in side.assignments
        }
    }
    actions: dict[str, CreativeAction] = {}
    for item in allocation.allocations:
        chosen = placements[(item.scope_id, item.ad_variant_id)]
        rivals = [
            p for p in metrics.placements
            if p.scope_id == item.scope_id and p.ad_variant_id != item.ad_variant_id
            and p.primary.status == "confirmed" and p.outcome_count
        ]
        if item.ad_variant_id in actions or not rivals or not chosen.outcome_count:
            continue
        rival = min(rivals, key=lambda p: p.measured_spend_usd / p.outcome_count)
        detail = _distinct_detail(ads[item.ad_variant_id], ads[rival.ad_variant_id])
        if detail is None:
            continue
        element, change, reference = detail
        region = chosen.scope.get("region") or item.scope_id

        def result(p) -> str:
            each = _format_money(p.measured_spend_usd / p.outcome_count)
            rate = p.secondary.value
            return (
                f"${each} per qualifying outcome ({p.outcome_count} from "
                f"${_format_money(p.measured_spend_usd)})"
                + (
                    f", {request.secondary_metric.replace('_', ' ')} "
                    f"{_format_decimal(rate)}%" if rate is not None else ""
                )
            )

        actions[item.ad_variant_id] = CreativeAction(
            ad_variant_id=item.ad_variant_id,
            element=element,
            proposed_change=change,
            source_ids=tuple(dict.fromkeys(
                (*_placement_sources(chosen), rival.ad_variant_id)
            )),
            reference=reference,
            reason=(
                f"In {region}, {item.ad_variant_id}: {result(chosen)}; "
                f"{rival.ad_variant_id}: {result(rival)}. "
                + (
                    "The completed test changed one thing, so this difference "
                    "supports that change for this audience."
                    if isolated.get(item.ad_variant_id) else
                    "The result belongs to the whole ad. It does not prove that "
                    "this detail caused it."
                )
            ),
            source_id=item.ad_variant_id,
        )
    return list(actions.values())[:2]


# A question about where to spend is not a request for creative advice.
_ASKS_ABOUT_CREATIVE = re.compile(
    r"\bwhich (?:\w+ )?(?:creative|version|cut|variant)\b"
    r"|\bcredits? (?:one|a single|the) creative\b"
    r"|\b(?:revise|change|refresh|edit) the (?:next |current )?(?:creative|ad|copy)\b"
    r"|\bcreative edit\b|\bwhat should (?:stay|carry|remain|change)\b",
    re.I,
)


def _is_single_change(comparison) -> bool:
    changes = {
        str(row.get("changed_element") or "") for arm in comparison.arms
        for row in arm.assignments
    }
    return any(_ONE_CHANGE.search(text) for text in changes)


_ONE_CHANGE = re.compile(r"\bonly (?:planned )?(?:change|difference)\b|\bonly the\b", re.I)


def _distinct_detail(
    ad: Mapping[str, object], rival: Mapping[str, object],
) -> tuple[str, str, str | None] | None:
    """Find the first catalog detail that the funded ad does not share."""
    own = [line.strip() for line in str(ad.get("ad_copy") or "").splitlines() if line.strip()]
    other = {line.strip() for line in str(rival.get("ad_copy") or "").splitlines()}
    line = next((text for text in own if text not in other), None)
    if line is not None:
        where = "opening copy line" if line == own[0] else "copy line"
        return where, f"Keep this {where} unchanged: \u201c{line}\u201d", line
    media = _media_paths(ad)
    if media and media != _media_paths(rival):
        kind = "video" if media[0].endswith(".mp4") else "still image"
        return kind, f"Keep this {kind} with its current caption.", media[0]
    cta = str(ad.get("cta") or "").strip()
    if cta and cta != str(rival.get("cta") or "").strip():
        return "call to action", f"Keep the \u201c{cta}\u201d button.", None
    return None


def _separate_bundled_changes(
    request: MarketingRequest,
    allocation: BudgetAllocation,
    comparison_records: Sequence[Mapping[str, object]],
) -> ProposedComparison | None:
    """After a test that changed several things, propose testing one of them."""
    done = next(
        (c for c in comparison_records
         if c.get("status") == "analyzed" and len(c.get("varied") or ()) > 1),
        None,
    )
    if done is None or not allocation.allocations:
        return None
    funded = allocation.allocations[0]
    placement = next(
        p for p in allocation.metrics.placements
        if (p.scope_id, p.ad_variant_id) == (funded.scope_id, funded.ad_variant_id)
    )
    first, *others = [str(value) for value in done["varied"]]
    _, test = _single_change_test(
        request, placement, element=first, change=first,
        arm=f"{funded.ad_variant_id} without this one change",
        held=(*(f"Same on both arms: {value}" for value in others),
              "Same offer, destination, and all other creative elements"),
        extra_sources=(str(done["comparison_id"]),),
    )
    return replace(test, report_unknown_timing=False)


def _clearance_actions(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    clearances: Sequence[CreativeClearance],
) -> list[CreativeAction]:
    """Tell the client which served detail earns the booking."""
    actions = []
    scopes = {str(item.scope.get("scope_id", "")): item for item in evidence.scopes}
    for item in allocation.allocations:
        key = (item.scope_id, item.ad_variant_id)
        scope = scopes[item.scope_id]
        rule = render_rule(request, scope, item.ad_variant_id)
        if rule is not None:
            actions.append(
                CreativeAction(
                    ad_variant_id=item.ad_variant_id,
                    element="approved render",
                    proposed_change=f"Follow the signed artwork clearance: {rule[0]}",
                    source_ids=(item.ad_variant_id, rule[1]),
                    source_id=rule[1],
                )
            )
        clearance = next(
            (c for c in clearances if (c.scope_id, c.ad_variant_id) == key), None,
        )
        if clearance is None or clearance.status != STATUS_MET:
            continue
        actions.append(
            CreativeAction(
                ad_variant_id=item.ad_variant_id,
                element="approved creative",
                proposed_change=(
                    "Run this version as served and keep the detail the "
                    "placement approval depends on."
                ),
                source_ids=tuple(
                    dict.fromkeys(
                        (item.ad_variant_id, clearance.requirement.source_id)
                    )
                ),
                reference=clearance.reference
                or _served_reference(evidence, scope, item.ad_variant_id),
                reason=f"{clearance.detail} Requirement: {clearance.requirement.text}",
                source_id=clearance.requirement.source_id,
            )
        )
    if not allocation.allocations:
        actions.extend(_awaiting_actions(evidence, allocation, clearances, scopes))
    return actions


def _supported_awaiting(
    allocation: BudgetAllocation, clearances: Sequence[CreativeClearance],
) -> list[CreativeClearance]:
    """Placements that lack only a person's clearance and have AI support."""
    return [
        item for item in clearances
        if item.status == STATUS_AWAITING
        and item.ai_supports is True
        and allocation.constraints[(item.scope_id, item.ad_variant_id)].reasons
        == (f"creative_requirement_{STATUS_AWAITING}",)
    ]


def _awaiting_actions(evidence, allocation, clearances, scopes) -> list[CreativeAction]:
    return [
        CreativeAction(
            ad_variant_id=item.ad_variant_id,
            element="creative clearance",
            proposed_change=(
                "Have a named person confirm this version against the signed "
                "requirement, then rerun the plan. Every other funding check passes."
            ),
            source_ids=tuple(
                dict.fromkeys((item.ad_variant_id, item.requirement.source_id))
            ),
            reference=_served_reference(
                evidence, scopes[item.scope_id], item.ad_variant_id
            ),
            reason=f"{item.detail} Requirement: {item.requirement.text}",
            source_id=item.requirement.source_id,
        )
        for item in _supported_awaiting(allocation, clearances)
    ]


def _served_reference(evidence, scope, ad_id: str) -> str | None:
    window = played_window(scope, ad_id)
    if window is not None:
        return f"{_format_timestamp(window[0])}\u2013{_format_timestamp(window[1])}"
    ad = _all_ads(evidence).get(ad_id, {})
    paths = _media_paths(ad)
    if paths:
        return paths[0]
    copy = str(ad.get("ad_copy") or "").strip()
    return copy.splitlines()[0].strip() if copy else None


def _copy_test_direction(
    question: str,
    copy: str,
) -> tuple[str, str, str | None]:
    if re.search(r"\bworkspace prompt\b|\btext-only\b", question, re.IGNORECASE):
        match = re.search(
            r"[^.!?]*(?:workspace|announcement|channel)[^.!?]*[.!?]?",
            copy,
            re.IGNORECASE,
        )
        return (
            "workspace prompt",
            "a text-only first-announcement prompt",
            match.group(0).strip() if match else copy.strip(),
        )

    if re.search(r"\bcompatibility\b|\bphone model\b", question, re.IGNORECASE):
        match = re.search(
            r"[^.!?]*(?:compatib|phone model|device)[^.!?]*[.!?]?",
            copy,
            re.IGNORECASE,
        )
        return (
            "compatibility lead",
            "device compatibility before colour choice",
            match.group(0).strip() if match else copy.strip(),
        )

    # "Book the rollout" is a spending instruction, not a creative cue.
    if re.search(r"\bbooking cue\b", question, re.IGNORECASE):
        match = re.search(
            r"[^.!?]*(?:book|booking|test drive|dealer)[^.!?]*[.!?]?",
            copy,
            re.IGNORECASE,
        )
        return (
            "booking cue",
            "a clear booking action",
            match.group(0).strip() if match else copy.strip(),
        )

    if re.search(r"\b(?:verification|verify)\b", question, re.IGNORECASE):
        pattern = re.compile(
            r"[^.!?]*(?:check|verif|confirm|expected output)[^.!?]*[.!?]?",
            re.IGNORECASE,
        )

        match = pattern.search(copy)

        if match:
            return (
                "verification sentence",
                "the required verification step",
                match.group(0).strip(),
            )

        return (
            "verification sentence",
            "the required verification step",
            None,
        )

    if re.search(r"\bdelivery\b", question, re.IGNORECASE):
        pattern = re.compile(
            r"[^.!?]*(?:deliver|delivery|ship|shipping)[^.!?]*[.!?]?",
            re.IGNORECASE,
        )

        match = pattern.search(copy)

        if match:
            return (
                "delivery message",
                "the approved delivery terms",
                match.group(0).strip(),
            )

        return (
            "delivery message",
            "the client-approved delivery terms",
            None,
        )

    if re.search(r"\bheadline\b", question, re.IGNORECASE):
        pattern = re.compile(r"^[^.!?\n]+")
        match = pattern.search(copy.strip())

        return (
            "headline",
            "the requested headline change",
            match.group(0).strip() if match else None,
        )

    pattern = re.compile(r"[^.!?]+[.!?]?", re.DOTALL)
    match = pattern.search(copy.strip())

    return (
        "copy sentence",
        "the requested message change",
        match.group(0).strip() if match else None,
    )


def _visual_production_actions(
    request: MarketingRequest,
    evidence: CaseEvidence,
    metrics: MetricAnalysis,
) -> tuple[CreativeAction, ...]:
    results: list[CreativeAction] = []
    seen_ad_ids: set[str] = set()
    for placement in sorted(
        metrics.placements,
        key=lambda item: (item.scope_id, item.ad_variant_id),
    ):
        ad_id = placement.ad_variant_id
        if ad_id in seen_ad_ids:
            continue
        seen_ad_ids.add(ad_id)
        assessment = assess_visual_production_rule(
            request,
            evidence,
            ad_id,
        )
        if assessment is None:
            continue
        results.append(
            CreativeAction(
                ad_variant_id=ad_id,
                element=assessment.element,
                proposed_change=assessment.proposed_change,
                source_ids=(ad_id,),
                reference=assessment.reference,
                reason=assessment.reason,
                source_id=ad_id,
            )
        )
    return tuple(results)


def _requested_test_region(question: str) -> str | None:
    match = re.search(
        r"\btest slot in\s+(?P<region>[^,.;]+?)\s+"
        r"(?:using|with|after|from)\b",
        question,
        re.IGNORECASE,
    )
    return match.group("region").strip() if match else None


def _scope_matches_test_region(
    scope: Mapping[str, object],
    requested_region: str | None,
) -> bool:
    if requested_region is None:
        return True
    actual_region = str(scope.get("region", "")).strip()
    return actual_region.casefold() == requested_region.casefold()


def _suggest_keep_actions(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
) -> list[CreativeAction]:
    if not _KEEP_REQUEST.search(request.question) or not _CREATIVE_TERMS.search(
        request.question
    ):
        return []

    ads = {
        str(ad.get("ad_id", "")): ad
        for ad in evidence.campaign_ads
        if ad.get("ad_id")
    }

    actions = []

    for allocation_item in allocation.allocations:
        ad = ads.get(allocation_item.ad_variant_id)

        if ad is None:
            continue

        placement = next(
            (
                item
                for item in allocation.metrics.placements
                if item.ad_variant_id == allocation_item.ad_variant_id
                and item.scope_id == allocation_item.scope_id
            ),
            None,
        )

        if placement is None:
            continue

        source_ids = tuple(
            dict.fromkeys(
                (
                    allocation_item.ad_variant_id,
                    allocation_item.scope_id,
                    *placement.primary.source_ids,
                    *placement.secondary.source_ids,
                )
            )
        )

        actions.append(
            CreativeAction(
                ad_variant_id=allocation_item.ad_variant_id,
                element="current creative",
                proposed_change=(
                    "Keep the current creative for this funded placement; this "
                    "recommendation relies on placement metrics and does not "
                    "attribute lift to an untested creative element."
                ),
                reference=None,
                source_ids=source_ids,
            )
        )

    return actions


def _eligible_video_segments(
    request: MarketingRequest,
    evidence: CaseEvidence,
    eligible_placements: set[tuple[str, str]],
) -> list[
    tuple[
        Decimal,
        str,
        str,
        str,
        str,
        tuple[int, int],
        Mapping[str, object],
    ]
]:
    result = []

    for scope in evidence.scopes:
        scope_id = str(scope.scope.get("scope_id", ""))

        if not _is_eligible(scope.scope.get("eligible")):
            continue

        for delivery in scope.deliveries:
            delivery_id = str(delivery.delivery.get("delivery_id", ""))
            ad_id = str(delivery.ad.get("ad_id", ""))

            if (scope_id, ad_id) not in eligible_placements:
                continue

            if str(delivery.ad.get("campaign_id", "")) != request.campaign_id:
                continue

            if _record_date(
                delivery.delivery.get("delivery_date"),
                "delivery_date",
                delivery_id,
            ) > request.as_of:
                continue

            video_exists = any(
                Path(path).suffix.lower() in {".mp4", ".mov", ".m4v"}
                and _resolve_media_asset(evidence, path) is not None
                for path in _media_paths(delivery.ad)
            )

            if not video_exists:
                continue

            for report in delivery.video_segments:
                record = report.record
                segment_id = _report_source_id(record)

                if _record_date(
                    record.get("reported_on"),
                    "reported_on",
                    segment_id,
                ) > request.as_of:
                    continue

                bounds = _segment_bounds(record)

                clicks = _nonnegative_int(
                    record.get("cta_clicks"), "cta_clicks",
                )

                starts = _nonnegative_int(
                    record.get("playbacks_at_start"),
                    "playbacks_at_start",
                )

                if bounds is None or clicks <= 0 or starts <= 0:
                    continue

                result.append(
                    (
                        Decimal(clicks) / Decimal(starts),
                        segment_id,
                        ad_id,
                        scope_id,
                        delivery_id,
                        bounds,
                        scope.scope,
                    )
                )

    return result


def _evidence_rationale_notes(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
) -> list[str]:
    """Add concise, source-grounded explanations for material decisions."""
    notes = []
    selected = sorted({
        (item.scope_id, item.ad_variant_id)
        for item in allocation.allocations
    })

    for scope_item in evidence.scopes:
        scope = scope_item.scope
        scope_id = str(scope.get("scope_id") or "")
        region = str(scope.get("region") or "").strip()
        label = f"{region} ({scope_id})" if region else scope_id

        eligible = scope.get("eligible")
        if eligible is False or eligible == 0 or str(eligible).lower() in {
            "false", "no", "0"
        }:
            notes.append(
                f"{label} was excluded because its audience scope is ineligible."
            )

        cap = scope.get("max_spend_usd")
        if cap is not None:
            try:
                if _decimal(cap, "scope cap") == _ZERO and scope_id:
                    notes.append(
                        f"{label} has a zero-dollar spend cap and cannot receive funding."
                    )
            except (TypeError, ValueError):
                pass

    placements = allocation.metrics.placements

    for scope_id, ad_id in selected:
        chosen = next(
            (p for p in placements
             if p.scope_id == scope_id and p.ad_variant_id == ad_id),
            None,
        )
        if chosen is None:
            continue

        if (
            request.uses_full_budget_reservations
            and chosen.reservation_price_usd is not None
            and chosen.projected_outcome_count is not None
            and chosen.contribution_per_outcome_usd is not None
            and chosen.reservation_source_id is not None
        ):
            incentive = request.incentive_cost_usd or _ZERO
            notes.append(
                f"{ad_id} has {chosen.outcome_count} settled qualifying outcomes "
                f"from ${_format_decimal(chosen.measured_spend_usd)} historical "
                f"spend; the ${_format_decimal(chosen.reservation_price_usd)} "
                f"signed reservation projects {chosen.projected_outcome_count} "
                f"whole outcomes at ${_format_decimal(chosen.contribution_per_outcome_usd)} "
                f"contribution less ${_format_decimal(incentive)} incentive each, "
                f"for projected net value ${_format_decimal(chosen.primary.value)} "
                f"after media (source {chosen.reservation_source_id})."
            )

        if request.uses_block_bookings and chosen.projected_outcome_count is not None:
            rivals = [
                f"{p.ad_variant_id} projects {p.projected_outcome_count} at "
                f"${_format_decimal(p.reservation_price_usd)}"
                for p in placements
                if p is not chosen and p.projected_outcome_count is not None
            ]
            notes.append(
                f"{ad_id} has {chosen.outcome_count} settled outcomes from "
                f"${_format_decimal(chosen.measured_spend_usd)}; its signed "
                f"${_format_decimal(chosen.reservation_price_usd)} block projects "
                f"{chosen.projected_outcome_count} whole outcomes"
                + (f", while {'; '.join(rivals)}." if rivals else ".")
            )

        metric = chosen.secondary
        if metric.status == "confirmed" and metric.value is not None:
            unit = "%" if metric.unit.lower() in {"percent", "percentage", "%"} else metric.unit
            value = f"{_format_decimal(metric.value)}{unit}"
            if metric.numerator is not None and metric.denominator is not None:
                value += f" ({metric.numerator}/{metric.denominator})"

            if metric.meets_limit is True:
                notes.append(
                    f"{ad_id} passed {metric.name.replace("_", " ")} in {scope_id} at {value}, "
                    f"meeting the {request.secondary_operator} "
                    f"{_format_decimal(request.secondary_limit_pct)}% limit."
                )

        failed_candidates = sorted(
            (
                p for p in placements
                if p.scope_id == scope_id
                and p.ad_variant_id != ad_id
                and p.secondary.status == "confirmed"
                and p.secondary.meets_limit is False
            ),
            key=lambda p: (
                p.outcome_count is not None,
                p.outcome_count if p.outcome_count is not None else -1,
            ),
            reverse=True,
        )
        for failed in failed_candidates[:2]:
            other = failed.secondary
            unit = "%" if other.unit.lower() in {"percent", "percentage", "%"} else other.unit
            value = (
                f"{_format_decimal(other.value)}{unit}"
                if other.value is not None else "a confirmed failing result"
            )
            if other.numerator is not None and other.denominator is not None:
                value += f" ({other.numerator}/{other.denominator})"
            notes.append(
                f"{failed.ad_variant_id} failed {other.name.replace('_', ' ')} in the same scope "
                f"at {value}; it was not selected."
            )

    if request.decision_deadline is not None:
        for placement in placements:
            if placement.secondary.status == "confirmed":
                continue

            scope_item = next(
                (item for item in evidence.scopes
                 if str(item.scope.get("scope_id")) == placement.scope_id),
                None,
            )
            if scope_item is None:
                continue

            delivery_ids = set(placement.delivery_ids)
            for delivery in scope_item.deliveries:
                delivery_id = str(delivery.delivery.get("delivery_id") or "")
                if delivery_id not in delivery_ids:
                    continue

                for report in delivery.secondary_reports:
                    if report.settled_as_of is not False:
                        continue

                    report_metric = str(
                        report.record.get("metric_name")
                        or report.record.get("metric")
                        or report.record.get("metric_type")
                        or ""
                    )
                    if report_metric and report_metric != request.secondary_metric:
                        continue

                    settles_on = report.record.get("settles_on")
                    if settles_on:
                        settlement_date = str(settles_on)[:10]
                        deadline = request.decision_deadline.isoformat()
                        if settlement_date > deadline:
                            notes.append(
                                f"The {request.secondary_metric.replace('_', ' ')} report for "
                                f"{placement.ad_variant_id} in {placement.scope_id} "
                                f"settles on {settlement_date}, after the "
                                f"{deadline} decision deadline."
                            )
                            break

    return list(dict.fromkeys(notes))[:6]


def _build_rationale(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    creative_records: Sequence[Mapping[str, object]],
    comparison_records: Sequence[Mapping[str, object]],
    clearances: Sequence[CreativeClearance] = (),
    answer: Sequence[str] = (),
) -> str:
    allocated = allocation.allocated_budget_usd
    unallocated = allocation.unallocated_budget_usd
    parts: list[str] = []

    if allocation.allocations:
        placement_lookup = {
            (placement.scope_id, placement.ad_variant_id): placement
            for placement in allocation.metrics.placements
        }

        placement_labels = []
        for item in allocation.allocations:
            placement = placement_lookup.get(
                (item.scope_id, item.ad_variant_id)
            )
            scope = placement.scope if placement is not None else {}
            region = str(scope.get("region") or "").strip()
            location = f"{region} ({item.scope_id})" if region else item.scope_id

            placement_labels.append(
                f"{item.ad_variant_id} in {location} "
                f"(${_format_money(item.allocation_usd)})"
            )

        placement_text = ", ".join(placement_labels)

        parts.append(f"Fund {placement_text}.")

        parts.append(
            f"The rollout allocates ${_format_money(allocated)} and leaves "
            f"${_format_money(unallocated)} unallocated."
        )

    else:
        reason_text = _decision_reason_text(allocation)

        parts.append(
            f"No placement is funded; ${_format_money(unallocated)} of the "
            "request budget remains unallocated."
        )

        if reason_text:
            parts.append(reason_text)
        else:
            parts.append(
                "No placement was available to support an allocation under "
                "the supplied proposal set and evidence constraints."
            )

    parts.extend(answer)

    cap = request.shared_spend_cap
    if cap is not None:
        parts.append(
            f"The shared cap of ${_format_money(cap.max_spend_usd)} effective "
            f"{cap.effective_on.isoformat()} covers {' and '.join(cap.ad_ids)} "
            "together."
        )

    funded_ads = {
        (item.scope_id, item.ad_variant_id) for item in allocation.allocations
    }
    for clearance in clearances:
        if clearance.status == STATUS_MET:
            if (clearance.scope_id, clearance.ad_variant_id) in funded_ads:
                parts.append(
                    f"{clearance.ad_variant_id} matches the creative terms in "
                    f"force ({clearance.requirement.source_id})."
                )
            continue
        if clearance.status == STATUS_AWAITING:
            view = {
                True: "AI review supports it",
                False: "AI review contradicts it",
                None: "AI review does not settle it",
            }[clearance.ai_supports]
            parts.append(
                f"{clearance.ad_variant_id} needs a person's clearance for the "
                f"placement's creative requirement. {view}: {clearance.detail}"
            )
        else:
            parts.append(
                f"{clearance.ad_variant_id} does not meet the placement's "
                f"creative requirement: {clearance.detail}"
            )

    if comparison_records:
        completed_count = sum(
            1 for item in comparison_records if item.get("status") == "analyzed"
        )

        proposed_count = len(comparison_records) - completed_count

        if completed_count:
            # Both arms are summarized in the answer; the finding has the detail.
            parts.append(
                "Results are descriptive; no statistical significance is inferred."
            )

        if proposed_count:
            parts.append(
                f"{proposed_count} future test proposal(s) are hypotheses, "
                "not evidence for today's rollout."
            )

        if any(
            "estimated_cost_usd" in item
            for item in comparison_records
        ):
            for item in comparison_records:
                if "estimated_cost_usd" not in item or "result_on" in item:
                    continue

                if item.get("fits_budget") is True:
                    parts.append(
                        f"The proposed test fits the available test budget, "
                        f"with ${_format_money(_decimal(item['room_above_minimum_usd'], 'test remainder'))} "
                        "remaining."
                    )
                else:
                    shortage = max(
                        _decimal(
                            item.get("shortfall_usd", _ZERO),
                            "cash shortfall",
                        ),
                        _decimal(
                            item.get("testing_allowance_shortfall_usd", _ZERO),
                            "testing allowance shortfall",
                        ),
                    )

                    parts.append(
                        f"The proposed test exceeds the available test budget "
                        f"by ${_format_money(shortage)}."
                    )

        for item in comparison_records:
            if "fits_deadline" not in item or "result_on" in item:
                continue

            if item["fits_deadline"] is True:
                parts.append(
                    "The proposed delivery and reporting window fits before "
                    "the result deadline."
                )
            elif item["fits_deadline"] is False:
                parts.append(
                    "The proposed test's delivery and reporting window exceeds "
                    "the time available before the result deadline."
                )
            else:
                parts.append(
                    "Test timing cannot be checked against the result deadline "
                    "because delivery or reporting duration is missing."
                )

    if not creative_records and (
        (_ACTION_TERMS.search(request.question) and _COPY_TERMS.search(request.question))
        or (
            _ACTION_TERMS.search(request.question)
            and _TIMESTAMP_TERMS.search(request.question)
        )
        or _CREATIVE_TERMS.search(request.question)
    ):
        parts.append(
            "The records do not support a source-verified creative edit."
        )

    if not any(
        item.get("status") == "analyzed"
        for item in comparison_records
    ):
        for comparison in allocation.metrics.comparisons:
            if not comparison.completed:
                incomplete = []

                for arm in comparison.arms:
                    metric_states = [
                        f"{metric.name.replace('_', ' ')} is {metric.status}"
                        for metric in (arm.primary, arm.secondary)
                        if metric.status != "confirmed"
                    ]

                    if metric_states:
                        incomplete.append(
                            f"{arm.arm_id}: {', '.join(metric_states)}"
                        )

                detail = (
                    ": " + "; ".join(incomplete)
                    if incomplete
                    else ""
                )

                parts.append(
                    f"Comparison {comparison.comparison_id} is incomplete at "
                    f"the cutoff{detail}. It does not establish a winner."
                )

                break

    parts.extend(_evidence_rationale_notes(request, evidence, allocation))
    return " ".join(parts)


def _decision_reason_text(allocation: BudgetAllocation) -> str:
    reasons = {
        reason
        for decision in allocation.decisions
        for reason in decision.reasons
    }

    # An option can be blocked before it is ever proposed.
    reasons.update(
        reason
        for constraint in allocation.constraints.values()
        if constraint.eligible
        for reason in constraint.reasons
    )

    descriptions = []

    mapping = (
        ("nonpositive_net_value", "no option has a positive net value"),
        ("primary_not_confirmed", "primary outcomes are pending or unavailable"),
        ("secondary_not_confirmed", "secondary evidence is pending or unavailable"),
        ("secondary_limit_not_met", "the secondary limit failed"),
        ("scope_ineligible", "the scope is ineligible"),
        ("no_confirmed_qualifying_outcomes", "no confirmed qualifying outcomes exist"),
        ("minimum_confirmed_outcomes_not_met", "the confirmed-outcome minimum was not met"),
        ("no_remaining_capacity", "no fulfillment capacity remains"),
        ("creative_production_rule_unmet", "the creative production rule is not met"),
        ("creative_requirement_not_met", "a signed creative requirement is not met"),
        (
            "creative_requirement_awaiting_human_clearance",
            "a signed creative requirement awaits a person's clearance",
        ),
        ("separate_zero_check_not_met", "a separate zero-event check failed"),
        ("worst_case_limit_not_met", "the worst case is over the secondary limit"),
        ("zero_spend_cap", "a spend cap is zero"),
        ("capacity_demand_unspecified", "finite fulfillment demand was not specified"),
        ("remaining_capacity_exceeded", "proposed units exceed remaining capacity"),
    )

    for key, description in mapping:
        if key in reasons:
            descriptions.append(description)

    if descriptions:
        return "Funding was withheld because " + "; ".join(descriptions) + "."

    if allocation.decisions:
        return "Funding was withheld under the recorded placement constraints."

    return ""


def _decision_rule(request: MarketingRequest) -> str:
    if request.objective == "cost_per_outcome":
        primary_rule = "the confirmed cost per qualifying outcome is lower"
    elif request.objective == "max_confirmed_outcomes":
        primary_rule = "the confirmed qualifying outcome count is higher"
    else:
        primary_rule = "the confirmed net value is higher"

    return (
        f"Switch to the revised arm only if {primary_rule} and the confirmed "
        f"{request.secondary_metric} meets {request.secondary_operator} "
        f"{_format_decimal(request.secondary_limit_pct)}% after both arms settle; "
        "otherwise retain the current arm or wait for complete evidence."
    )


def _held_fixed_scope(scope: Mapping[str, object]) -> list[str]:
    result = []

    for field, label in (
        ("country", "country"),
        ("region", "region"),
        ("audience", "audience"),
        ("platform", "platform"),
        ("channel", "placement"),
        ("device", "device"),
        ("os", "OS"),
        ("language", "audience language"),
    ):
        value = scope.get(field)

        if value is not None and str(value).strip():
            result.append(f"Same {label}: {str(value).strip()}")

    return result


def _has_design_conflict(assignments: Sequence[Mapping[str, object]]) -> bool:
    by_arm: dict[str, dict[str, set[tuple[str, ...]]]] = {}

    for assignment in assignments:
        arm = str(assignment.get("arm_id", ""))

        fields = by_arm.setdefault(
            arm,
            {"changed_element": set(), "held_fixed": set()},
        )

        # Deliveries in one arm word the same change in a different order.
        fields["changed_element"].add(
            tuple(sorted(_recorded_changes([assignment])))
        )
        fields["held_fixed"].add(tuple(_held_labels([assignment])))

    return any(
        len(values) > 1
        for arm_fields in by_arm.values()
        for values in arm_fields.values()
    )


def _validate_source_ids(
    source_ids: Sequence[str],
    references: _EvidenceReferences,
    context: str,
) -> tuple[str, ...]:
    if isinstance(source_ids, (str, bytes)) or not isinstance(
        source_ids, Sequence,
    ):
        raise RecommendationError(f"{context} source_ids must be a sequence")

    normalized = tuple(
        dict.fromkeys(
            _nonempty(item, "source_id")
            for item in source_ids
        )
    )

    for source_id in normalized:
        if not references.has(source_id):
            raise RecommendationError(
                f"{context} cites unknown source ID {source_id!r}"
            )

    return normalized


def _validate_text_list(
    values: Sequence[str],
    field: str,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise RecommendationError(
            f"Comparison {field} must be a list of strings"
        )

    result = tuple(
        dict.fromkeys(
            _nonempty(item, field)
            for item in values
        )
    )

    if not result:
        raise RecommendationError(
            f"Comparison {field} must not be empty"
        )

    return result


def _media_paths(ad: Mapping[str, object]) -> tuple[str, ...]:
    paths = ad.get("media_paths")

    if isinstance(paths, (tuple, list)):
        return tuple(
            str(path).strip()
            for path in paths
            if str(path).strip()
        )

    path = ad.get("media_path")

    if isinstance(path, str):
        return tuple(
            item.strip()
            for item in path.splitlines()
            if item.strip()
        )

    return ()


def _resolve_media_asset(
    evidence: CaseEvidence,
    media_path: str,
) -> Path | None:
    root = Path(evidence.brief.path).resolve().parent.parent
    candidate = (root / media_path).resolve()

    try:
        candidate.relative_to(root)
    except ValueError:
        return None

    return candidate if candidate.is_file() else None


def _segment_bounds(
    record: Mapping[str, object],
) -> tuple[int, int] | None:
    start = record.get("segment_start_ms")
    end = record.get("segment_end_ms")

    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
        or start < 0
        or end <= start
    ):
        return None

    return start, end


def _format_timestamp(milliseconds: int) -> str:
    total_seconds, millis = divmod(milliseconds, 1000)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)

    if hours:
        base = f"{hours:02}:{minutes:02}:{seconds:02}"
    else:
        base = f"{minutes:02}:{seconds:02}"

    fraction = f"{millis:03}".rstrip("0")

    return f"{base}.{fraction}" if fraction else base


def _parse_timestamp_reference(value: str) -> tuple[int, int] | None:
    match = re.fullmatch(
        r"(?P<start>(?:\d{2}:)?\d{2}:\d{2}(?:\.\d{1,3})?)"
        r"[–-]"
        r"(?P<end>(?:\d{2}:)?\d{2}:\d{2}(?:\.\d{1,3})?)",
        value.strip(),
    )

    if match is None:
        return None

    start = _timestamp_milliseconds(match.group("start"))
    end = _timestamp_milliseconds(match.group("end"))

    return (start, end) if end > start else None


def _timestamp_milliseconds(value: str) -> int:
    parts = value.split(":")
    seconds_part = parts[-1]
    seconds_text, dot, millis_text = seconds_part.partition(".")

    seconds = int(seconds_text)
    minutes = int(parts[-2])
    hours = int(parts[-3]) if len(parts) == 3 else 0

    return (
        ((hours * 60 + minutes) * 60 + seconds) * 1000
        + (int((millis_text + "000")[:3]) if dot else 0)
    )


def _metric_value_text(metric: MetricValue) -> str:
    if metric.value is None:
        return "null"

    if isinstance(metric.value, Decimal):
        return _format_decimal(metric.value)

    return str(metric.value)


def _ad_detail(ad: Mapping[str, object]) -> str:
    pieces = []

    copy = ad.get("ad_copy")

    if isinstance(copy, str) and copy.strip():
        pieces.append(f"copy: {copy.strip()}")

    cta = ad.get("cta")

    if isinstance(cta, str) and cta.strip():
        pieces.append(f"CTA: {cta.strip()}")

    media_paths = _media_paths(ad)

    if media_paths:
        pieces.append("catalog media path(s): " + ", ".join(media_paths))

    return "Campaign ad creative metadata: " + "; ".join(
        pieces or ["catalog record"]
    )


def _report_source_id(record: Mapping[str, object]) -> str:
    for key in (
        "report_id",
        "segment_report_id",
        "limit_id",
        "comparison_id",
        "delivery_id",
    ):
        value = record.get(key)

        if value:
            return str(value)

    return ""


def _record_date(
    value: object,
    field: str,
    source_id: str,
) -> date:
    if isinstance(value, date):
        return value

    if not isinstance(value, str) or not value.strip():
        raise RecommendationError(
            f"Missing {field} for source {source_id!r}"
        )

    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RecommendationError(
            f"Invalid {field} for source {source_id!r}: {value!r}"
        ) from exc


def _nonnegative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RecommendationError(f"Invalid {field}: {value!r}")

    return value


def _optional_nonnegative_int(
    value: object,
    field: str,
) -> int | None:
    if value is None:
        return None

    return _nonnegative_int(value, field)


def _decimal(value: object, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise RecommendationError(f"Missing or invalid {field}")

    try:
        parsed = (
            value
            if isinstance(value, Decimal)
            else Decimal(str(value))
        )
    except (InvalidOperation, ValueError) as exc:
        raise RecommendationError(
            f"Invalid {field}: {value!r}"
        ) from exc

    if not parsed.is_finite():
        raise RecommendationError(
            f"Non-finite {field}: {value!r}"
        )

    return parsed


def _parse_money(value: str) -> Decimal:
    try:
        parsed = Decimal(value.replace(",", ""))
    except InvalidOperation as exc:
        raise RecommendationError(
            f"Invalid money value: {value!r}"
        ) from exc

    if not parsed.is_finite() or parsed < _ZERO:
        raise RecommendationError(
            f"Invalid money value: {value!r}"
        )

    return parsed


def _format_money(value: Decimal) -> str:
    return f"{value.quantize(_CENT):,.2f}"


def _format_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f")


def _json_number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _compact_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _unique_texts(values: Iterable[object]) -> list[str]:
    return list(
        dict.fromkeys(
            value.strip()
            for value in values
            if isinstance(value, str) and value.strip()
        )
    )


def _is_eligible(value: object) -> bool:
    return value is True or (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value == 1
    )


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecommendationError(
            f"Expected a non-empty text identifier, got {value!r}"
        )

    return value.strip()


def _nonempty(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecommendationError(
            f"{field} must be a non-empty string"
        )

    return value.strip()


__all__ = [
    "CreativeAction",
    "ProposedComparison",
    "RecommendationError",
    "RecommendationOutput",
    "build_recommendation_layer",
]