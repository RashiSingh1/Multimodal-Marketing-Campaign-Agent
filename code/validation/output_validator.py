
"""Contract and evidence validation for generated campaign output."""

from __future__ import annotations

import csv
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Sequence

from agent.agent import CampaignPlan, OUTPUT_COLUMNS
from analysis.metrics import (
    ComparisonMetrics,
    MetricAnalysis,
    MetricCalculationError,
    calculate_metrics,
)
from analysis.creative_clearance import played_window
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from decision.constraints import ConstraintError, PlacementConstraint, assess_placement_constraints
from decision.recommendations import (
    known_evidence_source_ids,
)


_JSON_COLUMNS = (
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
)


def _signed_slot_issues(item: Mapping[str, object], field: str) -> list[str]:
    """Check the dates of a test that a signed note schedules."""
    try:
        start, result, deadline = (
            date.fromisoformat(str(item[name]))
            for name in ("starts_on", "result_on", "result_deadline")
        )
        days = item["estimated_delivery_days"] + item["estimated_reporting_days"]
    except (KeyError, TypeError, ValueError):
        return [f"{field} has malformed test slot dates"]
    issues = []
    if days != item.get("estimated_total_days") or (result - start).days != days:
        issues.append(f"{field}.result_on does not follow from its start and duration")
    if item.get("fits_deadline") is not (result <= deadline):
        issues.append(f"{field}.fits_deadline does not match the result deadline")
    return issues


def _decimal(value: object, field: str, issues: list[str]) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        issues.append(f"{field} must be a finite number")
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        issues.append(f"{field} must be a finite number")
        return None
    if not number.is_finite():
        issues.append(f"{field} must be a finite number")
        return None
    return number


def _parse_json(value: object, field: str, issues: list[str]) -> object:
    if not isinstance(value, str):
        issues.append(f"{field} must contain JSON text")
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        issues.append(f"{field} contains invalid JSON: {exc.msg}")
        return None


def _object_array(value: object, field: str, issues: list[str]) -> list[dict[str, object]] | None:
    if not isinstance(value, list):
        issues.append(f"{field} must be a JSON array")
        return None
    if any(not isinstance(item, dict) for item in value):
        issues.append(f"{field} entries must be JSON objects")
        return None
    return value


def _metric_source_ids(analysis: MetricAnalysis) -> set[str]:
    result: set[str] = set()
    for placement in analysis.placements:
        result.update(
            source_id
            for source_id in (
                placement.scope_id,
                placement.ad_variant_id,
                *placement.delivery_ids,
                *placement.primary.source_ids,
                *placement.secondary.source_ids,
            )
            if source_id
        )
    for comparison in analysis.comparisons:
        result.add(comparison.comparison_id)
        for arm in comparison.arms:
            result.update(
                source_id
                for source_id in (
                    arm.arm_id,
                    *arm.delivery_ids,
                    *arm.primary.source_ids,
                    *arm.secondary.source_ids,
                    *(arm.scope_ids if comparison.completed else ()),
                )
                if source_id
            )
    return result


def _allocation_constraints(
    request: MarketingRequest,
    evidence: CaseEvidence,
    analysis: MetricAnalysis,
    issues: list[str],
) -> dict[tuple[str, str], PlacementConstraint]:
    try:
        return assess_placement_constraints(request, evidence, analysis)
    except ConstraintError as exc:
        issues.append(f"placement constraints could not be calculated: {exc}")
        return {}


