
from __future__ import annotations

import hashlib
import sqlite3
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import Mock

CODE_DIR = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from data.database import DatabaseError, ReadOnlyDatabase, TABLE_SPECS
from data.evidence_retriever import (
    CaseNotFoundError,
    ComparisonEvidence,
    DeliveryEvidence,
    EvidenceRetrievalError,
    EvidenceRetriever,
    split_media_paths,
)
from data.settlement import has_measured_value
from data.request_loader import (
    _parse_minimum_confirmed_outcomes,
    load_campaign_brief,
    load_marketing_requests,
)


DATASET_DIR = REPOSITORY_ROOT / "dataset"
SAMPLE_REQUESTS = DATASET_DIR / "sample_marketing_requests.csv"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class DatabaseAccessTests(unittest.TestCase):
    def test_all_databases_open_and_connections_are_read_only(self) -> None:
        before = {
            spec.filename: _file_sha256(DATASET_DIR / spec.filename)
            for spec in TABLE_SPECS.values()
        }
        with ReadOnlyDatabase(DATASET_DIR) as database:
            self.assertEqual(len(database._connections), 8)
            self.assertTrue(
                all(
                    connection.execute("PRAGMA query_only").fetchone()[0] == 1
                    for connection in database._connections.values()
                )
            )
            with self.assertRaises(sqlite3.OperationalError):
                database._connections["ads"].execute(
                    "UPDATE ads SET brand = ? WHERE ad_id = ?",
                    ("changed", "ad_28"),
                )
            self.assertEqual(database.get_ads_by_ids(["ad_28"])[0]["ad_id"], "ad_28")
        self.assertEqual(
            {
                spec.filename: _file_sha256(DATASET_DIR / spec.filename)
                for spec in TABLE_SPECS.values()
            },
            before,
        )

    def test_parameterized_lookup_returns_empty_for_unknown_case(self) -> None:
        with ReadOnlyDatabase(DATASET_DIR) as database:
            self.assertEqual(
                database.get_scopes_by_case_id("' OR 1=1 --"),
                [],
            )

    def test_missing_database_fails_explicitly(self) -> None:
        with self.assertRaises(DatabaseError):
            ReadOnlyDatabase(DATASET_DIR / "does-not-exist")


class RequestLoadingTests(unittest.TestCase):
    def test_loads_typed_sample_request_and_matching_brief(self) -> None:
        requests = load_marketing_requests(SAMPLE_REQUESTS)
        request = requests[0]
        brief = load_campaign_brief(request.campaign_id, DATASET_DIR / "campaign_briefs")

        self.assertEqual(request.case_id, "case_01")
        self.assertEqual(request.as_of, date(2026, 6, 5))
        self.assertEqual(request.decision_deadline, date(2026, 6, 7))
        self.assertEqual(str(request.budget_usd), "180.0")
        self.assertEqual(request.secondary_operator, "<=")
        self.assertEqual(brief.campaign_id, request.campaign_id)
        self.assertIn("Starbucks", brief.text)
        self.assertIn("objective", request.constraints)

    def test_parses_request_specific_minimum_confirmed_outcome_thresholds(self) -> None:
        requests = load_marketing_requests(DATASET_DIR / "marketing_requests.csv")
        thresholds = {
            request.case_id: request.minimum_confirmed_outcomes
            for request in requests
            if request.minimum_confirmed_outcomes is not None
        }

        self.assertEqual(len(thresholds), 40)
        self.assertEqual(thresholds["case_43"], 9)
        self.assertEqual(thresholds["case_70"], 8)
        self.assertIsNone(requests[0].minimum_confirmed_outcomes)
        self.assertEqual(
            _parse_minimum_confirmed_outcomes(
                "Set a minimum of 3 confirmed qualifying outcomes.",
                "test request",
            ),
            3,
        )
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            _parse_minimum_confirmed_outcomes(
                "At least 3 confirmed outcomes, with a minimum of 4 outcomes.",
                "test request",
            )

    def test_rejects_malformed_required_date_or_numeric(self) -> None:
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / "requests.csv"
            csv_path.write_text(
                "case_id,campaign_id,question,as_of,decision_deadline,budget_usd,"
                "objective,success_event,outcome_value_usd,incentive_cost_usd,"
                "secondary_metric,secondary_operator,secondary_limit_pct\n"
                "case_bad,campaign_03,Question,not-a-date,,10,cost_per_outcome,"
                "purchase,,,returns,<=,8\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Invalid ISO date"):
                load_marketing_requests(csv_path)

            csv_path.write_text(
                "case_id,campaign_id,question,as_of,decision_deadline,budget_usd,"
                "objective,success_event,outcome_value_usd,incentive_cost_usd,"
                "secondary_metric,secondary_operator,secondary_limit_pct\n"
                "case_bad,campaign_03,Question,2026-06-05,,not-a-number,cost_per_outcome,"
                "purchase,,,returns,<=,8\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Invalid numeric"):
                load_marketing_requests(csv_path)


class EvidenceRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.request = load_marketing_requests(SAMPLE_REQUESTS)[0]

    def test_joins_preserve_source_ids_and_scope_dimensions(self) -> None:
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(self.request)

        self.assertEqual(evidence.case_id, self.request.case_id)
        self.assertTrue(evidence.scopes)
        self.assertTrue(
            all(
                {
                    "scope_id",
                    "eligible",
                    "audience",
                    "platform",
                    "region",
                    "channel",
                    "device",
                    "os",
                    "language",
                }.issubset(scope.scope)
                for scope in evidence.scopes
            )
        )
        deliveries = [
            delivery
            for scope in evidence.scopes
            for delivery in scope.deliveries
        ]
        self.assertTrue(deliveries)
        self.assertTrue(all(d.delivery["delivery_id"] for d in deliveries))
        self.assertTrue(all(d.ad["ad_id"] == d.delivery["ad_id"] for d in deliveries))
        self.assertTrue(
            all(
                {
                    "eligible",
                    "audience",
                    "platform",
                    "region",
                    "channel",
                    "device",
                    "os",
                    "language",
                }.issubset(delivery.scope)
                for delivery in deliveries
            )
        )
        reports = [report for d in deliveries for report in d.outcomes]
        self.assertTrue(reports)
        self.assertTrue(all(report.record.get("report_id") for report in reports))
        video_segments = [segment for delivery in deliveries for segment in delivery.video_segments]
        self.assertTrue(video_segments)
        self.assertTrue(
            all(segment.record.get("segment_report_id") for segment in video_segments)
        )
        limits = [limit for scope in evidence.scopes for limit in scope.ad_limits]
        self.assertTrue(limits)
        self.assertTrue(all(limit.get("limit_id") for limit in limits))
        self.assertTrue(evidence.comparisons)
        self.assertTrue(
            all(
                assignment.get("comparison_id")
                and assignment.get("arm_id")
                and assignment.get("delivery_id")
                for comparison in evidence.comparisons
                for assignment in comparison.assignments
            )
        )
        self.assertTrue(
            all(
                {
                    "eligible",
                    "audience",
                    "platform",
                    "region",
                    "channel",
                    "device",
                    "os",
                    "language",
                }.issubset(delivery.scope)
                for comparison in evidence.comparisons
                for delivery in comparison.deliveries
            )
        )

    def test_peer_deliveries_are_separate_and_obey_the_cutoff(self) -> None:
        request = next(
            item
            for item in load_marketing_requests(SAMPLE_REQUESTS)
            if item.case_id == "case_33"
        )
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)
                earlier_evidence = retriever.retrieve(
                    replace(request, as_of=date(2026, 11, 11))
                )

        peer = next(
            item
            for item in evidence.peer_deliveries
            if item.delivery.get("delivery_id") == "delivery_736"
        )
        self.assertEqual(peer.ad.get("ad_id"), "ad_91")
        self.assertEqual(peer.ad.get("ad_source"), "peer")
        self.assertIsNone(peer.scope.get("case_id"))
        self.assertTrue(
            all(
                item.delivery.get("delivery_id") != "delivery_736"
                for scope in evidence.scopes
                for item in scope.deliveries
            )
        )
        self.assertIn(
            "outcome-report_1074",
            {report.record.get("report_id") for report in peer.outcomes},
        )
        self.assertTrue(
            next(
                report.settled_as_of
                for report in peer.outcomes
                if report.record.get("report_id") == "outcome-report_1074"
            )
        )
        self.assertNotIn(
            "delivery_736",
            {
                item.delivery.get("delivery_id")
                for item in earlier_evidence.peer_deliveries
            },
        )

    def test_unknown_case_id_raises_specific_error(self) -> None:
        unknown_request = replace(self.request, case_id="case_not_in_dataset")
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                with self.assertRaises(CaseNotFoundError):
                    retriever.retrieve(unknown_request)

    def test_scope_without_historical_delivery_is_preserved(self) -> None:
        request = replace(
            self.request,
            case_id="case_161",
            campaign_id="campaign_20",
            as_of=date(2026, 9, 26),
        )
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)

        scope = next(scope for scope in evidence.scopes if scope.scope["scope_id"] == "scope_210")
        self.assertEqual(scope.deliveries, ())

    def test_multiple_media_paths_are_split_and_original_is_retained(self) -> None:
        with ReadOnlyDatabase(DATASET_DIR) as database:
            ad = database.get_ads_by_ids(["ad_36"])[0]
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                enriched = retriever._with_media_paths([ad])[0]
        paths = split_media_paths(ad["media_path"])

        self.assertEqual(len(paths), 8)
        self.assertTrue(all(path.startswith("media/dailyobjects/") for path in paths))
        self.assertEqual(enriched["media_path"], ad["media_path"])
        self.assertEqual(enriched["media_paths"], paths)

    def test_cutoff_filters_future_evidence_and_keeps_settlement_separate(self) -> None:
        request = load_marketing_requests(SAMPLE_REQUESTS)[1]
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)

        deliveries = [d for scope in evidence.scopes for d in scope.deliveries]
        self.assertTrue(deliveries)
        for delivery in deliveries:
            self.assertLessEqual(date.fromisoformat(delivery.delivery["delivery_date"]), request.as_of)
            for report in (*delivery.outcomes, *delivery.secondary_reports, *delivery.video_segments):
                self.assertLessEqual(date.fromisoformat(report.record["reported_on"]), request.as_of)
            for report in (*delivery.outcomes, *delivery.secondary_reports):
                settles_on = report.record.get("settles_on")
                self.assertIsNotNone(report.settled_as_of)
                if settles_on and date.fromisoformat(settles_on) > request.as_of:
                    self.assertFalse(report.settled_as_of)
                if not settles_on:
                    # No outstanding settlement: a published value is final.
                    self.assertTrue(report.settled_as_of)
                    self.assertTrue(has_measured_value(report.record))
            self.assertTrue(all(report.settled_as_of is None for report in delivery.video_segments))

        self.assertTrue(
            any(
                not report.settled_as_of
                for delivery in deliveries
                for report in (*delivery.outcomes, *delivery.secondary_reports)
            )
        )

    def test_publication_and_settlement_dates_are_independent(self) -> None:
        records = [
            {
                "report_id": "published-after-cutoff",
                "delivery_id": "delivery_x",
                "reported_on": "2026-06-06",
                "settles_on": "2026-06-07",
            },
            {
                "report_id": "unsettled",
                "delivery_id": "delivery_x",
                "reported_on": "2026-06-04",
                "settles_on": "2026-06-06",
            },
            {
                "report_id": "settled",
                "delivery_id": "delivery_x",
                "reported_on": "2026-06-04",
                "settles_on": "2026-06-05",
            },
            {
                "report_id": "no-settlement-date",
                "delivery_id": "delivery_x",
                "reported_on": "2026-06-04",
                "settles_on": None,
            },
        ]
        dated = EvidenceRetriever._dated_reports(records, date(2026, 6, 5), "settles_on")

        self.assertEqual(
            [report.record["report_id"] for report in dated],
            ["unsettled", "settled", "no-settlement-date"],
        )
        self.assertEqual(
            [report.settled_as_of for report in dated],
            [False, True, False],
        )

    def test_future_and_ineffective_ad_limits_are_excluded(self) -> None:
        request = self.request
        with ReadOnlyDatabase(DATASET_DIR) as database:
            with EvidenceRetriever(database, DATASET_DIR) as retriever:
                evidence = retriever.retrieve(request)

        for scope in evidence.scopes:
            for limit in scope.ad_limits:
                self.assertLessEqual(date.fromisoformat(limit["reported_on"]), request.as_of)
                self.assertLessEqual(date.fromisoformat(limit["effective_on"]), request.as_of)


