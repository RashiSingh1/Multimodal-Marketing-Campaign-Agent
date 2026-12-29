"""Re-evaluate a generated CSV and write one verdict per request."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Sequence

from agent.agent import CampaignAgent, OUTPUT_COLUMNS
from data.request_loader import load_marketing_requests
from env_config import load_local_env
from evaluation.evaluator import EvaluationRun, evaluate_run, render_evaluation_report
from validation.output_validator import validate_csv_structure


def evaluate_output_file(
    output_path: str | Path,
    requests_path: str | Path,
    report_path: str | Path,
    *,
    dataset_dir: str | Path | None = None,
) -> EvaluationRun:
    """Validate a CSV against requests and freshly retrieved case evidence."""
    output_path = Path(output_path)
    requests = load_marketing_requests(requests_path)
    structural_issues = validate_csv_structure(output_path, requests)
    if structural_issues:
        run = EvaluationRun((), structural_issues)
        report = Path(report_path)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            render_evaluation_report(run),
            encoding="utf-8",
            newline="\n",
        )
        return run

    try:
        with output_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != OUTPUT_COLUMNS:
                raise ValueError("CSV header does not match the output contract")
            rows = list(reader)
    except (OSError, csv.Error) as exc:
        raise ValueError(f"Unable to read output CSV: {exc}") from exc

    # Replay saved model responses: re-evaluating a finished run must not call
    # the models again or compare it with different answers.
    with CampaignAgent(dataset_dir=dataset_dir, replay_models=True) as agent:
        plans = agent.plan_requests(requests)
        evidence = {plan.request.case_id: plan.evidence for plan in plans}
        plans_by_case = {plan.request.case_id: plan for plan in plans}
        run = evaluate_run(
            requests,
            rows,
            evidence,
            plans_by_case=plans_by_case,
        )

    report = Path(report_path)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        render_evaluation_report(run),
        encoding="utf-8",
        newline="\n",
    )
    return run


def main(argv: Sequence[str] | None = None) -> int:
    # The same settings as the run being checked, or saved model answers are
    # ignored and a good run looks wrong.
    load_local_env()
    code_dir = Path(__file__).resolve().parents[1]
    root = code_dir.parent if code_dir.name.lower() == "code" else code_dir
    dataset = root / "dataset"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=root / "output.csv")
    parser.add_argument(
        "--requests",
        type=Path,
        default=dataset / "marketing_requests.csv",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path(__file__).resolve().parent / "evaluation.md",
    )
    parser.add_argument("--dataset-dir", type=Path, default=dataset)
    args = parser.parse_args(argv)
    try:
        run = evaluate_output_file(
            args.output,
            args.requests,
            args.report,
            dataset_dir=args.dataset_dir,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Evaluation failed: {exc}\n")
    print(render_evaluation_report(run))
    return 0 if run.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())