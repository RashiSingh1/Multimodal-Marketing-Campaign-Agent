
"""Case-scoped retrieval of dated evidence without metric aggregation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Mapping

from data.database import ReadOnlyDatabase, Record
from data.request_loader import (
    CampaignBrief,
    MarketingRequest,
    load_campaign_brief,
)
from data.settlement import is_settled


class EvidenceRetrievalError(RuntimeError):
    """Raised when request evidence is inconsistent or cannot be retrieved."""


class CaseNotFoundError(EvidenceRetrievalError):
    """Raised when a request's case_id has no scope records."""


@dataclass(frozen=True)
class ReportEvidence:
    record: Mapping[str, object]
    settled_as_of: bool | None


@dataclass(frozen=True)
class DeliveryEvidence:
    delivery: Mapping[str, object]
    scope: Mapping[str, object]
    ad: Mapping[str, object]
    outcomes: tuple[ReportEvidence, ...]
    secondary_reports: tuple[ReportEvidence, ...]
    video_segments: tuple[ReportEvidence, ...]


@dataclass(frozen=True)
class ComparisonEvidence:
    comparison_id: str
    assignments: tuple[Mapping[str, object], ...]
    deliveries: tuple[DeliveryEvidence, ...]


@dataclass(frozen=True)
class ScopeEvidence:
    scope: Mapping[str, object]
    deliveries: tuple[DeliveryEvidence, ...]
    ad_limits: tuple[Mapping[str, object], ...]


@dataclass(frozen=True)
class CaseEvidence:
    case_id: str
    as_of: date
    brief: CampaignBrief
    campaign_ads: tuple[Mapping[str, object], ...]
    scopes: tuple[ScopeEvidence, ...]
    comparisons: tuple[ComparisonEvidence, ...]
    peer_deliveries: tuple[DeliveryEvidence, ...] = ()
    # Structured model verdicts on signed creative requirements. The agent adds
    # them after retrieval so every later stage reads the same evidence.
    creative_verdicts: tuple[Mapping[str, object], ...] = ()


