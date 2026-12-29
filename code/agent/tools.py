"""Bounded, source-preserving tools for campaign evidence access."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Mapping

from analysis.metrics import MetricAnalysis, calculate_metrics
from data.database import ReadOnlyDatabase
from data.evidence_retriever import (
    CaseEvidence,
    DeliveryEvidence,
    EvidenceRetriever,
    split_media_paths,
)
from data.request_loader import (
    CampaignBrief,
    MarketingRequest,
    load_campaign_brief,
)


class AgentToolError(ValueError):
    """Raised when a tool request is outside the supplied case evidence."""


@dataclass(frozen=True)
class CreativeAssetReference:
    path: str
    exists: bool


@dataclass(frozen=True)
class CreativeInspection:
    """Catalog and delivery evidence; it does not infer visual content."""

    ad: Mapping[str, object]
    assets: tuple[CreativeAssetReference, ...]
    deliveries: tuple[Mapping[str, object], ...]
    outcome_reports: tuple[Mapping[str, object], ...]
    secondary_reports: tuple[Mapping[str, object], ...]
    video_segments: tuple[Mapping[str, object], ...]
    source_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "ad": dict(self.ad),
            "assets": [
                {"path": asset.path, "exists": asset.exists}
                for asset in self.assets
            ],
            "deliveries": [dict(delivery) for delivery in self.deliveries],
            "outcome_reports": [
                dict(report) for report in self.outcome_reports
            ],
            "secondary_reports": [
                dict(report) for report in self.secondary_reports
            ],
            "video_segments": [
                dict(segment) for segment in self.video_segments
            ],
            "source_ids": list(self.source_ids),
        }


class CampaignAgentTools:
    """Expose brief, metrics, and creative records within one request's case."""

    def __init__(
        self,
        dataset_dir: str | Path | None = None,
        database: ReadOnlyDatabase | None = None,
    ) -> None:
        self.dataset_dir = (
            Path(dataset_dir)
            if dataset_dir is not None
            else Path(__file__).resolve().parents[2] / "dataset"
        )
        self._owns_database = database is None
        self.database = (
            database if database is not None else ReadOnlyDatabase(self.dataset_dir)
        )
        self._evidence_retriever = EvidenceRetriever(
            database=self.database,
            dataset_dir=self.dataset_dir,
        )

    def __enter__(self) -> CampaignAgentTools:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_database:
            self.database.close()

    def get_campaign_brief(self, request: MarketingRequest) -> CampaignBrief:
        """Load the brief by the request's campaign ID."""
        return load_campaign_brief(
            request.campaign_id,
            self.dataset_dir / "campaign_briefs",
        )

    def get_case_evidence(self, request: MarketingRequest) -> CaseEvidence:
        """Retrieve dated records for this request's case and campaign."""
        return self._evidence_retriever.retrieve(request)

    def query_performance(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
    ) -> MetricAnalysis:
        """Calculate existing deterministic metrics for validated case evidence."""
        _validate_evidence(request, evidence)
        return calculate_metrics(request, evidence)

    def inspect_creative(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
        ad_variant_id: str,
    ) -> CreativeInspection:
        """Return catalog fields and linked, cutoff-eligible creative records."""
        _validate_evidence(request, evidence)
        if not isinstance(ad_variant_id, str):
            raise AgentToolError("ad_variant_id must be text")
        target_ad_id = ad_variant_id.strip()
        if not target_ad_id:
            raise AgentToolError("ad_variant_id must not be empty")

        ad_records: list[Mapping[str, object]] = [
            ad
            for ad in evidence.campaign_ads
            if str(ad.get("ad_id", "")) == target_ad_id
        ]
        linked_deliveries = _case_deliveries(request, evidence)
        matching_deliveries = [
            delivery
            for delivery in linked_deliveries
            if str(delivery.ad.get("ad_id", "")) == target_ad_id
        ]
        if any(
            str(ad.get("ad_source", "")).lower() == "peer"
            for ad in ad_records
        ):
            matching_deliveries.extend(
                delivery
                for delivery in evidence.peer_deliveries
                if str(delivery.ad.get("ad_id", "")) == target_ad_id
            )
        ad_records.extend(delivery.ad for delivery in matching_deliveries)
        if not ad_records:
            raise AgentToolError(
                f"Ad {target_ad_id!r} is not present in this case's evidence"
            )

        ad = _consistent_ad_record(target_ad_id, ad_records)
        if str(ad.get("campaign_id", "")) != request.campaign_id:
            raise AgentToolError(
                f"Ad {target_ad_id!r} belongs to campaign "
                f"{ad.get('campaign_id')!r}, not request campaign "
                f"{request.campaign_id!r}"
            )
        media_paths = _media_paths(ad)
        root = Path(evidence.brief.path).resolve().parent.parent
        assets = tuple(
            CreativeAssetReference(
                path=media_path,
                exists=_resolve_asset(root, media_path),
            )
            for media_path in media_paths
        )

        delivery_records: list[Mapping[str, object]] = []
        outcome_reports: list[Mapping[str, object]] = []
        secondary_reports: list[Mapping[str, object]] = []
        video_segments: list[Mapping[str, object]] = []
        source_ids = [target_ad_id]
        seen_delivery_ids: set[str] = set()
        seen_segment_ids: dict[str, dict[str, object]] = {}
        for delivery in matching_deliveries:
            delivery_id = _required_id(
                delivery.delivery,
                "delivery_id",
                "delivery",
            )
            scope_id = _required_id(delivery.scope, "scope_id", "scope")
            if delivery_id in seen_delivery_ids:
                continue
            seen_delivery_ids.add(delivery_id)
            source_ids.extend((scope_id, delivery_id))
            delivery_records.append(
                {
                    "delivery": dict(delivery.delivery),
                    "scope": dict(delivery.scope),
                }
            )
            for report in delivery.outcomes:
                record = dict(report.record)
                report_id = str(record.get("report_id", "")).strip()
                if not report_id:
                    continue
                outcome_reports.append(
                    {
                        "record": record,
                        "settled_as_of": report.settled_as_of,
                    }
                )
                source_ids.append(report_id)
            for report in delivery.secondary_reports:
                record = dict(report.record)
                report_id = str(record.get("report_id", "")).strip()
                if not report_id:
                    continue
                secondary_reports.append(
                    {
                        "record": record,
                        "settled_as_of": report.settled_as_of,
                    }
                )
                source_ids.append(report_id)
            for segment in delivery.video_segments:
                record = dict(segment.record)
                segment_id = _required_id(
                    record,
                    "segment_report_id",
                    "video segment",
                )
                if str(record.get("delivery_id", "")) != delivery_id:
                    raise AgentToolError(
                        f"Video segment {segment_id!r} is linked to another delivery"
                    )
                if not _date_on_or_before(
                    record.get("reported_on"),
                    request.as_of,
                    "reported_on",
                    segment_id,
                ):
                    continue
                previous = seen_segment_ids.get(segment_id)
                if previous is not None:
                    if previous != record:
                        raise AgentToolError(
                            f"Conflicting records for video segment {segment_id!r}"
                        )
                    continue
                seen_segment_ids[segment_id] = record
                video_segments.append(record)
                source_ids.append(segment_id)
            if str(delivery.delivery.get("scope_id", "")) != scope_id:
                raise AgentToolError(
                    f"Delivery {delivery_id!r} is linked to another scope"
                )

        return CreativeInspection(
            ad=ad,
            assets=assets,
            deliveries=tuple(delivery_records),
            outcome_reports=tuple(outcome_reports),
            secondary_reports=tuple(secondary_reports),
            video_segments=tuple(video_segments),
            source_ids=tuple(dict.fromkeys(source_ids)),
        )


