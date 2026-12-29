
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from agent.agent import CampaignAgent, OUTPUT_COLUMNS
from data.evidence_retriever import DeliveryEvidence, ReportEvidence
from data.request_loader import load_marketing_requests
from evaluation.main import evaluate_output_file
from evaluation.evaluator import (
    evaluate_case,
    evaluate_run,
    render_evaluation_report,
)
from evaluation.independent_audit import (
    _independent_primary,
    independently_audit_output,
)
from main import run_pipeline
from validation.output_validator import validate_output_row


DATASET = ROOT / "dataset"
SAMPLE_REQUESTS = DATASET / "sample_marketing_requests.csv"


class CampaignOutputEvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.request = load_marketing_requests(SAMPLE_REQUESTS)[0]
        with CampaignAgent(dataset_dir=DATASET) as agent:
            cls.plan = agent.plan_request(cls.request)
        cls.row = cls.plan.to_csv_row()
        cls.evidence = cls.plan.evidence

    def _row(self) -> dict[str, str]:
        return dict(self.row)

    def test_valid_agent_output_passes(self) -> None:
        verdict = evaluate_case(
            self.request,
            self.evidence,
            self.row,
            plan=self.plan,
        )

        self.assertTrue(verdict.passed, verdict.issues)
        self.assertEqual(verdict.issues, ())

    def test_independent_audit_rejects_serialized_allocation_mismatch(self) -> None:
        row = self._row()
        proposal = self.plan.allocation.decisions[0].proposal

        row["allocations_json"] = json.dumps(
            [
                {
                    "ad_variant_id": proposal.ad_variant_id,
                    "scope": {"scope_id": proposal.scope_id},
                    "allocation_usd": 1,
                }
            ]
        )
        row["unallocated_budget_usd"] = str(self.request.budget_usd - 1)

        issues = independently_audit_output(
            self.request,
            self.evidence,
            row,
            plan=self.plan,
        )

        self.assertTrue(
            any(
                "serialized allocation placements differ from planner allocations"
                in issue
                for issue in issues
            ),
            issues,
        )

    def test_independent_audit_rejects_unallocated_budget_mismatch(self) -> None:
        row = self._row()
        row["unallocated_budget_usd"] = str(
            self.plan.allocation.unallocated_budget_usd - 1
        )

        issues = independently_audit_output(
            self.request,
            self.evidence,
            row,
            plan=self.plan,
        )

        self.assertTrue(
            any(
                "serialized unallocated budget differs from planner allocation"
                in issue
                for issue in issues
            ),
            issues,
        )

    def test_decision_metrics_use_only_documented_top_level_fields(self) -> None:
        metrics = json.loads(self.row["decision_metrics_json"])
        allowed = {"ad_variant_id", "scope", "primary", "secondary"}

        for item in metrics:
            self.assertEqual(set(item), allowed)

        # Internal calculations must retain spend and outcome information.
        for placement in self.plan.metrics.placements:
            self.assertIsNotNone(placement.spend_usd)
            self.assertTrue(
                placement.outcome_count is None
                or isinstance(placement.outcome_count, int)
            )

    def test_invalid_json_and_missing_fields_fail(self) -> None:
        row = self._row()
        row["comparisons_json"] = "{invalid"
        row.pop("rationale")

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(any("invalid JSON" in issue for issue in issues))
        self.assertTrue(any("rationale" in issue for issue in issues))

    def test_budget_reconciliation_is_enforced(self) -> None:
        row = self._row()
        row["unallocated_budget_usd"] = str(self.request.budget_usd + 1)

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(
            any("outside the request budget" in issue for issue in issues)
        )
        self.assertTrue(any("do not reconcile" in issue for issue in issues))

    def test_invalid_allocation_is_rejected(self) -> None:
        row = self._row()
        row["allocations_json"] = json.dumps(
            [
                {
                    "ad_variant_id": "foreign-ad",
                    "scope": {"scope_id": "foreign-scope"},
                    "allocation_usd": 1,
                }
            ]
        )
        row["unallocated_budget_usd"] = str(self.request.budget_usd - 1)

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(any("outside this case" in issue for issue in issues))
        self.assertTrue(any("outside this campaign" in issue for issue in issues))
        self.assertTrue(any("ineligible placement" in issue for issue in issues))

    def test_worked_creative_optional_fields_are_contract_compatible(self) -> None:
        with (DATASET / "sample_output.csv").open(
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as stream:
            sample = next(
                row
                for row in csv.DictReader(stream)
                if row["case_id"] == self.request.case_id
            )

        issues = validate_output_row(self.request, self.evidence, sample)

        self.assertFalse(
            any("creative_recommendations_json" in issue for issue in issues),
            issues,
        )

    def test_incorrect_deterministic_metrics_are_rejected(self) -> None:
        row = self._row()
        row["decision_metrics_json"] = json.dumps([{"primary": {"value": 999}}])

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(
            any("differs from deterministic metrics" in issue for issue in issues)
        )

    def test_unknown_evidence_reference_is_rejected(self) -> None:
        row = self._row()
        refs = json.loads(row["evidence_refs_json"])
        refs.append({"source_id": "fake-report", "detail": "Invented source"})
        row["evidence_refs_json"] = json.dumps(refs)

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(
            any("not valid for this case and cutoff" in issue for issue in issues)
        )

    def test_independent_audit_rejects_funding_with_unsettled_reports(self) -> None:
        placement = self.plan.metrics.placements[0]
        row = self._row()
        row["allocations_json"] = json.dumps(
            [
                {
                    "ad_variant_id": placement.ad_variant_id,
                    "scope": {"scope_id": placement.scope_id},
                    "allocation_usd": 1,
                }
            ]
        )
        row["unallocated_budget_usd"] = str(self.request.budget_usd - 1)
        reopened = replace(
            self.evidence,
            scopes=tuple(
                replace(
                    scope,
                    deliveries=tuple(
                        replace(
                            delivery,
                            outcomes=tuple(
                                ReportEvidence(
                                    {
                                        **report.record,
                                        "count": None,
                                        "settles_on": (
                                            self.request.as_of + timedelta(days=2)
                                        ).isoformat(),
                                    },
                                    False,
                                )
                                for report in delivery.outcomes
                            ),
                        )
                        for delivery in scope.deliveries
                    ),
                )
                for scope in self.evidence.scopes
            ),
        )

        issues = independently_audit_output(
            self.request,
            reopened,
            row,
            plan=self.plan,
        )

        self.assertTrue(
            any(
                "unconfirmed or unavailable primary evidence" in issue
                for issue in issues
            ),
            issues,
        )

    def test_newer_unsettled_report_supersedes_older_settled_null_report(
        self,
    ) -> None:
        as_of = self.request.as_of

        measurement_definition = (
            "Final unique qualifying outcomes after reconciliation"
        )

        older_report = ReportEvidence(
            record={
                "report_id": "older-settled-report",
                "event": self.request.success_event,
                "stage": "outcome",
                "reported_on": (as_of - timedelta(days=2)).isoformat(),
                "settles_on": (as_of - timedelta(days=1)).isoformat(),
                "count": None,
                "measurement_definition": measurement_definition,
            },
            settled_as_of=True,
        )

        newer_report = ReportEvidence(
            record={
                "report_id": "newer-unsettled-report",
                "event": self.request.success_event,
                "stage": "outcome",
                "reported_on": as_of.isoformat(),
                "settles_on": (as_of + timedelta(days=3)).isoformat(),
                "count": None,
                "measurement_definition": measurement_definition,
            },
            settled_as_of=False,
        )

        delivery = DeliveryEvidence(
            delivery={
                "delivery_id": "regression-delivery",
                "spend_usd": "10.00",
            },
            scope={},
            ad={},
            outcomes=(older_report, newer_report),
            secondary_reports=(),
            video_segments=(),
        )

        metric = _independent_primary(
            self.request,
            [delivery],
            [],
            "regression-ad",
        )

        self.assertEqual(metric.status, "pending")
        self.assertIsNone(metric.value)
        self.assertIsNone(metric.count)

    def test_malformed_creative_and_comparison_outputs_are_rejected(self) -> None:
        row = self._row()
        row["creative_recommendations_json"] = json.dumps(
            [{"ad_variant_id": "foreign-ad", "element": "", "proposed_change": 3}]
        )
        row["comparisons_json"] = json.dumps(
            [
                {
                    "status": "analyzed",
                    "comparison_id": "future-comparison",
                    "arms": ["arm-a", "arm-b"],
                    "varied": ["creative"],
                    "held_fixed": ["audience"],
                    "finding": "A wins",
                }
            ]
        )

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(
            any("element must be a non-empty string" in issue for issue in issues)
        )
        self.assertTrue(
            any("proposed_change must be a non-empty string" in issue for issue in issues)
        )
        self.assertTrue(any("request campaign" in issue for issue in issues))
        self.assertTrue(
            any("outside this request and cutoff" in issue for issue in issues)
        )

    def test_comparison_cost_and_deadline_claims_are_reconciled(self) -> None:
        row = self._row()
        available_days = (
            self.request.decision_deadline - self.request.as_of
        ).days
        row["comparisons_json"] = json.dumps(
            [
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "arms": ["current", "revised"],
                    "varied": ["opening"],
                    "held_fixed": ["audience"],
                    "decision_rule": (
                        "Switch only if the confirmed primary metric improves."
                    ),
                    "arm_costs_usd": [10, 20],
                    "one_time_fees_usd": 5,
                    "estimated_cost_usd": 99,
                    "available_for_test_usd": 50,
                    "fits_budget": True,
                    "available_days_before_deadline": available_days,
                    "fits_deadline": None,
                }
            ]
        )

        issues = validate_output_row(self.request, self.evidence, row)

        self.assertTrue(
            any("does not reconcile to costs" in issue for issue in issues)
        )

    def test_run_reports_case_pass_and_failure(self) -> None:
        bad_row = self._row()
        bad_row["rationale"] = ""
        run = evaluate_run(
            [self.request, self.request],
            [self.row, bad_row],
            {self.request.case_id: self.evidence},
        )

        self.assertFalse(run.passed)
        self.assertTrue(run.run_issues)
        self.assertEqual(len(run.verdicts), 2)
        self.assertIn("rationale", " ".join(run.verdicts[1].issues))
        report = render_evaluation_report(run)
        self.assertIn(f"{self.request.case_id}: PASS", report)
        self.assertIn(f"{self.request.case_id}: FAIL", report)
        self.assertIn("not the official HackerRank evaluator", report)
        self.assertIn("independent pass", report)
        self.assertIn("Cases with allocations: 2", report)
        self.assertIn("Total allocated budget: $330.0", report)
        self.assertIn("Evidence retrieval:", report)
        self.assertIn("Placement metric details:", report)
        self.assertIn("Verdict reason:", report)

    def test_malformed_csv_writes_structural_failure_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_path = root / "malformed.csv"
            report_path = root / "reports" / "evaluation.md"

            header = ",".join(OUTPUT_COLUMNS)
            output_path.write_text(
                header + '\n"unterminated quoted field\n',
                encoding="utf-8",
            )

            run = evaluate_output_file(
                output_path,
                SAMPLE_REQUESTS,
                report_path,
                dataset_dir=DATASET,
            )

            self.assertFalse(run.passed)
            self.assertTrue(run.run_issues)
            self.assertTrue(report_path.is_file())
            self.assertIn("could not read output CSV", run.run_issues[0])

    def test_structural_csv_failure_writes_report_to_new_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_path = root / "malformed.csv"
            report_path = root / "new" / "nested" / "evaluation.md"

            output_path.write_text("invalid,header\\n", encoding="utf-8")

            run = evaluate_output_file(
                output_path,
                SAMPLE_REQUESTS,
                report_path,
                dataset_dir=DATASET,
            )

            self.assertFalse(run.passed)
            self.assertTrue(run.run_issues)
            self.assertTrue(report_path.is_file())

            report = report_path.read_text(encoding="utf-8")
            self.assertIn("Run status: FAIL", report)
            self.assertIn("CSV header does not match", report)

    def test_pipeline_exports_a_verified_deterministic_plan_trace(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            request_path = temp_path / "one-request.csv"
            with SAMPLE_REQUESTS.open(
                "r",
                encoding="utf-8-sig",
                newline="",
            ) as source:
                reader = csv.DictReader(source)
                first_request = next(reader)
                fieldnames = reader.fieldnames

            with request_path.open("w", encoding="utf-8", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerow(first_request)

            output_path = temp_path / "output.csv"
            trace_dir = temp_path / "traces"
            result = run_pipeline(
                request_path,
                output_path,
                dataset_dir=DATASET,
                trace_dir=trace_dir,
            )

            self.assertEqual(result.request_count, 1)
            trace_files = sorted(trace_dir.glob("*.json"))
            self.assertEqual([path.name for path in trace_files], ["0001.json"])

            trace = json.loads(trace_files[0].read_text(encoding="utf-8"))

            with output_path.open(encoding="utf-8", newline="") as stream:
                output_row = next(csv.DictReader(stream))

            self.assertEqual(trace["case_id"], first_request["case_id"])
            self.assertEqual(trace["output"], output_row)
            self.assertTrue(trace["evaluator"]["passed"])
            self.assertIn("evidence", trace)
            self.assertIn("metrics", trace)


if __name__ == "__main__":
    unittest.main()
