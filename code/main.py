"""Command-line entry point for the validated campaign output pipeline."""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from env_config import load_local_env

from typing import Sequence

from agent.agent import CampaignAgent, CampaignAgentError, CampaignPlan, OUTPUT_COLUMNS
from agent.tools import AgentToolError
from analysis.creative_clearance import ClearanceError, assess_creative_clearance
from analysis.model_router import ModelConfigurationError
from data.evidence_retriever import CaseEvidence, EvidenceRetrievalError
from data.request_loader import (
    MarketingRequest,
    RequestLoadingError,
    load_marketing_requests,
)
from evaluation.evaluator import EvaluationRun, evaluate_run
from validation.output_validator import validate_csv_structure
from analysis.usage_report import write_usage_report


class PipelineError(RuntimeError):
    """Raised when a complete, validated output file cannot be produced."""


@dataclass(frozen=True)
class PipelineResult:
    output_path: Path
    request_count: int
    evaluation: EvaluationRun
    usage_report: Mapping[str, object] | None = None


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != OUTPUT_COLUMNS:
            raise PipelineError("Generated CSV header differs from the output contract")
        return list(reader)


def _trace_value(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _trace_value(getattr(value, field.name))
            for field in fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): _trace_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_trace_value(item) for item in value]
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Path):
        # Traces are shared, so keep machine-specific folders out of them.
        root = Path(__file__).resolve().parents[1]
        resolved = value.resolve()
        return (
            resolved.relative_to(root).as_posix()
            if resolved.is_relative_to(root)
            else value.name
        )
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise PipelineError(
        f"Unsupported value in deterministic agent trace: {type(value).__name__}"
    )


def _write_plan_traces(
    trace_dir: Path,
    plans: Sequence[CampaignPlan],
    rows: Sequence[dict[str, str]],
    evaluation: EvaluationRun,
) -> None:
    if len(plans) != len(rows) or len(plans) != len(evaluation.verdicts):
        raise PipelineError("Trace inputs have inconsistent case counts")

    for index, (plan, row, verdict) in enumerate(
        zip(plans, rows, evaluation.verdicts),
        start=1,
    ):
        trace = {
            "trace_format": "orchestrate-deterministic-plan-v1",
            "case_id": plan.request.case_id,
            "request": _trace_value(plan.request),
            "campaign_brief": _trace_value(plan.brief),
            "evidence": _trace_value(plan.evidence),
            "metrics": _trace_value(plan.metrics),
            "allocation": _trace_value(plan.allocation),
            "recommendations": _trace_value(plan.recommendations),
            "creative_inspections": _trace_value(plan.creative_inspections),
            "creative_clearances": _trace_value(
                [
                    clearance
                    for placement in plan.metrics.placements
                    if (
                        clearance := assess_creative_clearance(
                            plan.request,
                            plan.evidence,
                            placement.scope_id,
                            placement.ad_variant_id,
                        )
                    ) is not None
                ]
            ),
            "model_investigation": _trace_value(
                plan.investigation.to_dict() if plan.investigation else None
            ),
            "human_review": _trace_value(plan.human_review),
            "output": row,
            "evaluator": {
                "passed": verdict.passed,
                "issues": list(verdict.issues),
            },
        }
        trace_path = trace_dir / f"{index:04d}.json"
        try:
            with trace_path.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(
                    trace,
                    stream,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                stream.write("\n")
        except (OSError, TypeError, ValueError) as exc:
            raise PipelineError(
                f"Unable to write agent trace for {plan.request.case_id}: {exc}"
            ) from exc


def run_pipeline(
    requests_path: str | Path,
    output_path: str | Path,
    *,
    dataset_dir: str | Path | None = None,
    trace_dir: str | Path | None = None,
) -> PipelineResult:
    """Plan, evaluate, and atomically write rows in original request order."""
    source_path = Path(requests_path)
    target_path = Path(output_path)
    if source_path.resolve() == target_path.resolve():
        raise PipelineError("Output path must not overwrite the request CSV")

    trace_target = Path(trace_dir) if trace_dir is not None else None
    trace_stage: Path | None = None
    if trace_target is not None:
        if trace_target.resolve() in {source_path.resolve(), target_path.resolve()}:
            raise PipelineError("Trace directory must differ from input and output")
        if trace_target.exists():
            raise PipelineError(f"Trace directory already exists: {trace_target}")

    requests: list[MarketingRequest] = load_marketing_requests(source_path)
    if trace_target is not None:
        trace_target.parent.mkdir(parents=True, exist_ok=True)
        trace_stage = Path(
            tempfile.mkdtemp(prefix=f".{trace_target.name}.", dir=trace_target.parent)
        )

    usage_report: Mapping[str, object] = {}
    try:
        with CampaignAgent(dataset_dir=dataset_dir) as agent:
            plans: list[CampaignPlan] = agent.plan_requests(requests)
            usage_report = agent.gemini_usage_report()
            rows = [plan.to_csv_row() for plan in plans]
            evidence_by_case: dict[str, CaseEvidence] = {
                plan.request.case_id: plan.evidence for plan in plans
            }
            plans_by_case = {plan.request.case_id: plan for plan in plans}
            evaluation = evaluate_run(
                requests,
                rows,
                evidence_by_case,
                plans_by_case=plans_by_case,
            )
            if not evaluation.passed:
                failures = [
                    f"{verdict.case_id}: {'; '.join(verdict.issues)}"
                    for verdict in evaluation.verdicts
                    if not verdict.passed
                ]
                failures.extend(evaluation.run_issues)
                raise PipelineError(
                    "Generated rows failed evaluation: " + " | ".join(failures)
                )

            target_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path: Path | None = None
            try:
                if trace_stage is not None:
                    _write_plan_traces(trace_stage, plans, rows, evaluation)

                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    newline="",
                    prefix=f".{target_path.name}.",
                    suffix=".tmp",
                    dir=target_path.parent,
                    delete=False,
                ) as stream:
                    temporary_path = Path(stream.name)
                    writer = csv.DictWriter(
                        stream,
                        fieldnames=OUTPUT_COLUMNS,
                        extrasaction="raise",
                        lineterminator="\n",
                    )
                    writer.writeheader()
                    writer.writerows(rows)

                structural_issues = validate_csv_structure(temporary_path, requests)
                if structural_issues:
                    raise PipelineError("; ".join(structural_issues))
                round_trip_rows = _read_rows(temporary_path)
                round_trip_evaluation = evaluate_run(
                    requests,
                    round_trip_rows,
                    evidence_by_case,
                    plans_by_case=plans_by_case,
                )
                if not round_trip_evaluation.passed:
                    raise PipelineError("CSV round-trip failed evaluator validation")

                if trace_stage is not None and trace_target is not None:
                    os.replace(trace_stage, trace_target)
                    trace_stage = None
                os.replace(temporary_path, target_path)
                temporary_path = None
            except (OSError, csv.Error) as exc:
                raise PipelineError(f"Unable to write output CSV: {exc}") from exc
            finally:
                if temporary_path is not None:
                    try:
                        temporary_path.unlink()
                    except FileNotFoundError:
                        pass
        return PipelineResult(target_path, len(requests), evaluation, usage_report)
    finally:
        if trace_stage is not None and trace_stage.exists():
            shutil.rmtree(trace_stage)


