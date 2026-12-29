"""List what a person should look at before acting on a plan.

These are facts about the evidence, not scores. The project uses no confidence
percentage for a plan: there is no outcome data to calibrate one against.
A model's own confidence never counts as approval.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from analysis.creative_clearance import assess_creative_clearance
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from decision.budget_allocator import BudgetAllocation

# Wording that restricts spend, a count, or a booking.
_RULE = re.compile(
    r"\b(?:at most|no more than|at least|only if|not exceed|no partial|cannot be|"
    r"minimum of|maximum of|must not|never spend|spend only|do not (?:spend|fund|book))\b",
    re.I,
)
# Every rule the deterministic code reads from a request.
_READ = re.compile(
    r"at least \d+ confirmed outcomes"
    r"|only if the current cohort has a settled count of zero"
    r"|at least \$[\d.]+ of media per arm"
    r"|at most one complete block|no partial blocks"
    r"|use at most one and leave the budget unallocated"
    r"|(?:audited )?rate must be at least \d+%"
    r"|buy each option at most once|cannot be prorated"
    r"|can add at most one \w+ and that the denominator"
    r"|must run in full|spend only if both safety checks pass|deadline cannot be met"
    # Definitions of the metric itself, which the reports already apply.
    r"|^count |^divide |^credit ",
    re.I,
)


def unread_rules(question: str) -> list[str]:
    """Return rule-like sentences that no deterministic reader recognizes."""
    sentences = re.split(r"(?<=[.?!])\s+", question)
    return [s for s in sentences
            if _RULE.search(s) and not _READ.search(s) and not s.endswith("?")]


def review_items(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
    findings: Mapping[str, object] | None = None,
) -> list[dict[str, object]]:
    """Return each reason for human review, with the records behind it."""
    items: list[dict[str, object]] = []

    def add(kind: str, blocks: bool, detail: str, ids: Sequence[str]) -> None:
        items.append({"kind": kind, "blocks_funding": blocks, "detail": detail,
                      "source_ids": sorted(set(ids))})

    funded = {(a.scope_id, a.ad_variant_id) for a in allocation.allocations}
    for place in allocation.metrics.placements:
        rule = allocation.constraints[(place.scope_id, place.ad_variant_id)]
        if not rule.eligible:
            continue
        name = f"{place.ad_variant_id} in {place.scope.get('region') or place.scope_id}"
        clearance = assess_creative_clearance(
            request, evidence, place.scope_id, place.ad_variant_id
        )
        if clearance is not None and clearance.needs_human_review:
            kind = "conflicting_approval" if clearance.method == "conflict" else "missing_approval"
            add(kind, True, f"{name}: {clearance.detail}", [clearance.requirement.source_id])
        for metric in (place.primary, place.secondary):
            if metric.status in ("pending", "unavailable", "partial_window"):
                add("unconfirmed_evidence", True,
                    f"{name}: {metric.name.replace('_', ' ')} is {metric.status.replace('_', ' ')}.",
                    metric.source_ids)
    for comparison in allocation.metrics.comparisons:
        if not comparison.completed:
            add("unconfirmed_evidence", False,
                f"{comparison.comparison_id} is not final for every arm.", [comparison.comparison_id])
    for sentence in unread_rules(request.question):
        add("ambiguous_request", False,
            f"The code has no reader for this rule: \u201c{sentence}\u201d", [request.case_id])

    findings = findings or {}
    for item in findings.get("issues") or ():
        add("model_flagged", False, f"{item['kind']}: {item['detail']}", item["source_ids"])
    for question in findings.get("clarifications") or ():
        add("model_question", False, question, [request.case_id])
    for view in findings.get("funding_views") or ():
        key = view["scope_id"], view["ad_id"]
        agrees = {"fund": key in funded, "do_not_fund": key not in funded}.get(view["view"], True)
        if not agrees:
            add("model_disagrees", False,
                f"The model says {view['view'].replace('_', ' ')} for {key[1]} in {key[0]}: "
                f"{view['reason']} The code's decision stands.", view["source_ids"])
    return items


__all__ = ["review_items", "unread_rules"]