class ABComparisonEvidenceTests(unittest.TestCase):
    AS_OF = date(2026, 6, 5)

    @staticmethod
    def _assignment(
        arm_id: str,
        delivery_id: str,
        reported_on: str = "2026-06-05",
    ) -> dict[str, str]:
        return {
            "comparison_id": "comparison_test",
            "arm_id": arm_id,
            "delivery_id": delivery_id,
            "assignment_method": "randomized",
            "changed_element": "opening",
            "held_fixed": "audience and placement",
            "reported_on": reported_on,
        }

    @staticmethod
    def _delivery(delivery_id: str, delivery_date: str) -> dict[str, str]:
        return {
            "delivery_id": delivery_id,
            "scope_id": f"scope_{delivery_id}",
            "delivery_date": delivery_date,
            "ad_id": f"ad_{delivery_id}",
        }

    @classmethod
    def _make_retriever(
        cls,
        assignments: list[dict[str, str]],
        deliveries: list[dict[str, str]],
    ) -> EvidenceRetriever:
        database = Mock(spec=ReadOnlyDatabase)
        database.get_ab_tests_by_delivery_ids.side_effect = lambda ids: [
            row for row in assignments if row["delivery_id"] in set(ids)
        ]
        database.get_ab_tests_by_comparison_ids.return_value = assignments
        database.get_deliveries_by_ids.side_effect = lambda ids: [
            row for row in deliveries if row["delivery_id"] in set(ids)
        ]

        retriever = EvidenceRetriever(database=database)
        retriever._build_delivery_evidence = Mock(
            side_effect=lambda rows, as_of: [
                DeliveryEvidence(
                    delivery=row,
                    scope={"scope_id": row["scope_id"], "audience": "test audience"},
                    ad={"ad_id": row["ad_id"]},
                    outcomes=(),
                    secondary_reports=(),
                    video_segments=(),
                )
                for row in rows
            ]
        )
        return retriever

    @staticmethod
    def _base_delivery() -> DeliveryEvidence:
        return DeliveryEvidence(
            delivery={"delivery_id": "base_delivery"},
            scope={"scope_id": "scope_base"},
            ad={"ad_id": "ad_base"},
            outcomes=(),
            secondary_reports=(),
            video_segments=(),
        )

    @staticmethod
    def _assignments(result: list[ComparisonEvidence]) -> list[dict[str, str]]:
        return [
            dict(assignment)
            for comparison in result
            for assignment in comparison.assignments
        ]

    def test_assignment_with_future_linked_delivery_is_excluded(self) -> None:
        base = self._assignment("control", "base_delivery")
        future_arm = self._assignment("treatment", "future_delivery")
        retriever = self._make_retriever(
            [base, future_arm],
            [
                self._delivery("base_delivery", "2026-06-05"),
                self._delivery("future_delivery", "2026-06-06"),
            ],
        )

        result = retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

        self.assertEqual(self._assignments(result), [base])
        self.assertEqual(
            [item.delivery["delivery_id"] for item in result[0].deliveries],
            ["base_delivery"],
        )

    def test_assignment_reported_after_cutoff_is_excluded(self) -> None:
        after_cutoff = self._assignment(
            "control",
            "base_delivery",
            reported_on="2026-06-06",
        )
        retriever = self._make_retriever(
            [after_cutoff],
            [self._delivery("base_delivery", "2026-06-05")],
        )

        result = retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

        self.assertEqual(result, [])
        retriever.database.get_ab_tests_by_comparison_ids.assert_not_called()

    def test_assignment_and_delivery_on_cutoff_are_included(self) -> None:
        assignment = self._assignment("control", "base_delivery")
        retriever = self._make_retriever(
            [assignment],
            [self._delivery("base_delivery", "2026-06-05")],
        )

        result = retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].comparison_id, "comparison_test")
        self.assertEqual(self._assignments(result), [assignment])
        self.assertEqual(
            [item.delivery["delivery_id"] for item in result[0].deliveries],
            ["base_delivery"],
        )

    def test_only_assignments_with_eligible_linked_deliveries_are_included(self) -> None:
        base = self._assignment("control", "base_delivery")
        eligible = self._assignment("treatment", "eligible_delivery")
        future = self._assignment("alternate", "future_delivery")
        retriever = self._make_retriever(
            [base, eligible, future],
            [
                self._delivery("base_delivery", "2026-06-04"),
                self._delivery("eligible_delivery", "2026-06-05"),
                self._delivery("future_delivery", "2026-06-06"),
            ],
        )

        result = retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

        self.assertEqual(self._assignments(result), [base, eligible])
        self.assertEqual(
            [item.delivery["delivery_id"] for item in result[0].deliveries],
            ["base_delivery", "eligible_delivery"],
        )

    def test_missing_linked_delivery_raises_evidence_error(self) -> None:
        base = self._assignment("control", "base_delivery")
        missing = self._assignment("treatment", "missing_delivery")
        retriever = self._make_retriever(
            [base, missing],
            [self._delivery("base_delivery", "2026-06-05")],
        )

        with self.assertRaisesRegex(EvidenceRetrievalError, "missing_delivery"):
            retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

    def test_included_assignments_preserve_source_identifiers(self) -> None:
        assignment = self._assignment("arm_source", "delivery_source")
        retriever = self._make_retriever(
            [
                self._assignment("control", "base_delivery"),
                assignment,
            ],
            [
                self._delivery("base_delivery", "2026-06-05"),
                self._delivery("delivery_source", "2026-06-05"),
            ],
        )

        result = retriever._retrieve_comparisons([self._base_delivery()], self.AS_OF)

        included = self._assignments(result)
        self.assertEqual(
            [
                (
                    row["comparison_id"],
                    row["arm_id"],
                    row["delivery_id"],
                )
                for row in included
            ],
            [
                ("comparison_test", "control", "base_delivery"),
                ("comparison_test", "arm_source", "delivery_source"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