def main(argv: Sequence[str] | None = None) -> int:
    load_local_env()
    script_dir = Path(__file__).resolve().parent
    repository_root = (
        script_dir.parent if script_dir.name.lower() == "code" else script_dir
    )
    dataset_dir = repository_root / "dataset"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--requests",
        type=Path,
        default=dataset_dir / "marketing_requests.csv",
        help="request CSV to process (defaults to the scored request file)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repository_root / "output.csv",
        help="destination CSV",
    )
    parser.add_argument(
        "--trace-dir",
        type=Path,
        help="optional new directory for per-case deterministic plan traces",
    )
    parser.add_argument("--dataset-dir", type=Path, default=dataset_dir)
    parser.add_argument(
        "--usage-report",
        type=Path,
        help=(
            "usage report destination; defaults to evaluation/usage_report.md for "
            "the scored output and to <output>.usage.md for any other run"
        ),
    )
    args = parser.parse_args(argv)
    try:
        result = run_pipeline(
            args.requests,
            args.output,
            dataset_dir=args.dataset_dir,
            trace_dir=args.trace_dir,
        )
    except (
        PipelineError,
        CampaignAgentError,
        AgentToolError,
        EvidenceRetrievalError,
        RequestLoadingError,
        ClearanceError,
        ModelConfigurationError,
    ) as exc:
        parser.exit(1, f"Pipeline failed: {exc}\n")
    # The submitted usage report must describe the run that wrote output.csv, so
    # sample and trial runs keep theirs beside their own output.
    scored_run = args.output.resolve() == (repository_root / "output.csv").resolve()
    report_path = args.usage_report or (
        script_dir / "evaluation" / "usage_report.md"
        if scored_run
        else args.output.with_name(f"{args.output.stem}.usage.md")
    )
    try:
        write_usage_report(report_path, result.usage_report or {}, result.request_count)
    except OSError as exc:
        parser.exit(1, f"Unable to write usage report: {exc}\n")
    print(
        f"Validated {result.request_count} requests and wrote {result.output_path}"
    )
    print(f"Updated model usage report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