def _validate_allocations(
    allocations: list[dict[str, object]],
    request: MarketingRequest,
    evidence: CaseEvidence,
    constraints: Mapping[tuple[str, str], PlacementConstraint],
    issues: list[str],
) -> tuple[Decimal, set[str]]:
    total = Decimal(0)
    by_scope: dict[str, Decimal] = {}
    by_ad: dict[str, Decimal] = {}
    seen: set[tuple[str, str]] = set()
    referenced_ids: set[str] = set()
    known_scopes = {
        str(scope.scope.get("scope_id", ""))
        for scope in evidence.scopes
    }
    known_ads = {
        str(ad.get("ad_id", ""))
        for ad in evidence.campaign_ads
        if str(ad.get("campaign_id", "")) == request.campaign_id
    }
    for index, item in enumerate(allocations):
        field = f"allocations_json[{index}]"
        ad_id = item.get("ad_variant_id")
        scope_value = item.get("scope")
        scope_id = scope_value.get("scope_id") if isinstance(scope_value, dict) else None
        if set(item) != {"ad_variant_id", "scope", "allocation_usd"}:
            issues.append(f"{field} does not match the allocation object contract")
        if not isinstance(ad_id, str) or not ad_id:
            issues.append(f"{field}.ad_variant_id must be a non-empty string")
        if not isinstance(scope_id, str) or not scope_id:
            issues.append(f"{field}.scope.scope_id must be a non-empty string")
        if not isinstance(ad_id, str) or not isinstance(scope_id, str):
            continue
        key = (scope_id, ad_id)
        if key in seen:
            issues.append(f"{field} duplicates placement {scope_id}/{ad_id}")
        seen.add(key)
        if scope_id not in known_scopes:
            issues.append(f"{field} references a scope outside this case")
        if ad_id not in known_ads:
            issues.append(f"{field} references an ad outside this campaign")
        constraint = constraints.get(key)
        if constraint is None:
            issues.append(f"{field} references an unmeasured or ineligible placement")
        elif not constraint.fundable:
            issues.append(f"{field} allocates to a placement that fails constraints")
        else:
            referenced_ids.update(constraint.source_ids)
        amount = _decimal(item.get("allocation_usd"), f"{field}.allocation_usd", issues)
        if amount is None:
            continue
        if amount <= 0:
            issues.append(f"{field}.allocation_usd must be greater than zero")
        if constraint is not None and constraint.max_allocation_usd is not None:
            if amount > constraint.max_allocation_usd:
                issues.append(f"{field}.allocation_usd exceeds the active spend cap")
        total += amount
        by_scope[scope_id] = by_scope.get(scope_id, Decimal(0)) + amount
        by_ad[ad_id] = by_ad.get(ad_id, Decimal(0)) + amount
        referenced_ids.update((scope_id, ad_id))

    budget = _decimal(request.budget_usd, "request budget_usd", issues)
    if budget is not None and total > budget:
        issues.append("allocation total exceeds the request budget")

    for scope in evidence.scopes:
        scope_id = str(scope.scope.get("scope_id", ""))
        cap = scope.scope.get("max_spend_usd")
        if cap is not None and by_scope.get(scope_id, Decimal(0)) > Decimal(str(cap)):
            issues.append(f"allocations exceed the {scope_id} scope cap")
    shared = request.shared_spend_cap
    if shared is not None and sum(
        (by_ad.get(ad_id, Decimal(0)) for ad_id in shared.ad_ids), Decimal(0)
    ) > shared.max_spend_usd:
        issues.append("allocations exceed the shared spend cap")
    if request.uses_single_booking and len(allocations) > 1:
        issues.append("the request permits at most one booking")
    return total, referenced_ids


def _validate_recommendations(
    recommendations: list[dict[str, object]],
    request: MarketingRequest,
    evidence: CaseEvidence,
    evidence_refs: list[dict[str, object]] | None,
    issues: list[str],
) -> None:
    campaign_ads = {
        str(ad.get("ad_id", "")): ad
        for ad in evidence.campaign_ads
        if str(ad.get("campaign_id", "")) == request.campaign_id
    }
    required_keys = {"ad_variant_id", "element", "proposed_change"}
    allowed_keys = required_keys | {"reference", "reason", "source_id"}
    known_source_ids = known_evidence_source_ids(request, evidence)
    cited_source_ids = {
        str(reference.get("source_id", ""))
        for reference in evidence_refs or ()
        if isinstance(reference.get("source_id"), str)
    }
    for index, item in enumerate(recommendations):
        field = f"creative_recommendations_json[{index}]"
        if not required_keys.issubset(item) or set(item) - allowed_keys:
            issues.append(f"{field} does not match the creative recommendation contract")
        for name in ("element", "proposed_change"):
            value = item.get(name)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"{field}.{name} must be a non-empty string")
        ad_id = item.get("ad_variant_id")
        if ad_id is not None and (
            not isinstance(ad_id, str) or ad_id not in campaign_ads
        ):
            issues.append(
                f"{field}.ad_variant_id must identify an ad in the request campaign"
            )
        reference = item.get("reference")
        if "reference" in item and reference is not None and (
            not isinstance(reference, str) or not reference.strip()
        ):
            issues.append(f"{field}.reference must be null or a non-empty string")
        elif isinstance(reference, str) and not _creative_reference_supported(
            reference,
            ad_id if isinstance(ad_id, str) else None,
            request,
            evidence,
        ):
            issues.append(f"{field}.reference is not supported by cited campaign creative")
        reason = item.get("reason")
        if "reason" in item and (
            not isinstance(reason, str) or not reason.strip()
        ):
            issues.append(f"{field}.reason must be a non-empty string")
        source_id = item.get("source_id")
        if "source_id" in item:
            if not isinstance(source_id, str) or not source_id:
                issues.append(f"{field}.source_id must be a non-empty string")
            elif source_id not in known_source_ids:
                issues.append(f"{field}.source_id is not valid for this case and cutoff")
            elif source_id not in cited_source_ids:
                issues.append(f"{field}.source_id is missing from evidence_refs_json")