def _validate_evidence(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> None:
    if evidence.case_id != request.case_id:
        raise AgentToolError("Evidence case_id does not match the request")
    if evidence.as_of != request.as_of:
        raise AgentToolError("Evidence as_of does not match the request")
    if evidence.brief.campaign_id != request.campaign_id:
        raise AgentToolError("Evidence campaign brief does not match the request")


def _case_deliveries(
    request: MarketingRequest,
    evidence: CaseEvidence,
) -> list[DeliveryEvidence]:
    result: list[DeliveryEvidence] = []
    seen: dict[str, DeliveryEvidence] = {}
    for scope_evidence in evidence.scopes:
        if str(scope_evidence.scope.get("case_id", "")) != request.case_id:
            raise AgentToolError("Evidence contains a scope from another case")
        scope_id = _required_id(scope_evidence.scope, "scope_id", "scope")
        for delivery in scope_evidence.deliveries:
            delivery_id = _required_id(
                delivery.delivery,
                "delivery_id",
                "delivery",
            )
            if str(delivery.scope.get("case_id", "")) != request.case_id:
                raise AgentToolError(
                    f"Delivery {delivery_id!r} belongs to another case"
                )
            if str(delivery.delivery.get("scope_id", "")) != scope_id:
                raise AgentToolError(
                    f"Delivery {delivery_id!r} is linked to another scope"
                )
            if dict(delivery.scope) != dict(scope_evidence.scope):
                raise AgentToolError(
                    f"Delivery {delivery_id!r} has inconsistent scope dimensions"
                )
            if _date_on_or_before(
                delivery.delivery.get("delivery_date"),
                request.as_of,
                "delivery_date",
                delivery_id,
            ):
                previous = seen.get(delivery_id)
                if previous is not None and previous != delivery:
                    raise AgentToolError(
                        f"Conflicting evidence for delivery {delivery_id!r}"
                    )
                if previous is None:
                    result.append(delivery)
                    seen[delivery_id] = delivery
    for comparison in evidence.comparisons:
        for delivery in comparison.deliveries:
            delivery_id = _required_id(
                delivery.delivery,
                "delivery_id",
                "comparison delivery",
            )
            if str(delivery.scope.get("case_id", "")) != request.case_id:
                raise AgentToolError(
                    f"Comparison delivery {delivery_id!r} belongs to another case"
                )
            if (
                str(delivery.delivery.get("scope_id", ""))
                != str(delivery.scope.get("scope_id", ""))
            ):
                raise AgentToolError(
                    f"Comparison delivery {delivery_id!r} is linked to another scope"
                )
            if _date_on_or_before(
                delivery.delivery.get("delivery_date"),
                request.as_of,
                "delivery_date",
                delivery_id,
            ):
                previous = seen.get(delivery_id)
                if previous is not None and previous != delivery:
                    raise AgentToolError(
                        f"Conflicting evidence for delivery {delivery_id!r}"
                    )
                if previous is None:
                    result.append(delivery)
                    seen[delivery_id] = delivery
    return result


def _consistent_ad_record(
    ad_id: str,
    records: list[Mapping[str, object]],
) -> dict[str, object]:
    fields = (
        "ad_id",
        "campaign_id",
        "ad_source",
        "ad_copy",
        "cta",
        "media_path",
        "media_paths",
    )
    canonical = {field: records[0].get(field) for field in fields}
    for record in records[1:]:
        if any(record.get(field) != canonical[field] for field in fields):
            raise AgentToolError(
                f"Conflicting creative catalog records for ad {ad_id!r}"
            )
    return canonical


def _media_paths(ad: Mapping[str, object]) -> tuple[str, ...]:
    value = ad.get("media_paths")
    if isinstance(value, (tuple, list)):
        paths = tuple(
            item.strip()
            for item in value
            if isinstance(item, str) and item.strip()
        )
        if paths:
            return paths
    return tuple(split_media_paths(ad.get("media_path")))


def _resolve_asset(root: Path, media_path: str) -> bool:
    candidate = (root / media_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return candidate.is_file()


def _required_id(
    record: Mapping[str, object],
    key: str,
    record_type: str,
) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AgentToolError(f"{record_type} record has no {key}")
    return value.strip()


def _date_on_or_before(
    value: object,
    cutoff: date,
    field: str,
    source_id: str,
) -> bool:
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise AgentToolError(
                f"Invalid {field} date on source {source_id!r}: {value!r}"
            ) from exc
    else:
        raise AgentToolError(
            f"Missing or invalid {field} date on source {source_id!r}"
        )
    return parsed <= cutoff