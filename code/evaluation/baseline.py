"""Compare Orchestrate with simple baselines on the same cases.

    python code/evaluation/baseline.py output.csv [earlier-output.csv]

Two references are used, and they are not equal in strength:

* the 37 sample cases, whose worked plans come with the challenge;
* the 500 scored cases, which have no published answers. They are compared with
  the plan that evaluation/funding_audit.py derives from the databases. That
  measures agreement with the written rules, not HackerRank's score.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import funding_audit as audit  # noqa: E402


def clicks_first(records, request) -> dict:
    """Baseline A: all the budget to the eligible ad with the cheapest clicks."""
    best = None
    for scope_id, ad_id, spend, clicks in _deliveries(records, request):
        if clicks and (best is None or Fraction(str(spend)) / clicks < best[0]):
            best = Fraction(str(spend)) / clicks, (scope_id, ad_id)
    return {best[1]: audit._dollars(request["budget_usd"])} if best else {}


def cheapest_outcome(records, request) -> dict:
    """Baseline B: all the budget to the lowest cost per reported outcome.

    It checks eligibility and uses the latest published count. It ignores the
    second metric, caps, booking rules, and placement approvals.
    """
    best = None
    for item in audit.placements(records, request):
        if "scope is not eligible" in item.blocked or not item.outcomes:
            continue
        cost = item.spend / item.outcomes
        if best is None or cost < best[0]:
            best = cost, item.key
    return {best[1]: audit._dollars(request["budget_usd"])} if best else {}


def nothing(records, request) -> dict:
    """Baseline C: withhold everything. Its budget always balances."""
    return {}


def _deliveries(records, request):
    for (scope_id,) in records.rows(
        "case_scopes", "select scope_id from case_scopes where case_id = ? and eligible = 1",
        request["case_id"],
    ):
        for ad_id, spend, clicks in records.rows(
            "delivery_report", "select ad_id, sum(spend_usd), sum(clicks) from delivery_report "
            "where scope_id = ? and delivery_date <= ? group by ad_id", scope_id, request["as_of"],
        ):
            yield scope_id, ad_id, spend, clicks


def as_row(plan: dict, budget: Fraction) -> dict[str, str]:
    return {
        "allocations_json": json.dumps([
            {"ad_variant_id": ad, "scope": {"scope_id": scope}, "allocation_usd": float(usd)}
            for (scope, ad), usd in plan.items()]),
        "unallocated_budget_usd": str(float(budget - sum(plan.values()))),
    }


def measure(audits: list[audit.Audit]) -> dict[str, object]:
    """Score a set of plans with the same counters for every system."""
    tally = Counter(a.verdict for a in audits)
    reasons = [
        reason for a in audits for p in a.placements if p.key in a.actual for reason in p.blocked
    ]
    placed = sum(len(a.actual) for a in audits)
    over_cap = sum(
        any(cap is not None and a.actual[p.key] > cap for cap in (p.ad_cap, p.scope_cap))
        for a in audits for p in a.placements if p.key in a.actual
    )
    budget = sum(a.budget for a in audits)
    supported = sum(sum(a.expected.values()) for a in audits)
    good = sum(
        min(usd, a.expected.get(key, Fraction(0))) for a in audits for key, usd in a.actual.items()
    )
    return {
        "Cases evaluated": len(audits),
        "Correct decisions": sum(a.correct for a in audits),
        "Incorrect decisions": sum(not a.correct for a in audits),
        "Cases with unauthorized funding": tally[audit.UNAUTHORIZED],
        "Cases with all valid funding missed": tally[audit.UNJUSTIFIED_ZERO],
        "Other differences in split or amount":
            tally[audit.UNDERFUNDED] + tally[audit.DIFFERENT],
        "Funded placements in an eligible scope":
            _share(placed - reasons.count("scope is not eligible"), placed),
        "Funded placements that meet the second metric": _share(
            placed - sum("secondary" in r for r in reasons), placed),
        "Funded placements without a matching approval":
            sum("approv" in r for r in reasons),
        "Funded placements over a spend cap": over_cap,
        "Cases where the budget balances": sum(
            "do not add up" not in " ".join(a.problems) for a in audits),
        "Budget placed": f"${float(sum(sum(a.actual.values()) for a in audits)):,.0f} "
                         f"of ${float(budget):,.0f}",
        "Supported budget placed correctly": _share(good, supported),
    }


def _share(part, whole) -> str:
    return "none funded" if not whole else f"{100 * float(part) / float(whole):.1f}%"


def evidence_quality(rows: list[dict[str, str]]) -> dict[str, str]:
    """Count objective properties of the citations and advice in a CSV."""
    funded = cited = advice = specific = numbers = dated = 0
    for row in rows:
        refs = {r["source_id"]: r["detail"] for r in json.loads(row["evidence_refs_json"])}
        for item in json.loads(row["allocations_json"]):
            funded += 1
            own = [d for i, d in refs.items() if item["ad_variant_id"] in d or i == item["ad_variant_id"]]
            kinds = {i.split("_")[0] for i, d in refs.items() if item["ad_variant_id"] in d}
            cited += {"outcome-report", "secondary-report"} <= kinds
            dated += any("Published 20" in d for d in own)
        for item in json.loads(row["creative_recommendations_json"]):
            advice += 1
            specific += bool(item.get("reference"))
            numbers += any(c.isdigit() for c in str(item.get("reason") or ""))
    return {
        "Funded placements citing outcome and second-metric reports": _share(cited, funded),
        "Funded placements with report dates in the citation": _share(dated, funded),
        "Creative recommendations": str(advice),
        "With an exact copy line, asset, or timestamp": _share(specific, advice),
        "With a figure in the reason": _share(numbers, advice),
    }


def compare(output: Path, requests: Path, dataset: Path, extra: Path | None = None):
    records = audit.Records(dataset)
    with open(requests, encoding="utf-8-sig", newline="") as handle:
        wanted = list(csv.DictReader(handle))
    systems = {"Orchestrate": _read(output)}
    if extra is not None:
        systems["Submitted earlier"] = _read(extra)
    results = {
        name: measure([audit.audit_case(records, r, rows[r["case_id"]]) for r in wanted])
        for name, rows in systems.items()
    }
    for name, rule in (("A: cheapest click", clicks_first),
                       ("B: cheapest outcome", cheapest_outcome), ("C: fund nothing", nothing)):
        results[name] = measure([
            audit.audit_case(records, r, as_row(rule(records, r), audit._dollars(r["budget_usd"])))
            for r in wanted
        ])
    return results, {name: evidence_quality(list(rows.values())) for name, rows in systems.items()}


def worked_matches(output: Path, dataset: Path) -> dict[str, str]:
    """Compare allocations with the worked plans that ship with the challenge."""
    truth = _read(dataset / "sample_output.csv")
    records = audit.Records(dataset)
    with open(dataset / "sample_marketing_requests.csv", encoding="utf-8-sig", newline="") as handle:
        wanted = list(csv.DictReader(handle))

    def plan(row):
        return {(a["scope"]["scope_id"], a["ad_variant_id"]): Fraction(str(a["allocation_usd"]))
                for a in json.loads(row["allocations_json"])}

    ours = _read(output)
    found = {"Orchestrate": sum(plan(ours[r["case_id"]]) == plan(truth[r["case_id"]]) for r in wanted)}
    for name, rule in (("A: cheapest click", clicks_first),
                       ("B: cheapest outcome", cheapest_outcome), ("C: fund nothing", nothing)):
        found[name] = sum(rule(records, r) == plan(truth[r["case_id"]]) for r in wanted)
    return {name: f"{count} of {len(wanted)}" for name, count in found.items()}


def _read(path: Path) -> dict[str, dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return {row["case_id"]: row for row in csv.DictReader(handle)}


def _table(results: dict[str, dict[str, object]]) -> list[str]:
    names = list(results)
    return [
        "| Measure | " + " | ".join(names) + " |",
        "| --- |" + " ---: |" * len(names),
        *("| " + label + " | " + " | ".join(str(results[n][label]) for n in names) + " |"
          for label in results[names[0]]),
    ]


def report(output: Path, samples: Path, dataset: Path, extra: Path | None = None) -> str:
    scored, quality = compare(output, dataset / "marketing_requests.csv", dataset, extra)
    if not samples.is_file():
        raise SystemExit(f"Missing {samples.name}. Run python code/run_all.py first.")
    matches = worked_matches(samples, dataset)
    return "\n".join([
        "# Decision quality against simple baselines", "",
        "## 37 sample cases, against the challenge's worked plans", "",
        "This is the only comparison with published answers.", "",
        "| System | Same allocation as the worked plan |", "| --- | ---: |",
        *(f"| {name} | {value} |" for name, value in matches.items()), "",
        "## 500 scored cases, against an independent reconstruction", "",
        "These cases have no published answers. \u201cCorrect\u201d means the plan equals the one",
        "`funding_audit.py` derives from the databases. That program shares no code with",
        "the planner and agrees with all 37 worked plans, but the same project wrote both.",
        "Do not read this as an accuracy score from HackerRank.", "",
        *_table(scored), "",
        "## Evidence in the CSV", "", *_table(quality), "",
        "## Baselines", "",
        "- **A** gives the whole budget to the eligible ad with the cheapest clicks.",
        "- **B** gives it to the eligible ad with the lowest cost per reported outcome.",
        "  It ignores the second metric, caps, booking rules, and approvals.",
        "- **C** funds nothing. Its budget always balances, which is why a balance check",
        "  alone cannot show that a plan is right.", "",
        "## Limits", "",
        "- Whether a creative idea is good is not measured. Only its references and",
        "  figures are counted.",
        "- Whether an ad matches its signed terms rests on recorded inspections that",
        "  both the planner and this check read.",
        "- Baselines have no evidence column, so that table covers Orchestrate only.", "",
    ])


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    root = next(p for p in HERE.parents[1:3] if (p / "dataset").is_dir())
    text = report(
        Path(sys.argv[1]), root / "sample-output-verified.csv", root / "dataset",
        Path(sys.argv[2]) if len(sys.argv) == 3 else None,
    )
    (HERE.parent / "decision_quality.md").write_text(text, encoding="utf-8", newline="\n")
    print(text[:text.index("## Baselines")])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