class EvidenceRetriever:
    """Retrieve source-preserving case evidence subject to the request cutoff."""

    def __init__(
        self,
        database: ReadOnlyDatabase | None = None,
        dataset_dir: str | Path | None = None,
        campaign_briefs_dir: str | Path | None = None,
    ) -> None:
        self._owns_database = database is None

        if dataset_dir is None:
            dataset_dir = Path(__file__).resolve().parents[2] / "dataset"

        self.dataset_dir = Path(dataset_dir)
        self.database = database or ReadOnlyDatabase(self.dataset_dir)

        self.campaign_briefs_dir = (
            Path(campaign_briefs_dir)
            if campaign_briefs_dir is not None
            else self.dataset_dir / "campaign_briefs"
        )

    def __enter__(self) -> EvidenceRetriever:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_database:
            self.database.close()

    def retrieve(self, request: MarketingRequest) -> CaseEvidence:
        """Return the case's dated source records without combining metrics."""

        brief = load_campaign_brief(
            request.campaign_id,
            self.campaign_briefs_dir,
        )

        scopes = self.database.get_scopes_by_case_id(request.case_id)

        if not scopes:
            raise CaseNotFoundError(
                f"No scope records found for case_id {request.case_id!r}"
            )

        campaign_ads = self._with_media_paths(
            self.database.get_ads_by_campaign_id(request.campaign_id)
        )

        scope_ids = [str(scope["scope_id"]) for scope in scopes]

        historical_deliveries = self._filter_deliveries(
            self.database.get_deliveries_by_scope_ids(scope_ids),
            request.as_of,
        )

        deliveries = self._build_delivery_evidence(
            historical_deliveries,
            request.as_of,
        )

        case_delivery_ids = {
            str(delivery.delivery.get("delivery_id", ""))
            for delivery in deliveries
        }

        peer_ad_ids = [
            str(ad["ad_id"])
            for ad in campaign_ads
            if ad.get("ad_id")
            and str(ad.get("ad_source", "")).lower() == "peer"
        ]

        peer_delivery_rows = [
            row
            for row in self._filter_deliveries(
                self.database.get_deliveries_by_ad_ids(peer_ad_ids),
                request.as_of,
            )
            if str(row.get("delivery_id", "")) not in case_delivery_ids
        ]

        peer_deliveries = self._build_delivery_evidence(
            peer_delivery_rows,
            request.as_of,
        )

        for delivery in peer_deliveries:
            if (
                str(delivery.ad.get("campaign_id", "")) != request.campaign_id
                or str(delivery.ad.get("ad_source", "")).lower() != "peer"
            ):
                raise EvidenceRetrievalError(
                    f"Peer delivery {delivery.delivery.get('delivery_id')!r} "
                    "does not link to a peer ad in the request campaign"
                )

        deliveries_by_scope: dict[str, list[DeliveryEvidence]] = {
            scope_id: [] for scope_id in scope_ids
        }

        for delivery in deliveries:
            scope_id = str(delivery.delivery["scope_id"])
            deliveries_by_scope[scope_id].append(delivery)

        ad_limits = self._filter_ad_limits(
            self.database.get_ad_limits_by_scope_ids(scope_ids),
            request.as_of,
        )

        limits_by_scope: dict[str, list[Record]] = {
            scope_id: [] for scope_id in scope_ids
        }

        for limit in ad_limits:
            scope_id = str(limit["scope_id"])

            if scope_id in limits_by_scope:
                limits_by_scope[scope_id].append(limit)

        comparisons = self._retrieve_comparisons(
            deliveries,
            request.as_of,
        )

        return CaseEvidence(
            case_id=request.case_id,
            as_of=request.as_of,
            brief=brief,
            campaign_ads=tuple(campaign_ads),
            scopes=tuple(
                ScopeEvidence(
                    scope=scope,
                    deliveries=tuple(
                        deliveries_by_scope[str(scope["scope_id"])]
                    ),
                    ad_limits=tuple(
                        limits_by_scope[str(scope["scope_id"])]
                    ),
                )
                for scope in scopes
            ),
            comparisons=tuple(comparisons),
            peer_deliveries=tuple(peer_deliveries),
        )

    def _build_delivery_evidence(
        self,
        deliveries: list[Record],
        as_of: date,
    ) -> list[DeliveryEvidence]:
        if not deliveries:
            return []

        delivery_ids = [
            str(row["delivery_id"])
            for row in deliveries
        ]

        scopes = self.database.get_scopes_by_scope_ids(
            str(row["scope_id"])
            for row in deliveries
            if row.get("scope_id")
        )

        scopes_by_id = {
            str(scope["scope_id"]): scope
            for scope in scopes
        }

        missing_scope_ids = sorted(
            {
                str(row["scope_id"])
                for row in deliveries
                if row.get("scope_id")
                and str(row["scope_id"]) not in scopes_by_id
            }
        )

        if missing_scope_ids:
            raise EvidenceRetrievalError(
                "Delivery rows reference missing scope IDs: "
                + ", ".join(missing_scope_ids)
            )

        ads = self._with_media_paths(
            self.database.get_ads_by_ids(
                str(row["ad_id"])
                for row in deliveries
                if row.get("ad_id")
            )
        )

        ads_by_id = {
            str(ad["ad_id"]): ad
            for ad in ads
        }

        missing_ad_ids = sorted(
            {
                str(row["ad_id"])
                for row in deliveries
                if row.get("ad_id")
                and str(row["ad_id"]) not in ads_by_id
            }
        )

        if missing_ad_ids:
            raise EvidenceRetrievalError(
                "Delivery rows reference missing ad IDs: "
                + ", ".join(missing_ad_ids)
            )

        outcomes = self._dated_reports(
            self.database.get_outcome_reports_by_delivery_ids(
                delivery_ids
            ),
            as_of,
            "settles_on",
        )

        secondary = self._dated_reports(
            self.database.get_secondary_reports_by_delivery_ids(
                delivery_ids
            ),
            as_of,
            "settles_on",
        )

        videos = self._dated_reports(
            self.database.get_video_segment_metrics_by_delivery_ids(
                delivery_ids
            ),
            as_of,
            None,
        )

        outcomes_by_delivery = _group_by_delivery_id(outcomes)
        secondary_by_delivery = _group_by_delivery_id(secondary)
        videos_by_delivery = _group_by_delivery_id(videos)

        evidence: list[DeliveryEvidence] = []

        for delivery in deliveries:
            delivery_id = str(delivery["delivery_id"])
            scope_id = str(delivery.get("scope_id", ""))

            scope = scopes_by_id.get(scope_id)

            if scope is None:
                raise EvidenceRetrievalError(
                    f"Delivery {delivery_id!r} has no scope_id "
                    "or matching scope record"
                )

            ad_id = str(delivery.get("ad_id", ""))
            ad = ads_by_id.get(ad_id)

            if ad is None:
                raise EvidenceRetrievalError(
                    f"Delivery {delivery_id!r} has no ad_id "
                    "or matching ad catalog record"
                )

            evidence.append(
                DeliveryEvidence(
                    delivery=delivery,
                    scope=scope,
                    ad=ad,
                    outcomes=tuple(
                        outcomes_by_delivery.get(delivery_id, [])
                    ),
                    secondary_reports=tuple(
                        secondary_by_delivery.get(delivery_id, [])
                    ),
                    video_segments=tuple(
                        videos_by_delivery.get(delivery_id, [])
                    ),
                )
            )

        return evidence

    def _retrieve_comparisons(
        self,
        case_deliveries: list[DeliveryEvidence],
        as_of: date,
    ) -> list[ComparisonEvidence]:
        """Retrieve A/B comparisons without exposing future assignments."""

        if not case_deliveries:
            return []

        case_delivery_ids = [
            str(item.delivery["delivery_id"])
            for item in case_deliveries
        ]

        relevant_assignments = self._filter_reported_records(
            self.database.get_ab_tests_by_delivery_ids(
                case_delivery_ids
            ),
            as_of,
        )

        comparison_ids = sorted(
            {
                str(row["comparison_id"])
                for row in relevant_assignments
                if row.get("comparison_id")
            }
        )

        if not comparison_ids:
            return []

        all_assignments = self._filter_reported_records(
            self.database.get_ab_tests_by_comparison_ids(
                comparison_ids
            ),
            as_of,
        )

        comparison_delivery_ids: set[str] = set()

        for assignment in all_assignments:
            delivery_id = assignment.get("delivery_id")

            if not delivery_id:
                raise EvidenceRetrievalError(
                    "A/B assignment has no delivery_id: "
                    f"{_source_identifier(assignment)}"
                )

            comparison_delivery_ids.add(str(delivery_id))

        if not comparison_delivery_ids:
            return []

        all_linked_deliveries = self.database.get_deliveries_by_ids(
            comparison_delivery_ids
        )

        present_delivery_ids = {
            str(delivery["delivery_id"])
            for delivery in all_linked_deliveries
        }

        missing_delivery_ids = sorted(
            comparison_delivery_ids - present_delivery_ids
        )

        if missing_delivery_ids:
            raise EvidenceRetrievalError(
                "A/B assignments reference missing delivery IDs: "
                + ", ".join(missing_delivery_ids)
            )

        eligible_linked_deliveries = self._filter_deliveries(
            all_linked_deliveries,
            as_of,
        )

        eligible_delivery_ids = {
            str(delivery["delivery_id"])
            for delivery in eligible_linked_deliveries
        }

        eligible_assignments = [
            assignment
            for assignment in all_assignments
            if str(assignment["delivery_id"]) in eligible_delivery_ids
        ]

        if not eligible_assignments:
            return []

        eligible_delivery_evidence = self._build_delivery_evidence(
            eligible_linked_deliveries,
            as_of,
        )

        deliveries_by_id = {
            str(item.delivery["delivery_id"]): item
            for item in eligible_delivery_evidence
        }

        assignments_by_comparison: dict[str, list[Record]] = {}

        for assignment in eligible_assignments:
            comparison_id = str(assignment["comparison_id"])

            assignments_by_comparison.setdefault(
                comparison_id,
                [],
            ).append(assignment)

        results: list[ComparisonEvidence] = []

        for comparison_id in comparison_ids:
            assignments = assignments_by_comparison.get(
                comparison_id,
                [],
            )

            if not assignments:
                continue

            related_delivery_ids = sorted(
                {
                    str(assignment["delivery_id"])
                    for assignment in assignments
                }
            )

            related_deliveries = tuple(
                deliveries_by_id[delivery_id]
                for delivery_id in related_delivery_ids
                if delivery_id in deliveries_by_id
            )

            results.append(
                ComparisonEvidence(
                    comparison_id=comparison_id,
                    assignments=tuple(assignments),
                    deliveries=related_deliveries,
                )
            )

        return results

    @staticmethod
    def _filter_deliveries(
        deliveries: list[Record],
        as_of: date,
    ) -> list[Record]:
        eligible: list[Record] = []

        for delivery in deliveries:
            delivery_date = _parse_record_date(
                delivery.get("delivery_date"),
                "delivery_date",
                str(delivery.get("delivery_id", "<unknown delivery>")),
            )

            if delivery_date is not None and delivery_date <= as_of:
                eligible.append(delivery)

        return eligible

    @staticmethod
    def _filter_reported_records(
        records: list[Record],
        as_of: date,
    ) -> list[Record]:
        eligible: list[Record] = []

        for record in records:
            reported_on = _parse_record_date(
                record.get("reported_on"),
                "reported_on",
                _source_identifier(record),
            )

            if reported_on is not None and reported_on <= as_of:
                eligible.append(record)

        return eligible

    @classmethod
    def _dated_reports(
        cls,
        records: list[Record],
        as_of: date,
        settlement_field: str | None,
    ) -> list[ReportEvidence]:
        evidence: list[ReportEvidence] = []

        for record in cls._filter_reported_records(records, as_of):
            if settlement_field is None:
                settled = None
            else:
                settles_on = _parse_record_date(
                    record.get(settlement_field),
                    settlement_field,
                    _source_identifier(record),
                    optional=True,
                )

                settled = is_settled(record, settles_on, as_of)

            evidence.append(
                ReportEvidence(
                    record=record,
                    settled_as_of=settled,
                )
            )

        return evidence

    @staticmethod
    def _filter_ad_limits(
        records: list[Record],
        as_of: date,
    ) -> list[Record]:
        eligible: list[Record] = []

        for record in records:
            reported_on = _parse_record_date(
                record.get("reported_on"),
                "reported_on",
                _source_identifier(record),
            )

            effective_on = _parse_record_date(
                record.get("effective_on"),
                "effective_on",
                _source_identifier(record),
            )

            if (
                reported_on is not None
                and effective_on is not None
                and reported_on <= as_of
                and effective_on <= as_of
            ):
                eligible.append(record)

        return eligible

    @staticmethod
    def _with_media_paths(
        ads: list[Record],
    ) -> list[Record]:
        normalized: list[Record] = []

        for ad in ads:
            result = dict(ad)
            result["media_paths"] = split_media_paths(
                result.get("media_path")
            )
            normalized.append(result)

        return normalized


