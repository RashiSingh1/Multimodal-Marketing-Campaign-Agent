"""Check output.csv and code.zip against each rule in problem_statement.md.

    python code/check_agent.py                 every requirement, PASS or FAIL
    python code/check_agent.py --case case_275 one question and its plan, readable

It reads files only. It makes no model calls and changes nothing.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sqlite3
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
COLUMNS = [
    "case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
    "creative_recommendations_json", "comparisons_json", "evidence_refs_json",
    "rationale",
]
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
results: Counter = Counter()


def check(name: str, problems, note: str = "") -> None:
    problems = list(problems)
    results["FAIL" if problems else "PASS"] += 1
    print(f"[{'FAIL' if problems else 'PASS'}] {name}" + (f" ({note})" if note else ""))
    for item in problems[:5]:
        print(f"         {item}")
    if len(problems) > 5:
        print(f"         and {len(problems) - 5} more")


def read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def show(case_id: str) -> int:
    requests = {r["case_id"]: r for r in read(DATA / "marketing_requests.csv")}
    plan = {r["case_id"]: r for r in read(ROOT / "output.csv")}.get(case_id)
    if plan is None:
        print(f"{case_id} is not a scored case.")
        return 1
    request = requests[case_id]
    print(f"\nQUESTION ({case_id}, budget ${request['budget_usd']}, goal "
          f"{request['objective']}, limit {request['secondary_metric']} "
          f"{request['secondary_operator']} {request['secondary_limit_pct']}%)")
    print(request["question"])
    print("\nBUDGET")
    for item in json.loads(plan["allocations_json"]) or [None]:
        print("  no placement funded" if item is None else
              f"  ${item['allocation_usd']} to {item['ad_variant_id']} in "
              f"{item['scope']['scope_id']}")
    print(f"  ${plan['unallocated_budget_usd']} left unallocated")
    print("\nWHY\n" + plan["rationale"])
    for title, column in (("CREATIVE ADVICE", "creative_recommendations_json"),
                          ("COMPARISONS", "comparisons_json")):
        for item in json.loads(plan[column]):
            print(f"\n{title}")
            for key, value in item.items():
                print(f"  {key}: {value}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="show one scored case")
    args = parser.parse_args()
    if args.case:
        return show(args.case)

    output = ROOT / "output.csv"
    raw = output.read_bytes()
    rows = read(output)
    requests = {r["case_id"]: r for r in read(DATA / "marketing_requests.csv")}

    print("\n1. OUTPUT FILE")
    check("Header matches the required 8 columns",
          [] if list(rows[0]) == COLUMNS else [list(rows[0])])
    check("One plan for every scored request, in order",
          [] if [r["case_id"] for r in rows] == list(requests) else ["IDs differ"],
          f"{len(rows)} of {len(requests)}")
    check("UTF-8 with LF line endings", ["CRLF line endings found"] if b"\r\n" in raw else [])
    parsed, bad = {}, []
    for row in rows:
        cells = {}
        for column in (c for c in COLUMNS if c.endswith("_json")):
            try:
                value = json.loads(row[column])
                if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
                    raise ValueError("not an array of objects")
                if "\n" in row[column]:
                    raise ValueError("not a single line")
            except ValueError as error:
                bad.append(f"{row['case_id']} {column}: {error}")
                value = []
            cells[column] = value
        parsed[row["case_id"]] = cells
    check("Every JSON cell is a single-line array of objects", bad)
    check("Every plan has a rationale", [r["case_id"] for r in rows if not r["rationale"].strip()])

    print("\n2. BUDGET DECISIONS")
    scopes = {
        row[0]: row[1:] for row in sqlite3.connect(DATA / "case_scopes.sqlite").execute(
            "select scope_id, case_id, eligible from case_scopes")
    }
    totals, wrong_scope, repeated, no_pass = [], [], [], []
    funded = 0
    for row in rows:
        case, cells = row["case_id"], parsed[row["case_id"]]
        plan = cells["allocations_json"]
        funded += bool(plan)
        spent = sum(item["allocation_usd"] for item in plan)
        budget = float(requests[case]["budget_usd"])
        if abs(spent + float(row["unallocated_budget_usd"]) - budget) > 0.005 or spent > budget:
            totals.append(f"{case}: ${spent} + ${row['unallocated_budget_usd']} vs ${budget}")
        keys = [(i["ad_variant_id"], i["scope"]["scope_id"]) for i in plan]
        if len(set(keys)) != len(keys) or any(i["allocation_usd"] <= 0 for i in plan):
            repeated.append(case)
        metrics = {(m["ad_variant_id"], m["scope"]["scope_id"]): m
                   for m in cells["decision_metrics_json"]}
        worst_case = "worst-case rate to be at or below" in requests[case]["question"]
        for key in keys:
            if scopes.get(key[1]) != (case, 1):
                wrong_scope.append(f"{case} {key}")
            metric = metrics.get(key)
            if metric is None or (metric["secondary"]["meets_limit"] is not True
                                  and not worst_case):
                no_pass.append(f"{case} {key}")
    check("Allocated plus unallocated equals each budget", totals, f"{funded} cases funded")
    check("Funds only eligible placements of the same case", wrong_scope)
    check("No duplicate, zero, or negative allocation", repeated)
    check("Every funded ad meets the client's secondary limit", no_pass)
    done = subprocess.run(
        [sys.executable, str(ROOT / "code/evaluation/source_check.py"), str(output),
         "marketing_requests.csv"], capture_output=True, text=True, encoding="utf-8",
        errors="replace", cwd=ROOT)
    check("Settled results, spend caps, whole bookings, and dates agree with the databases",
          [] if "violations 0 " in done.stdout else [done.stdout[-600:] or done.stderr[-600:]])

    audited = subprocess.run(
        [sys.executable, str(ROOT / "code/evaluation/funding_audit.py"), str(output),
         "marketing_requests.csv"], capture_output=True, text=True, encoding="utf-8",
        errors="replace", cwd=ROOT)
    check("No valid funding is withheld, and nothing is funded without support",
          [] if audited.returncode == 0 else [audited.stdout[-900:] or audited.stderr[-600:]],
          audited.stdout.strip().splitlines()[0] if audited.stdout.strip() else "")

    print("\n3. METRICS, CREATIVES, AND TESTS")
    bad = []
    for case, cells in parsed.items():
        for metric in cells["decision_metrics_json"]:
            first, second = metric.get("primary", {}), metric.get("secondary", {})
            if (not {"name", "value", "unit", "status"} <= set(first)
                    or not {"name", "value", "unit", "status", "operator", "limit",
                            "meets_limit"} <= set(second)
                    or {first["status"], second["status"]} - STATUSES):
                bad.append(case)
    check("Metrics have name, value, unit, a valid status, and a limit check", bad)
    advice = [(c, i) for c, p in parsed.items() for i in p["creative_recommendations_json"]]
    check("Creative advice names the element and the change",
          [c for c, i in advice if not i.get("element") or not i.get("proposed_change")],
          f"{len(advice)} items, {sum(bool(i.get('reference')) for _, i in advice)} "
          "with a timestamp, image, or copy reference")
    tests = [(c, i) for c, p in parsed.items() for i in p["comparisons_json"]]
    finished = [(c, i) for c, i in tests if i.get("status") == "analyzed"]
    planned = [(c, i) for c, i in tests if i.get("status") == "proposed"]
    base = {"arms", "varied", "held_fixed"}
    check("Completed A/B tests report arms, changes, and findings",
          [c for c, i in finished if not base <= set(i) or not i.get("finding")
           or not i.get("comparison_id")], f"{len(finished)} tests")
    check("Proposed A/B tests have two arms and a decision rule",
          [c for c, i in planned if not base <= set(i) or len(i["arms"]) != 2
           or not i.get("decision_rule") or i.get("comparison_id") is not None],
          f"{len(planned)} tests")
    priced = [(c, i) for c, i in planned if "estimated_cost_usd" in i]
    check("Priced tests add both arms and fees, and check the leftover budget",
          [c for c, i in priced if abs(sum(i["arm_costs_usd"]) + i["one_time_fees_usd"]
           - i["estimated_cost_usd"]) > 0.005 or not isinstance(i.get("fits_budget"), bool)],
          f"{len(priced)} tests")
    check("Every plan cites its sources",
          [c for c, p in parsed.items() if not p["evidence_refs_json"]
           or any(not r.get("source_id") or not r.get("detail") for r in p["evidence_refs_json"])],
          f"{sum(len(p['evidence_refs_json']) for p in parsed.values())} citations")
    briefs = [c for c, r in requests.items() if re.search(r"\bbrief for (?:one|a) new\b", r["question"])]
    check("A request for a new ad gets a scene, headline, and button",
          [c for c in briefs if not any(
              i.get("ad_variant_id") is None
              and all(w in i["proposed_change"] for w in ("Image:", "Headline:", "Button:"))
              for i in parsed[c]["creative_recommendations_json"])], ", ".join(briefs))

    print("\n4. WORKED SAMPLES")
    expected = read(DATA / "sample_output.csv")
    actual = {r["case_id"]: r for r in read(ROOT / "sample-output-verified.csv")}

    def amounts(row):
        return sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
                      for a in json.loads(row["allocations_json"]))

    check("Allocations and leftovers match the 37 worked plans",
          [r["case_id"] for r in expected if amounts(r) != amounts(actual[r["case_id"]])
           or float(r["unallocated_budget_usd"])
           != float(actual[r["case_id"]]["unallocated_budget_usd"])])

    print("\n5. CODE.ZIP")
    package = ROOT / "code.zip"
    if not package.exists():
        check("code.zip exists", ["Run: python code/run_all.py --package"])
    else:
        with zipfile.ZipFile(package) as archive:
            names = set(archive.namelist())
            needed = {"README.md", "main.py", "requirements.txt", "evaluation/evaluation.md",
                      "evaluation/usage_report.md", "evaluation/funding_audit.md",
                      "evaluation/decision_quality.md", "agent/prompts.py"}
            check("Has the agent, prompts, README, requirements, and reports", sorted(needed - names))
            traces = [n for n in names if n.startswith("evaluation/scored_agent_traces/")
                      and re.search(r"/\d+\.json$", n)]
            check("Has a trace for every scored case",
                  [] if len(traces) == len(requests) else [f"{len(traces)} traces"],
                  f"{len(traces)} traces")
            if "evaluation/evaluation.md" in names:
                text = archive.read("evaluation/evaluation.md").decode("utf-8")
                verdicts = dict(re.findall(r"^## (case_\d+): (\w+)", text, re.M))
                check("evaluation.md has a passing verdict for every case",
                      [c for c in requests if verdicts.get(c) != "PASS"], f"{len(verdicts)} verdicts")
                usage = archive.read("evaluation/usage_report.md").decode("utf-8").casefold()
                check("usage_report.md lists provider, model, calls, tokens, and cost",
                      [w for w in ("provider", "model", "requests", "input tokens",
                                   "output tokens", "cost") if w not in usage])
            check("No nested archive, cache, backup, or .env",
                  [n for n in names if n.endswith((".zip", ".pyc", ".bak"))
                   or Path(n).name == ".env"])
            secrets, env = [], ROOT / ".env"
            if env.exists():
                for line in env.read_text(encoding="utf-8-sig").splitlines():
                    name, _, value = line.partition("=")
                    value = value.strip().strip("\"'")
                    if re.search(r"KEY|TOKEN|SECRET", name) and len(value) >= 16:
                        secrets.append(value.encode())
            leaks = [n for n in names if any(s in archive.read(n) for s in secrets)]
            leaks += ["output.csv"] if any(s in raw for s in secrets) else []
            check("Your API key is not in code.zip or output.csv", leaks,
                  "" if secrets else "no key found in .env to look for")

    print("\n6. MODEL ROLE")
    traces_dir = ROOT / "code/evaluation/scored_agent_traces"
    used = Counter()
    for path in traces_dir.glob("*.json"):
        trace = json.loads(path.read_text(encoding="utf-8"))
        used[(trace.get("model_investigation") or {}).get("status", "none")] += 1
    chosen = used["completed"]
    print(f"[INFO] A model chose the evidence tools in {chosen} of {len(requests)} cases of "
          "this scored run."
          + ("" if chosen else " Run: python code/investigate.py --limit 5"))

    print("\n7. LIVE GEMINI")
    report = ROOT / "live-check-report.json"
    if not report.exists():
        print("[INFO] No live-check-report.json. Run: python code/live_check.py")
    else:
        live = json.loads(report.read_text(encoding="utf-8"))
        outcomes = Counter(i.get("result") for i in live.get("results", []))
        check("Your last live check reached Google and nothing failed",
              [] if live.get("live_google_api") and outcomes["PASS"] and not outcomes["FAIL"]
              else [dict(outcomes)], f"{outcomes['PASS']} passed")

    print(f"\nRESULT: {results['PASS']} passed, {results['FAIL']} failed.")
    print("Not checkable by code: how HackerRank scores the plans, and the quality of "
          "the creative ideas.")
    return 1 if results["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
