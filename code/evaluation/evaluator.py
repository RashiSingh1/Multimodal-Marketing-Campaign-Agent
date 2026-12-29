"""Deterministic per-case evaluation of campaign-agent output."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping, Sequence

from agent.agent import CampaignPlan
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from evaluation.independent_audit import independently_audit_output
from validation.output_validator import validate_output_row


@dataclass(frozen=True)
class CaseVerdict:
    case_id: str
    passed: bool
    issues: tuple[str, ...]
    steps: tuple[str, ...] = ()
    allocation_count: int = 0
    allocated_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class EvaluationRun:
    verdicts: tuple[CaseVerdict, ...]
    run_issues: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return not self.run_issues and all(verdict.passed for verdict in self.verdicts)


def evaluate_case(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    *,
    plan: CampaignPlan | None = None,
) -> CaseVerdict:
    """Evaluate one row against its source evidence and the published contract."""
    issues = list(validate_output_row(request, evidence, row, plan=plan))
    issues.extend(
        independently_audit_output(
            request,
            evidence,
            row,
            plan=plan,
        )
    )
    allocation_count, allocated_usd = _allocation_summary(row)
    return CaseVerdict(
        case_id=request.case_id,
        passed=not issues,
        issues=tuple(dict.fromkeys(issues)),
        steps=_case_steps(request, evidence, row, plan),
        allocation_count=allocation_count,
        allocated_usd=allocated_usd,
    )


def evaluate_run(
    requests: Sequence[MarketingRequest],
    rows: Sequence[Mapping[str, object]],
    evidence_by_case: Mapping[str, CaseEvidence],
    *,
    plans_by_case: Mapping[str, CampaignPlan] | None = None,
) -> EvaluationRun:
    """Evaluate rows in request order and report batch-level coverage errors."""
    run_issues: list[str] = []
    if len(requests) != len(rows):
        run_issues.append(
            f"received {len(rows)} output rows for {len(requests)} requests"
        )
    request_ids = [request.case_id for request in requests]
    if len(request_ids) != len(set(request_ids)):
        run_issues.append("request list contains duplicate case IDs")

    verdicts: list[CaseVerdict] = []
    for index, request in enumerate(requests):
        if index >= len(rows):
            verdicts.append(
                CaseVerdict(
                    request.case_id,
                    False,
                    ("output row is missing",),
                )
            )
            continue
        row = rows[index]
        evidence = evidence_by_case.get(request.case_id)
        if evidence is None:
            verdicts.append(
                CaseVerdict(
                    request.case_id,
                    False,
                    ("case evidence is missing",),
                )
            )
            continue
        if row.get("case_id") != request.case_id:
            verdicts.append(
                CaseVerdict(
                    request.case_id,
                    False,
                    ("output row is out of request order or has a mismatched case_id",),
                )
            )
            continue
        plan = None if plans_by_case is None else plans_by_case.get(request.case_id)
        verdicts.append(evaluate_case(request, evidence, row, plan=plan))

    if len(rows) > len(requests):
        run_issues.append(f"received {len(rows) - len(requests)} extra output rows")
    row_ids = [row.get("case_id") for row in rows]
    valid_row_ids = [value for value in row_ids if isinstance(value, str)]
    if len(valid_row_ids) != len(set(valid_row_ids)):
        run_issues.append("output contains duplicate case IDs")
    if row_ids[: len(request_ids)] != request_ids:
        run_issues.append("output case IDs do not preserve request order")
    return EvaluationRun(tuple(verdicts), tuple(run_issues))


def render_evaluation_report(run: EvaluationRun) -> str:
    """Render one explicit evaluator verdict for every supplied request."""
    passed = sum(verdict.passed for verdict in run.verdicts)
    failed = len(run.verdicts) - passed
    lines = [
        "# Evaluation",
        "",
        f"- Cases: {len(run.verdicts)}",
        f"- Passed: {passed}",
        f"- Failed: {failed}",
        f"- Cases with allocations: {sum(item.allocation_count > 0 for item in run.verdicts)}",
        f"- Total allocated budget: ${sum((item.allocated_usd for item in run.verdicts), Decimal(0))}",
        f"- Run status: {'PASS' if run.passed else 'FAIL'}",
        "",
        "## Scope and known limitations",
        "",
        "This is the repository's internal evaluator, not the official HackerRank evaluator.",
        "Each row is checked both by the structural/planner validator and by an independent pass that derives settlement, metrics, thresholds, reservation values, budget limits, test costs, and citations from dated source records.",
        "The independent pass does not call the planner's metric or constraint calculations. It is still software authored for this submission and is not an official score or a substitute for human review.",
        "",
    ]
    if run.run_issues:
        lines.extend(("## Run-level issues", ""))
        lines.extend(f"- {issue}" for issue in run.run_issues)
        lines.append("")
    for verdict in run.verdicts:
        lines.extend(
            (
                f"## {verdict.case_id}: {'PASS' if verdict.passed else 'FAIL'}",
                "",
            )
        )
        if verdict.steps:
            lines.append("Evaluation steps:")
            lines.extend(f"- {step}" for step in verdict.steps)
            lines.append("")
        if verdict.issues:
            lines.append("Verdict reason:")
            lines.extend(f"- {issue}" for issue in verdict.issues)
        else:
            lines.append(
                "Verdict reason: All structural and independent source-record "
                "checks passed."
            )
        lines.append("")
    return "\n".join(lines)


def _case_steps(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    plan: CampaignPlan | None,
) -> tuple[str, ...]:
    scopes = len(evidence.scopes)
    eligible_scopes = sum(
        scope.scope.get("eligible") is True
        or scope.scope.get("eligible") == 1
        for scope in evidence.scopes
    )
    delivery_count = sum(len(scope.deliveries) for scope in evidence.scopes)
    metric_rows = _json_array(row.get("decision_metrics_json"))
    allocations = _json_array(row.get("allocations_json"))
    references = _json_array(row.get("evidence_refs_json"))
    creative = _json_array(row.get("creative_recommendations_json"))
    comparisons = _json_array(row.get("comparisons_json"))
    primary_statuses: dict[str, int] = {}
    secondary_statuses: dict[str, int] = {}
    metric_details = []
    for item in metric_rows:
        if not isinstance(item, Mapping):
            continue
        primary = item.get("primary")
        secondary = item.get("secondary")
        for name, counts in (
            ("primary", primary_statuses),
            ("secondary", secondary_statuses),
        ):
            metric = item.get(name)
            status = (
                str(metric.get("status", "missing"))
                if isinstance(metric, Mapping)
                else "missing"
            )
            counts[status] = counts.get(status, 0) + 1
        if isinstance(primary, Mapping) and isinstance(secondary, Mapping):
            primary_value = primary.get("value")
            secondary_value = secondary.get("value")
            secondary_limit = secondary.get("limit")
            metric_details.append(
                f"{item.get('ad_variant_id')}/{_scope_id(item)}: "
                f"primary {primary_value} {primary.get('unit')} "
                f"({primary.get('status')}), secondary {secondary_value}% "
                f"({secondary.get('status')}; limit "
                f"{secondary.get('operator')}{secondary_limit}; "
                f"meets_limit={secondary.get('meets_limit')})"
            )

    allocated = sum(
        (
            amount
            for item in allocations
            if isinstance(item, Mapping)
            and (amount := _decimal(item.get("allocation_usd"))) is not None
        ),
        Decimal(0),
    )
    source_ids = sorted(
        {
            str(item["source_id"])
            for item in references
            if isinstance(item, Mapping)
            and isinstance(item.get("source_id"), str)
        }
    )
    cited_sources = ", ".join(source_ids[:8])
    if len(source_ids) > 8:
        cited_sources += f", and {len(source_ids) - 8} more"
    budget = _decimal(request.budget_usd)
    unallocated = _decimal(row.get("unallocated_budget_usd"))
    budget_text = (
        f"${allocated} allocated + ${unallocated} unallocated "
        f"against ${budget} budget"
        if budget is not None and unallocated is not None
        else "budget reconciliation checked by the validators"
    )
    steps = [
        (
            f"Evidence retrieval: cutoff {request.as_of.isoformat()}; "
            f"{scopes} scopes ({eligible_scopes} eligible), "
            f"{delivery_count} client deliveries, and "
            f"{len(evidence.campaign_ads)} campaign ads available."
        ),
        (
            f"Metric review: {len(metric_rows)} placement rows checked from "
            f"source records; primary statuses {_status_summary(primary_statuses)}; "
            f"secondary statuses {_status_summary(secondary_statuses)}."
        ),
        (
            "Placement metric details: "
            + ("; ".join(metric_details) if metric_details else "none.")
        ),
        (
            f"Decision and budget: {len(allocations)} funded placements; "
            f"{budget_text}."
        ),
        (
            f"Recommendations and provenance: {len(creative)} creative "
            f"recommendations, {len(comparisons)} comparisons, and "
            f"{len(source_ids)} cited source IDs"
            + (f" ({cited_sources})" if cited_sources else ".")
        ),
    ]
    if not allocations and plan is not None:
        reasons = sorted(
            {
                reason
                for decision in plan.allocation.decisions
                if decision.allocated_usd <= 0
                for reason in decision.reasons
            }
        )
        if reasons:
            steps.append(
                "No placement was funded; allocation constraints recorded: "
                + "; ".join(reasons[:3])
                + ("; additional constraints also apply." if len(reasons) > 3 else ".")
            )
        else:
            steps.append(
                "No placement was funded; unsupported spend remains unallocated."
            )
    elif allocations:
        funded = [
            f"{item.get('ad_variant_id')}/{_scope_id(item)} "
            f"${item.get('allocation_usd')}"
            for item in allocations
            if isinstance(item, Mapping)
        ]
        if funded:
            steps.append("Funded placements: " + ", ".join(funded) + ".")
    return tuple(steps)


def _json_array(value: object) -> list[object]:
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _allocation_summary(row: Mapping[str, object]) -> tuple[int, Decimal]:
    allocations = _json_array(row.get("allocations_json"))
    total = sum(
        (
            amount
            for item in allocations
            if isinstance(item, Mapping)
            and (amount := _decimal(item.get("allocation_usd"))) is not None
        ),
        Decimal(0),
    )
    return len(allocations), total


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _scope_id(allocation: Mapping[str, object]) -> str:
    scope = allocation.get("scope")
    if isinstance(scope, Mapping):
        value = scope.get("scope_id")
        if isinstance(value, str):
            return value
    return "unknown-scope"


def _status_summary(statuses: Mapping[str, int]) -> str:
    if not statuses:
        return "none"
    return ", ".join(f"{status}={count}" for status, count in sorted(statuses.items()))


__all__ = [
    "CaseVerdict",
    "EvaluationRun",
    "evaluate_case",
    "evaluate_run",
    "render_evaluation_report",
]
