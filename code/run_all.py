"""Run every check and rebuild the submission files with one command.

    python code/run_all.py            tests, samples, scored run, evaluators
    python code/run_all.py --package  the same, then build code.zip

It makes no Gemini calls unless .env enables them. Only generated files are
replaced. An earlier code.zip is renamed, not deleted.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "code"
TRACES = CODE / "evaluation" / "scored_agent_traces"
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".model_cache", ".venv", "venv"}


def run(title: str, *args: str) -> str:
    print(f"\n== {title}", flush=True)
    done = subprocess.run(
        [sys.executable, *args], cwd=ROOT, text=True, encoding="utf-8",
        errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONPATH": str(CODE), "PYTHONIOENCODING": "utf-8",
             "PYTHONUTF8": "1"},
    )
    lines = [line for line in done.stdout.strip().splitlines() if line.strip()]
    print("\n".join(lines[-3:] if done.returncode == 0 else lines[-40:]))
    if done.returncode:
        raise SystemExit(f"\nSTOPPED: {title} failed. Send the text above.")
    return done.stdout


def plans(path: Path) -> dict[str, list]:
    with path.open(encoding="utf-8", newline="") as handle:
        return {
            row["case_id"]: sorted(
                (a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
                for a in json.loads(row["allocations_json"])
            )
            for row in csv.DictReader(handle)
        }


def package() -> None:
    target = ROOT / "code.zip"
    if target.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target.rename(ROOT / f"code-previous-{stamp}.zip")
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(CODE.rglob("*")):
            name = path.relative_to(CODE)
            if (
                not path.is_file()
                or SKIP_DIRS & set(name.parts)
                or path.name.startswith(".env")
                or path.suffix in {".bak", ".pyc", ".zip"}
            ):
                continue
            archive.write(path, name.as_posix())
            count += 1
        template = ROOT / ".env.example"
        if template.is_file():
            archive.write(template, template.name)
            count += 1
        else:
            print("Note: .env.example is missing, so code.zip has no settings template.")
    print(f"\n== Built code.zip: {count} files, no .env")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", action="store_true", help="also build code.zip")
    args = parser.parse_args()
    sample, output = ROOT / "sample-output-verified.csv", ROOT / "output.csv"
    evaluation = CODE / "evaluation"

    run("Tests", "-m", "pytest", "-q", "code/tests")
    run("37 sample cases", "code/main.py", "--requests",
        "dataset/sample_marketing_requests.csv", "--output", str(sample))
    expected, actual = plans(ROOT / "dataset" / "sample_output.csv"), plans(sample)
    matched = sum(actual[case] == plan for case, plan in expected.items())
    print(f"Allocations matching the worked plans: {matched} of {len(expected)}")
    if matched != len(expected):
        raise SystemExit("STOPPED: a sample allocation changed.")

    if TRACES.exists():
        shutil.rmtree(TRACES)
    run("500 scored cases", "code/main.py", "--trace-dir", str(TRACES))
    run("Evaluator", "-m", "evaluation.main", "--output", str(output), "--requests",
        "dataset/marketing_requests.csv", "--report", str(evaluation / "evaluation.md"))
    checked = run("Independent check against the databases",
                  "code/evaluation/source_check.py", str(output), "marketing_requests.csv")
    if "violations 0 " not in checked:
        raise SystemExit("STOPPED: the independent check found violations.")
    run("Funding audit of the worked sample plans", "code/evaluation/funding_audit.py",
        str(sample), "sample_marketing_requests.csv")
    run("Funding audit: was valid funding withheld?", "code/evaluation/funding_audit.py",
        str(output), "marketing_requests.csv", str(evaluation / "funding_audit.md"))
    run("Comparison with simple baselines", "code/evaluation/baseline.py", str(output))

    (ROOT / "evaluation").mkdir(exist_ok=True)
    for name in ("evaluation.md", "usage_report.md", "funding_audit.md", "decision_quality.md"):
        shutil.copyfile(evaluation / name, ROOT / "evaluation" / name)
    if args.package:
        package()

    funded = plans(output)
    investigated = len(list((evaluation / "model_runs").glob("case_*.json")))
    print(
        f"\nALL PASSED. {sum(bool(plan) for plan in funded.values())} of {len(funded)} "
        f"cases funded, ${sum(a[2] for p in funded.values() for a in p):,.0f} in total. "
        f"Cases investigated by a model: {investigated} of {len(funded)}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