def _creative_reference_supported(
    reference: str,
    ad_id: str | None,
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> bool:
    if ad_id is None:
        ads = [
            ad
            for ad in evidence.campaign_ads
            if str(ad.get("campaign_id", "")) == request.campaign_id
        ]
    else:
        ads = [
            ad
            for ad in evidence.campaign_ads
            if str(ad.get("ad_id", "")) == ad_id
            and str(ad.get("campaign_id", "")) == request.campaign_id
        ]
    for ad in ads:
        copy = ad.get("ad_copy")
        if isinstance(copy, str) and reference in copy:
            return True
        raw_paths = ad.get("media_paths")
        paths = (
            tuple(str(path).strip() for path in raw_paths if str(path).strip())
            if isinstance(raw_paths, (tuple, list))
            else tuple(
                part.strip()
                for part in str(ad.get("media_path", "")).splitlines()
                if part.strip()
            )
        )
        root = Path(evidence.brief.path).resolve().parent.parent
        for media_path in paths:
            if reference != media_path:
                continue
            asset = (root / media_path).resolve()
            try:
                asset.relative_to(root)
            except ValueError:
                continue
            if asset.is_file():
                return True
        ad_identifier = str(ad.get("ad_id", ""))
        for scope in evidence.scopes:
            for delivery in scope.deliveries:
                if str(delivery.ad.get("ad_id", "")) != ad_identifier:
                    continue
                bounds = _timestamp_bounds(reference)
                if bounds is None:
                    continue
                if played_window(scope, ad_identifier) == bounds:
                    return True
                for segment in delivery.video_segments:
                    record = segment.record
                    if (
                        record.get("segment_start_ms"),
                        record.get("segment_end_ms"),
                    ) == bounds:
                        return True
    return False


def _timestamp_bounds(value: str) -> tuple[int, int] | None:
    match = re.fullmatch(
        r"(?P<start>(?:\d{2}:)?\d{2}:\d{2}(?:\.\d{1,3})?)"
        r"[–-]"
        r"(?P<end>(?:\d{2}:)?\d{2}:\d{2}(?:\.\d{1,3})?)",
        value.strip(),
    )
    if match is None:
        return None

    def milliseconds(timestamp: str) -> int:
        parts = timestamp.split(":")
        seconds = parts[-1].split(".")
        whole_seconds = int(seconds[0])
        millis = int((seconds[1] + "000")[:3]) if len(seconds) == 2 else 0
        minutes = int(parts[-2])
        hours = int(parts[-3]) if len(parts) == 3 else 0
        return ((hours * 60 + minutes) * 60 + whole_seconds) * 1000 + millis

    try:
        start = milliseconds(match.group("start"))
        end = milliseconds(match.group("end"))
    except ValueError:
        return None
    return (start, end) if end > start else None


def _validate_comparisons(
    comparisons: list[dict[str, object]],
    analysis: MetricAnalysis,
    request: MarketingRequest,
    issues: list[str],
) -> set[str]:
    sources: set[str] = set()
    analysis_by_id: dict[str, ComparisonMetrics] = {
        comparison.comparison_id: comparison
        for comparison in analysis.comparisons
    }
    seen_analyzed: set[str] = set()
    for index, item in enumerate(comparisons):
        field = f"comparisons_json[{index}]"
        status = item.get("status")
        arms = item.get("arms")
        analyzed_keys = {
            "status", "comparison_id", "arms", "varied", "held_fixed", "finding",
        }
        proposed_keys = {
            "status", "comparison_id", "arms", "varied", "held_fixed", "decision_rule",
            "arm_costs_usd", "one_time_fees_usd", "estimated_cost_usd",
            "available_for_test_usd", "fits_budget", "room_above_minimum_usd",
            "shortfall_usd", "available_per_arm_usd", "per_arm_shortfall_usd",
            "testing_allowance_usd", "allowed_test_budget_usd",
            "testing_allowance_shortfall_usd", "estimated_delivery_days",
            "estimated_reporting_days", "sample_size_per_arm",
            "available_days_before_deadline", "estimated_total_days",
            "fits_deadline", "timing_note", "available_sample_per_arm",
            "starts_on", "result_on", "result_deadline",
        }
        for name in ("arms", "varied", "held_fixed"):
            value = item.get(name)
            if not isinstance(value, list) or any(
                not isinstance(part, str) or not part.strip()
                for part in value
            ):
                issues.append(f"{field}.{name} must be an array of non-empty strings")

        if status == "analyzed":
            unexpected = set(item) - analyzed_keys
            if unexpected:
                issues.append(f"{field} has unsupported fields: {', '.join(sorted(unexpected))}")
            comparison_id = item.get("comparison_id")
            if not isinstance(comparison_id, str) or not comparison_id:
                issues.append(f"{field}.comparison_id is required for analyzed evidence")
                continue
            metric = analysis_by_id.get(comparison_id)
            if metric is None:
                issues.append(f"{field} cites a comparison outside this request and cutoff")
                continue
            if not metric.completed:
                issues.append(f"{field} treats an incomplete comparison as analyzed")
            if comparison_id in seen_analyzed:
                issues.append(f"{field}.comparison_id is duplicated")
            seen_analyzed.add(comparison_id)
            expected_arms = [arm.arm_id for arm in metric.arms]
            if arms != expected_arms:
                issues.append(f"{field}.arms do not match eligible comparison evidence")
            finding = item.get("finding")
            if not isinstance(finding, str) or not finding.strip():
                issues.append(f"{field}.finding must be a non-empty evidence-based summary")
            sources.add(comparison_id)
            for arm in metric.arms:
                sources.update((arm.arm_id, *arm.delivery_ids))
                sources.update(arm.primary.source_ids)
                sources.update(arm.secondary.source_ids)
                if metric.completed:
                    sources.update(arm.scope_ids)
        elif status == "proposed":
            if item.get("comparison_id") is not None:
                issues.append(f"{field}.comparison_id must be null for a proposal")
            if (
                not isinstance(arms, list)
                or len(arms) != 2
                or any(not isinstance(arm, str) or not arm.strip() for arm in arms)
                or len(set(arms)) != 2
            ):
                issues.append(f"{field}.arms must contain two distinct A/B arms")
            rule = item.get("decision_rule")
            if not isinstance(rule, str) or not rule.strip():
                issues.append(f"{field}.decision_rule must be a non-empty string")
            unexpected = set(item) - proposed_keys
            if unexpected:
                issues.append(f"{field} has unsupported fields: {', '.join(sorted(unexpected))}")
        else:
            issues.append(f"{field}.status must be 'analyzed' or 'proposed'")

        for name, value in item.items():
            if name.endswith("_usd"):
                numbers = value if isinstance(value, list) else [value]
                for number_index, number in enumerate(numbers):
                    _decimal(number, f"{field}.{name}[{number_index}]", issues)
        for name in ("fits_budget", "fits_deadline"):
            if name in item and item[name] is not None and not isinstance(item[name], bool):
                issues.append(f"{field}.{name} must be boolean or null")

        costs = item.get("arm_costs_usd")
        fees = item.get("one_time_fees_usd")
        estimate = item.get("estimated_cost_usd")
        if isinstance(costs, list) and fees is not None and estimate is not None:
            try:
                cost_total = sum((Decimal(str(value)) for value in costs), Decimal(0))
                fee_amount = Decimal(str(fees))
                estimate_amount = Decimal(str(estimate))
                if len(costs) != 2 or cost_total + fee_amount != estimate_amount:
                    issues.append(f"{field}.estimated_cost_usd does not reconcile to costs")
                available = Decimal(str(item.get("available_for_test_usd")))
                allowance = item.get("testing_allowance_usd")
                effective_available = (
                    min(available, Decimal(str(allowance)))
                    if allowance is not None
                    else available
                )
                if item.get("fits_budget") is not (estimate_amount <= effective_available):
                    issues.append(f"{field}.fits_budget does not match the test cost")
            except (InvalidOperation, ValueError):
                issues.append(f"{field} has malformed cost feasibility values")

        # Deadline feasibility applies only to proposed comparisons.
        # Historical analyzed comparisons must not be checked for test timing.
        if status == "proposed":
            delivery_days = item.get("estimated_delivery_days")
            reporting_days = item.get("estimated_reporting_days")

            if "result_on" in item:
                issues.extend(_signed_slot_issues(item, field))
            elif request.decision_deadline is None:
                if "fits_deadline" in item:
                    issues.append(
                        f"{field}.fits_deadline is only valid when a deadline is requested"
                    )
            elif not {
                "available_days_before_deadline",
                "fits_deadline",
                "timing_note",
                "estimated_delivery_days",
                "estimated_reporting_days",
                "estimated_total_days",
            } & set(item):
                # The request states no timing for the test, so none is claimed.
                pass
            else:
                available_days = (
                    request.decision_deadline - request.as_of
                ).days

                if item.get("available_days_before_deadline") != available_days:
                    issues.append(
                        f"{field}.available_days_before_deadline is incorrect"
                    )

                if delivery_days is None or reporting_days is None:
                    if item.get("fits_deadline", object()) is not None:
                        issues.append(
                            f"{field}.fits_deadline must be null without both durations"
                        )
                else:
                    if any(
                        isinstance(value, bool)
                        or not isinstance(value, int)
                        or value < 0
                        for value in (delivery_days, reporting_days)
                    ):
                        issues.append(
                            f"{field} delivery and reporting days must be nonnegative integers"
                        )
                    else:
                        total_days = delivery_days + reporting_days

                        if item.get("estimated_total_days") != total_days:
                            issues.append(
                                f"{field}.estimated_total_days does not reconcile"
                            )

                        if item.get("fits_deadline") is not (
                            total_days <= available_days
                        ):
                            issues.append(
                                f"{field}.fits_deadline does not match the request deadline"
                            )

    expected_completed = {
        comparison.comparison_id
        for comparison in analysis.comparisons
        if comparison.completed
    }
    if seen_analyzed != expected_completed:
        issues.append("completed eligible comparisons are missing or incorrectly included")
    return sources


def _validate_evidence_refs(
    references: list[dict[str, object]],
    request: MarketingRequest,
    evidence: CaseEvidence,
    required_ids: set[str],
    issues: list[str],
) -> None:
    known = known_evidence_source_ids(request, evidence)
    cited: set[str] = set()
    for index, reference in enumerate(references):
        field = f"evidence_refs_json[{index}]"
        if set(reference) != {"source_id", "detail"}:
            issues.append(f"{field} does not match the evidence reference contract")
        source_id = reference.get("source_id")
        detail = reference.get("detail")
        if not isinstance(source_id, str) or not source_id:
            issues.append(f"{field}.source_id must be a non-empty string")
            continue
        if source_id not in known:
            issues.append(f"{field}.source_id is not valid for this case and cutoff")
        cited.add(source_id)
        if not isinstance(detail, str) or not detail.strip():
            issues.append(f"{field}.detail must be a non-empty string")
    missing = sorted(required_ids - cited)
    if missing:
        issues.append(f"evidence_refs_json omits required source IDs: {', '.join(missing)}")


def _validate_plan_capacity(plan: CampaignPlan, issues: list[str]) -> None:
    """Audit proposed outcome counts independently of the USD allocation."""
    for decision in plan.allocation.decisions:
        if decision.allocated_usd <= 0:
            continue
        key = (decision.proposal.scope_id, decision.proposal.ad_variant_id)
        constraint = plan.allocation.constraints.get(key)
        if constraint is None or constraint.remaining_capacity is None:
            continue
        units = decision.proposal.proposed_outcome_units
        if units is None:
            issues.append(
                f"allocated placement {key!r} has finite capacity but no "
                "outcome-unit proposal"
            )
        elif units <= 0:
            issues.append(f"allocated placement {key!r} has a non-positive outcome-unit proposal")
        elif units > constraint.remaining_capacity:
            issues.append(f"allocated placement {key!r} exceeds its outcome-count cap")


def validate_output_row(
    request: MarketingRequest,
    evidence: CaseEvidence,
    row: Mapping[str, object],
    *,
    plan: CampaignPlan | None = None,
) -> tuple[str, ...]:
    """Validate one serialized row against its source request and evidence."""
    issues: list[str] = []
    if tuple(row.keys()) != OUTPUT_COLUMNS:
        issues.append("row fields do not match the required output columns and order")
    if row.get("case_id") != request.case_id:
        issues.append("case_id does not match the request")

    parsed: dict[str, object] = {}
    for field in _JSON_COLUMNS:
        if field not in row:
            issues.append(f"missing required output field {field}")
        else:
            parsed[field] = _parse_json(row[field], field, issues)

    arrays = {
        field: _object_array(parsed.get(field), field, issues)
        for field in (
            "allocations_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        )
    }
    try:
        analysis = calculate_metrics(request, evidence)
    except MetricCalculationError as exc:
        issues.append(f"decision metrics could not be recalculated: {exc}")
        analysis = MetricAnalysis((), ())
    actual_metrics = parsed.get("decision_metrics_json")
    if not isinstance(actual_metrics, list):
        issues.append("decision_metrics_json must be a JSON array")
    elif actual_metrics != analysis.decision_metrics():
        issues.append("decision_metrics_json differs from deterministic metrics")

    constraints = _allocation_constraints(request, evidence, analysis, issues)
    allocation_sources: set[str] = set()
    allocations = arrays["allocations_json"]
    allocated_total = Decimal(0)
    if allocations is not None:
        allocated_total, allocation_sources = _validate_allocations(
            allocations,
            request,
            evidence,
            constraints,
            issues,
        )

    recommendations = arrays["creative_recommendations_json"]
    references = arrays["evidence_refs_json"]
    if recommendations is not None:
        _validate_recommendations(
            recommendations,
            request,
            evidence,
            references,
            issues,
        )

    comparisons = arrays["comparisons_json"]
    comparison_sources: set[str] = set()
    if comparisons is not None:
        comparison_sources = _validate_comparisons(comparisons, analysis, request, issues)

    if references is not None:
        required_ids = _metric_source_ids(analysis) | allocation_sources | comparison_sources
        _validate_evidence_refs(
            references,
            request,
            evidence,
            required_ids,
            issues,
        )

    remaining = _decimal(
        row.get("unallocated_budget_usd"),
        "unallocated_budget_usd",
        issues,
    )
    budget = _decimal(request.budget_usd, "request budget_usd", issues)
    if remaining is not None and budget is not None:
        if remaining < 0 or remaining > budget:
            issues.append("unallocated_budget_usd is outside the request budget range")
        if allocated_total + remaining != budget:
            issues.append("allocations_json and unallocated_budget_usd do not reconcile")
    rationale = row.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        issues.append("rationale must be a non-empty string")

    if plan is not None:
        if plan.request.case_id != request.case_id:
            issues.append("supplied plan belongs to a different case")
        else:
            expected_row = plan.to_csv_row()
            for field in OUTPUT_COLUMNS:
                if row.get(field) != expected_row.get(field):
                    issues.append(f"{field} differs from the supplied plan")
        _validate_plan_capacity(plan, issues)
    return tuple(issues)


def validate_csv_structure(
    path: str | Path,
    requests: Sequence[MarketingRequest],
) -> tuple[str, ...]:
    """Validate exact CSV header, row count, uniqueness, and request order."""
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, None)
            if tuple(header or ()) != OUTPUT_COLUMNS:
                return ("CSV header does not match the required output columns and order",)
            rows = list(reader)
    except (OSError, csv.Error, UnicodeError) as exc:
        return (f"could not read output CSV: {exc}",)
    issues: list[str] = []
    if len(rows) != len(requests):
        issues.append(f"CSV has {len(rows)} rows for {len(requests)} requests")
    ids: list[str] = []
    for line_number, row in enumerate(rows, start=2):
        if len(row) != len(OUTPUT_COLUMNS):
            issues.append(f"CSV row {line_number} has {len(row)} columns")
            continue
        ids.append(row[0])
    if len(ids) != len(set(ids)):
        issues.append("CSV contains duplicate case IDs")
    if ids != [request.case_id for request in requests]:
        issues.append("CSV case IDs are missing, extra, or out of request order")
    return tuple(issues)