def split_media_paths(media_path: object) -> list[str]:
    """Split catalog paths while retaining the original media_path field."""

    if not isinstance(media_path, str):
        return []

    return [
        path.strip()
        for path in media_path.splitlines()
        if path.strip()
    ]


def _group_by_delivery_id(
    records: list[ReportEvidence],
) -> dict[str, list[ReportEvidence]]:
    grouped: dict[str, list[ReportEvidence]] = {}

    for evidence in records:
        delivery_id = str(evidence.record["delivery_id"])

        grouped.setdefault(
            delivery_id,
            [],
        ).append(evidence)

    return grouped


def _parse_record_date(
    value: object,
    field: str,
    source_id: str,
    optional: bool = False,
) -> date | None:
    if (
        value is None
        or value == ""
        or (isinstance(value, str) and not value.strip())
    ):
        if optional:
            return None

        raise EvidenceRetrievalError(
            f"Missing {field} for source {source_id}"
        )

    if not isinstance(value, str):
        raise EvidenceRetrievalError(
            f"Invalid {field} for source {source_id}: "
            f"expected date text, got {type(value).__name__}"
        )

    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")
            ).date()
        except ValueError as exc:
            raise EvidenceRetrievalError(
                f"Invalid ISO date in {field} "
                f"for source {source_id}: {value!r}"
            ) from exc


def _source_identifier(
    record: Mapping[str, object],
) -> str:
    for key in (
        "report_id",
        "segment_report_id",
        "limit_id",
        "comparison_id",
        "delivery_id",
    ):
        if record.get(key):
            return str(record[key])

    return "<unknown source>"
