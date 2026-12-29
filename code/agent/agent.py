
"""Deterministic orchestration for a single campaign-planning request."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeVar

from analysis.metrics import MetricAnalysis
from analysis.creative_clearance import (
    creative_requirement,
    media_files,
    package_fingerprint,
    played_window,
)
from analysis.model_router import CreativeModelRouter
from analysis.creative_policy import inspect_asset_locally
from data.evidence_retriever import CaseEvidence
from data.request_loader import CampaignBrief, MarketingRequest
from decision.budget_allocator import (
    AllocationError,
    AllocationProposal,
    BudgetAllocation,
    allocate_budget,
)
from decision.recommendations import (
    CreativeAction,
    ProposedComparison,
    RecommendationError,
    RecommendationOutput,
    build_recommendation_layer,
)

from agent.evidence_agent import EvidenceAgent, Investigation
from agent.tools import CampaignAgentTools
from decision.review import review_items


OUTPUT_COLUMNS = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


class CampaignAgentError(ValueError):
    """Raised when a batch or orchestration input is ambiguous or invalid."""


class _AutomaticProposals:
    pass


_AUTOMATIC_PROPOSALS = _AutomaticProposals()


@dataclass(frozen=True)
class CampaignPlan:
    request: MarketingRequest
    brief: CampaignBrief
    evidence: CaseEvidence
    metrics: MetricAnalysis
    allocation: BudgetAllocation
    recommendations: RecommendationOutput
    creative_inspections: tuple[Mapping[str, object], ...] = ()
    automatic_proposals: bool = True
    investigation: Investigation | None = None
    human_review: tuple[Mapping[str, object], ...] = ()

    def to_csv_row(self) -> dict[str, str]:
        """Render one output-contract row without writing any files."""
        recommendations = self.recommendations.to_csv_fields()

        row = {
            "case_id": self.request.case_id,
            "allocations_json": _compact_json(
                self.allocation.allocations_json()
            ),
            "unallocated_budget_usd": format(
                self.allocation.unallocated_budget_usd,
                "f",
            ),
            "decision_metrics_json": _compact_json(
                self.metrics.decision_metrics()
            ),
            **recommendations,
        }

        if tuple(row) != OUTPUT_COLUMNS:
            raise CampaignAgentError(
                "Campaign plan does not match output columns"
            )

        return row


class CampaignAgent:
    """Compose evidence retrieval, metrics, deterministic decisions, and output."""

    def __init__(
        self,
        dataset_dir: str | Path | None = None,
        tools: CampaignAgentTools | None = None,
        *,
        replay_models: bool = False,
        evidence_agent: EvidenceAgent | None = None,
    ) -> None:
        self._owns_tools = tools is None

        self.tools = (
            tools
            if tools is not None
            else CampaignAgentTools(dataset_dir=dataset_dir)
        )

        self.creative_analyzer = CreativeModelRouter(replay_only=replay_models)

        # Without a model this reads saved investigations and makes no calls.
        self.evidence_agent = evidence_agent or EvidenceAgent()
        self.investigations: list[Investigation] = []

        self.creative_analysis_results: list[dict[str, object]] = []

        self._locally_inspected_assets = 0
        self._gemini_inspected_assets = 0

    def __enter__(self) -> CampaignAgent:
        return self

    def __exit__(
        self,
        exc_type: object,
        exc: object,
        traceback: object,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_tools:
            self.tools.close()

    def gemini_usage_report(self) -> dict[str, object]:
        """Return Gemini and local inspection statistics separately."""

        return {
            **self.creative_analyzer.usage_report(),
            "investigations": [item.to_dict() for item in self.investigations],
            "assets_inspected_locally": self._locally_inspected_assets,
            "assets_inspected_by_gemini": self._gemini_inspected_assets,
            "inspection_methods": {
                "gemini": "multimodal model analysis",
                "local": "SHA-256 matched visual annotations",
            },
            "decision_boundary": (
                "Gemini observations do not determine budget, funding, "
                "ROI, or campaign performance."
            ),
        }

    def _inspect_one_creative_asset(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
    ) -> tuple[Mapping[str, object], ...]:
        """Inspect relevant delivered assets using local rules and Gemini.

        Gemini only describes visible creative content. Its observations
        never modify metrics, budget allocation, or funding decisions.
        """

        if not re.search(
            r"\b(image|asset|visual|address|location|crop|storefront|stills|"
            r"which still|still image|video|clip|footage|opening|timestamp|"
            r"artwork|creative)\b",
            request.question,
            re.IGNORECASE,
        ):
            return ()

        dataset_root = Path(self.tools.dataset_dir).resolve()

        # Restrict visual inspection to ads with delivery evidence
        # linked to this request's scopes.
        delivered_ad_ids = {
            str(delivery.ad.get("ad_id", "")).strip()
            for scope in evidence.scopes
            for delivery in scope.deliveries
            if delivery.ad.get("ad_id")
        }

        results: list[Mapping[str, object]] = []

        for ad in sorted(
            evidence.campaign_ads,
            key=lambda item: str(item.get("ad_id", "")),
        ):
            ad_id = ad.get("ad_id")

            if (
                not isinstance(ad_id, str)
                or ad_id.strip() not in delivered_ad_ids
            ):
                continue

            inspection = self.tools.inspect_creative(
                request,
                evidence,
                ad_id.strip(),
            )

            for asset in inspection.assets:
                if not asset.exists:
                    continue

                candidate = (dataset_root / asset.path).resolve()

                # Prevent directory traversal and external file access.
                try:
                    candidate.relative_to(dataset_root)
                except ValueError:
                    continue

                # 1. Deterministic local visual inspection.
                # Recompute against the current file; never trust a
                # path-only cache after an asset may have changed.
                local_observation = inspect_asset_locally(candidate)

                if local_observation is not None:
                    self._locally_inspected_assets += 1

                # 2. Gemini owns its content/configuration-based cache.
                # Failed requests are not cached, so transient failures
                # can be retried on a later inspection.
                gemini_result = self.creative_analyzer.analyze_asset(
                    candidate,
                    _creative_context(ad, request),
                )

                if (
                    gemini_result.get("status") == "success"
                    and not gemini_result.get("cached", False)
                ):
                    self._gemini_inspected_assets += 1

                # 3. Preserve separate inspection provenance.
                result = {
                    "status": (
                        "gemini_analyzed"
                        if gemini_result.get("status") == "success"
                        else gemini_result.get("status", "unknown")
                    ),
                    "asset": asset.path,
                    "local_inspection": {
                        "status": (
                            "verified"
                            if local_observation is not None
                            else "unverified"
                        ),
                        "inspection_method": (
                            "local SHA-256 matched visual annotations"
                        ),
                        "analysis": local_observation,
                    },
                    "gemini_inspection": gemini_result,
                    "decision_boundary": (
                        "Creative observations only. Not used for budget, "
                        "funding, ROI, or performance calculations."
                    ),
                }

                record = {
                    "case_id": request.case_id,
                    "ad_variant_id": ad_id,
                    "asset": asset.path,
                    "result": result,
                }

                self.creative_analysis_results.append(record)
                results.append(record)

        return tuple(results)

    def _requirement_verdicts(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
    ) -> tuple[Mapping[str, object], ...]:
        """Ask the models about signed creative requirements, when available.

        Verdicts are structured evidence for the clearance gate, which decides
        whether they are enough. They never touch metrics or amounts.
        """
        if not self.creative_analyzer.available:
            return ()

        verdicts: list[Mapping[str, object]] = []
        for scope in evidence.scopes:
            if scope.scope.get("eligible") not in (True, 1):
                continue
            ad_ids = sorted(
                {str(item.ad.get("ad_id", "")) for item in scope.deliveries}
            )
            for ad_id in ad_ids:
                requirement = creative_requirement(request, scope, ad_id)
                files = media_files(evidence, ad_id)
                # Models judge one asset. Galleries and text-only units need a
                # review of the whole package.
                if (
                    requirement is None
                    or requirement.kind == "approval"
                    or len(files) != 1
                ):
                    continue
                ad = next(
                    item.ad for item in scope.deliveries
                    if str(item.ad.get("ad_id", "")) == ad_id
                )
                outcome = self.creative_analyzer.verify_requirement(
                    files[0],
                    requirement.text,
                    played_window(scope, ad_id),
                    f"Delivered caption: {ad.get('ad_copy') or '(none)'}\n"
                    f"Delivered CTA: {ad.get('cta') or '(none)'}",
                )
                verdicts.append(
                    {
                        "scope_id": str(scope.scope.get("scope_id", "")),
                        "ad_variant_id": ad_id,
                        "requirement": requirement.text,
                        "fingerprint": package_fingerprint(evidence, scope, ad_id),
                        **outcome,
                    }
                )
        return tuple(verdicts)

    def _gemini_creative_actions(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
        inspections: Sequence[Mapping[str, object]],
    ) -> tuple[CreativeAction, ...]:
        """Convert validated Gemini visual hypotheses into creative proposals.

        These proposals pass through the existing recommendation evidence
        validator. They never enter the budget allocator or performance
        calculations.
        """

        delivered_ad_ids = {
            str(delivery.ad.get("ad_id", "")).strip()
            for scope in evidence.scopes
            for delivery in scope.deliveries
            if delivery.ad.get("ad_id")
        }

        ads_by_id = {
            str(ad.get("ad_id", "")).strip(): ad
            for ad in evidence.campaign_ads
            if ad.get("ad_id")
        }

        actions: list[CreativeAction] = []
        seen: set[tuple[str, str, str, str]] = set()

        for record in inspections:
            if not isinstance(record, Mapping):
                continue

            if record.get("case_id") != request.case_id:
                continue

            ad_id = record.get("ad_variant_id")
            asset_path = record.get("asset")

            if (
                not isinstance(ad_id, str)
                or not ad_id.strip()
                or not isinstance(asset_path, str)
                or not asset_path.strip()
            ):
                continue

            ad_id = ad_id.strip()
            asset_path = asset_path.strip()

            if ad_id not in delivered_ad_ids:
                continue

            ad = ads_by_id.get(ad_id)
            if ad is None:
                continue

            media_paths: set[str] = set()

            media_path = ad.get("media_path")
            if isinstance(media_path, str) and media_path.strip():
                media_paths.add(media_path.strip())

            listed_paths = ad.get("media_paths")
            if isinstance(listed_paths, (list, tuple)):
                media_paths.update(
                    item.strip()
                    for item in listed_paths
                    if isinstance(item, str) and item.strip()
                )

            if asset_path not in media_paths:
                continue

            result = record.get("result")
            if not isinstance(result, Mapping):
                continue

            if result.get("status") != "gemini_analyzed":
                continue

            gemini = result.get("gemini_inspection")
            if not isinstance(gemini, Mapping):
                continue

            if gemini.get("status") != "success":
                continue

            analysis = gemini.get("analysis")
            if not isinstance(analysis, Mapping):
                continue

            observations = analysis.get("observations")
            if (
                not isinstance(observations, list)
                or not observations
                or not any(isinstance(item, Mapping) for item in observations)
            ):
                continue

            suggestion = analysis.get("suggested_test")
            if not isinstance(suggestion, Mapping):
                continue

            element = suggestion.get("element")
            proposed_change = suggestion.get("proposed_change")
            suggestion_reason = suggestion.get("reason")

            if not all(
                isinstance(value, str) and value.strip()
                for value in (element, proposed_change, suggestion_reason)
            ):
                continue

            element = element.strip()
            proposed_change = proposed_change.strip()
            suggestion_reason = suggestion_reason.strip()

            duplicate_key = (
                ad_id,
                asset_path,
                element.casefold(),
                proposed_change.casefold(),
            )
            if duplicate_key in seen:
                continue
            seen.add(duplicate_key)

            model = gemini.get("model")
            model_label = (
                model.strip()
                if isinstance(model, str) and model.strip()
                else "Gemini"
            )

            actions.append(
                CreativeAction(
                    ad_variant_id=ad_id,
                    element=element,
                    proposed_change=proposed_change,
                    # Cite the catalog record; a file path is not a source ID.
                    source_ids=(ad_id,),
                    reference=asset_path,
                    reason=(
                        f"{model_label} visual test hypothesis: "
                        f"{suggestion_reason} "
                        "This is not performance or conversion evidence."
                    ),
                    source_id=ad_id,
                )
            )

        return tuple(actions)

    def plan_request(
        self,
        request: MarketingRequest,
        proposals: Sequence[AllocationProposal] | _AutomaticProposals = (
            _AUTOMATIC_PROPOSALS
        ),
        *,
        creative_actions: Sequence[CreativeAction] = (),
        proposed_comparisons: Sequence[ProposedComparison] = (),
    ) -> CampaignPlan:
        """Return a structured plan for one request using existing layers."""

        if not isinstance(request, MarketingRequest):
            raise CampaignAgentError(
                "request must be a MarketingRequest"
            )

        # Preserve whether proposals were generated automatically
        # or explicitly supplied by the caller.
        automatic_proposals = isinstance(
            proposals,
            _AutomaticProposals,
        )

        validated_proposals = (
            None
            if automatic_proposals
            else _validate_sequence(
                proposals,
                "proposals",
                AllocationProposal,
            )
        )

        validated_creative_actions = _validate_sequence(
            creative_actions,
            "creative_actions",
            CreativeAction,
        )

        validated_comparisons = _validate_sequence(
            proposed_comparisons,
            "proposed_comparisons",
            ProposedComparison,
        )

        brief = self.tools.get_campaign_brief(request)
        evidence = self.tools.get_case_evidence(request)

        if evidence.brief != brief:
            raise CampaignAgentError(
                "Brief lookup and retrieved case evidence disagree"
            )

        verdicts = self._requirement_verdicts(request, evidence)
        if verdicts:
            evidence = replace(evidence, creative_verdicts=verdicts)

        # Creative inspection remains descriptive and independent
        # of deterministic campaign calculations.
        creative_inspections = self._inspect_one_creative_asset(
            request,
            evidence,
        )

        # Gemini may contribute validated creative test hypotheses only.
        # These remain separate from deterministic metrics and allocation.
        gemini_creative_actions = self._gemini_creative_actions(
            request,
            evidence,
            creative_inspections,
        )

        metrics = self.tools.query_performance(request, evidence)

        # The model picks its own evidence here. Its findings are used after the
        # allocation and are never passed to it.
        investigation = self.evidence_agent.investigate(request, evidence, metrics)
        self.investigations.append(investigation)

        try:
            allocation = allocate_budget(
                request,
                evidence,
                validated_proposals,
            )
        except AllocationError as exc:
            raise CampaignAgentError(
                f"Allocation proposal validation failed: {exc}"
            ) from exc

        if allocation.metrics != metrics:
            raise CampaignAgentError(
                "Task 3 metrics differ between the agent "
                "and allocation layers"
            )

        try:
            recommendations = build_recommendation_layer(
                request,
                evidence,
                allocation,
                creative_actions=validated_creative_actions,
                proposed_comparisons=validated_comparisons,
                model_actions=(
                    *_model_creative_actions(investigation, evidence),
                    *gemini_creative_actions,
                ),
                model_tests=_model_tests(investigation),
                model_claims=_model_claims(investigation),
            )
        except RecommendationError as exc:
            raise CampaignAgentError(
                f"Recommendation input validation failed: {exc}"
            ) from exc

        return CampaignPlan(
            request=request,
            brief=brief,
            evidence=evidence,
            metrics=metrics,
            allocation=allocation,
            recommendations=recommendations,
            creative_inspections=creative_inspections,
            automatic_proposals=automatic_proposals,
            investigation=investigation,
            human_review=tuple(
                review_items(request, evidence, allocation, investigation.findings)
            ),
        )

    def plan_requests(
        self,
        requests: Iterable[MarketingRequest],
        proposals_by_case: Mapping[
            str,
            Sequence[AllocationProposal],
        ] | None = None,
        *,
        creative_actions_by_case: Mapping[
            str,
            Sequence[CreativeAction],
        ] | None = None,
        comparisons_by_case: Mapping[
            str,
            Sequence[ProposedComparison],
        ] | None = None,
    ) -> list[CampaignPlan]:
        """Plan requests in their original input order."""

        if isinstance(requests, (str, bytes, bytearray)):
            raise CampaignAgentError(
                "requests must be an iterable of requests"
            )

        try:
            request_list = list(requests)
        except TypeError as exc:
            raise CampaignAgentError(
                "requests must be an iterable of requests"
            ) from exc

        case_ids: list[str] = []

        for request in request_list:
            if not isinstance(request, MarketingRequest):
                raise CampaignAgentError(
                    "requests must contain MarketingRequest values"
                )

            case_ids.append(request.case_id)

        if len(case_ids) != len(set(case_ids)):
            raise CampaignAgentError(
                "requests contain duplicate case_id values"
            )

        proposal_map = _validate_case_map(
            proposals_by_case,
            case_ids,
            "proposals_by_case",
            AllocationProposal,
        )

        creative_map = _validate_case_map(
            creative_actions_by_case,
            case_ids,
            "creative_actions_by_case",
            CreativeAction,
        )

        comparison_map = _validate_case_map(
            comparisons_by_case,
            case_ids,
            "comparisons_by_case",
            ProposedComparison,
        )

        return [
            self.plan_request(
                request,
                proposal_map.get(
                    request.case_id,
                    _AUTOMATIC_PROPOSALS,
                ),
                creative_actions=creative_map.get(
                    request.case_id,
                    (),
                ),
                proposed_comparisons=comparison_map.get(
                    request.case_id,
                    (),
                ),
            )
            for request in request_list
        ]


def _model_creative_actions(
    investigation: Investigation, evidence: CaseEvidence,
) -> tuple[CreativeAction, ...]:
    """Turn checked model recommendations into creative actions.

    A visual reference is accepted only if the model really inspected that ad in
    this session. Copy references must be the ad's exact words.
    """
    ads = {str(ad["ad_id"]): ad for ad in evidence.campaign_ads}
    inspected = {
        str(step["arguments"]["ad_id"]) for step in investigation.steps
        if step.get("tool") == "inspect_creative"
        and any("answer" in item for item in step.get("seen") or ())
    }
    actions = []
    for item in investigation.findings.get("creative_recommendations") or ():
        ad_id, reference = item["ad_id"], item["reference"].strip().strip("\u201c\u201d\"")
        in_copy = reference and reference in str(ads[ad_id].get("ad_copy") or "")
        media = ads[ad_id].get("media_paths") or ()
        if not in_copy and (ad_id not in inspected or not media):
            continue
        seen = "" if in_copy else f" Seen in the asset: {reference}."
        actions.append(CreativeAction(
            ad_variant_id=ad_id,
            element=item["element"],
            proposed_change=item["proposed_change"],
            source_ids=tuple(dict.fromkeys((ad_id, *(
                i for i in item["source_ids"] if i.startswith(_CITABLE)
            )))),
            reference=reference if in_copy else str(media[0]),
            reason=f"{item['reason']}{seen} Suggested by {investigation.model}; not a proven result.",
            source_id=ad_id,
        ))
    return tuple(actions)


def _model_tests(investigation: Investigation) -> tuple[Mapping[str, object], ...]:
    return tuple(investigation.findings.get("tests") or ())


def _model_claims(investigation: Investigation) -> tuple[tuple[str, str], ...]:
    """Return ``(source_id, claim)`` pairs for the evidence column."""
    return tuple(
        (source, f"{investigation.model} noted: {item['claim']}")
        for item in investigation.findings.get("evidence") or ()
        for source in item["source_ids"][:1] if source.startswith(_CITABLE)
    )[:6]


_CITABLE = (
    "ad_", "scope_", "delivery_", "outcome-report_", "secondary-report_",
    "ad-limit_", "ab-test_", "arm_", "video-segment_",
)

T = TypeVar("T")


def _creative_context(
    ad: Mapping[str, object],
    request: MarketingRequest,
) -> str:
    """Give the model the caption and goal, without any performance data."""
    return (
        f"Brand: {ad.get('brand') or 'unknown'}\n"
        f"Delivered caption: {ad.get('ad_copy') or '(none)'}\n"
        f"Delivered CTA: {ad.get('cta') or '(none)'}\n"
        f"Qualifying outcome: {request.success_event}"
    )


def _validate_sequence(
    values: object,
    name: str,
    expected_type: type[T],
) -> Sequence[T]:
    """Validate a sequence and its elements without silently coercing them."""

    if isinstance(values, (str, bytes, bytearray)) or not isinstance(
        values,
        Sequence,
    ):
        raise CampaignAgentError(
            f"{name} must be a sequence of "
            f"{expected_type.__name__} values"
        )

    for index, item in enumerate(values):
        if not isinstance(item, expected_type):
            raise CampaignAgentError(
                f"{name}[{index}] must be a "
                f"{expected_type.__name__} value"
            )

    return values


def _validate_case_map(
    values: Mapping[str, Sequence[object]] | None,
    case_ids: Sequence[str],
    name: str,
    expected_type: type[T],
) -> Mapping[str, Sequence[T]]:
    """Validate case mappings, keys, and every mapped sequence."""

    if values is None:
        return {}

    if not isinstance(values, Mapping):
        raise CampaignAgentError(
            f"{name} must be a mapping keyed by case_id"
        )

    if any(not isinstance(case_id, str) for case_id in values):
        raise CampaignAgentError(
            f"{name} keys must be case_id strings"
        )

    unknown = set(values) - set(case_ids)

    if unknown:
        raise CampaignAgentError(
            f"{name} contains unknown case_id values: "
            f"{', '.join(sorted(unknown))}"
        )

    validated: dict[str, Sequence[T]] = {}

    for case_id, items in values.items():
        validated[case_id] = _validate_sequence(
            items,
            f"{name}[{case_id!r}]",
            expected_type,
        )

    return validated


def _compact_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
