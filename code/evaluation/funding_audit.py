"""Work out what should have been funded, from raw SQL, and compare.

A balanced budget proves nothing: an empty plan always balances. This audit
rebuilds every placement's eligibility, approval, settled results, limits, and
caps, derives the plan those records support, and compares it with output.csv.

It imports nothing from the project, so it cannot repeat a planner bug. It does
share two inputs with the planner: the inspection and human decision files.

    python code/evaluation/funding_audit.py output.csv marketing_requests.csv
    python code/evaluation/funding_audit.py sample-output-verified.csv sample_marketing_requests.csv
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve()
CENT = Fraction(1, 100)

# Verdicts. Only the first two are correct outcomes.
MATCH = "matches the evidence"
JUSTIFIED_ZERO = "justified zero"
UNJUSTIFIED_ZERO = "unjustified zero"
UNDERFUNDED = "valid funding missed"
UNAUTHORIZED = "unauthorized funding"
DIFFERENT = "different split"
CORRECT = {MATCH, JUSTIFIED_ZERO}


@dataclass
class Placement:
    scope_id: str
    ad_id: str
    region: str
    spend: Fraction
    outcomes: int | None
    events: int | None
    reviewed: int | None
    ad_cap: Fraction | None
    scope_cap: Fraction | None
    capacity: int | None
    note: str
    value: Fraction | None = None
    price: Fraction | None = None
    blocked: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str]:
        return self.scope_id, self.ad_id


@dataclass
class Audit:
    case_id: str
    verdict: str
    expected: dict[tuple[str, str], Fraction]
    actual: dict[tuple[str, str], Fraction]
    problems: list[str]
    placements: list[Placement]
    budget: Fraction = Fraction(0)

    @property
    def correct(self) -> bool:
        return self.verdict in CORRECT and not self.problems


class Records:
    """Read-only access to the source databases."""

    def __init__(self, dataset: Path, analysis: Path | None = None) -> None:
        self.dataset = Path(dataset)
        analysis = analysis or HERE.parents[1] / "analysis"
        self.db = {
            name: sqlite3.connect(f"{(self.dataset / name).resolve().as_uri()}.sqlite?mode=ro", uri=True)
            for name in ("case_scopes", "delivery_report", "outcome_reports",
                         "secondary_reports", "ad_limits", "ads",
                         "video_segment_metrics")
        }
        self.inspections = _load(analysis / "creative_evidence.json", "evidence")
        self.people = _load(analysis / "human_clearances.json", "clearances")
        self._hashes: dict[Path, str] = {}

    def rows(self, name: str, sql: str, *values) -> list[tuple]:
        return self.db[name].execute(sql, values).fetchall()

    def file_hash(self, path: Path) -> str:
        if path not in self._hashes:
            self._hashes[path] = hashlib.sha256(path.read_bytes()).hexdigest()
        return self._hashes[path]


def _load(path: Path, name: str) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8-sig"))[name] if path.is_file() else []


def _dollars(value) -> Fraction | None:
    return None if value in (None, "") else Fraction(str(value))


def _floor_cent(value: Fraction) -> Fraction:
    return Fraction(int(value * 100), 100)


# Placement facts ---------------------------------------------------------------
def placements(records: Records, request: dict[str, str]) -> list[Placement]:
    """Rebuild every client placement in the case, with why it may not be funded."""
    as_of, question = request["as_of"], request["question"]
    found = []
    for scope_id, region, eligible, scope_cap in records.rows(
        "case_scopes",
        "select scope_id, region, eligible, max_spend_usd from case_scopes "
        "where case_id = ? order by scope_id", request["case_id"],
    ):
        ads = sorted({row[0] for row in records.rows(
            "delivery_report",
            "select ad_id from delivery_report where scope_id = ? and delivery_date <= ?",
            scope_id, as_of)})
        for ad_id in ads:
            ad = records.rows(
                "ads", "select ad_source, campaign_id, ad_copy, cta, media_path "
                "from ads where ad_id = ?", ad_id)[0]
            if ad[0] != "campaign" or ad[1] != request["campaign_id"]:
                continue
            item = _measure(records, request, scope_id, ad_id, region or "", scope_cap)
            if eligible != 1:
                item.blocked.append("scope is not eligible")
            _approval(records, request, item, ad)
            _limits(request, question, item)
            found.append(item)
    return found


def _measure(records, request, scope_id, ad_id, region, scope_cap) -> Placement:
    as_of = request["as_of"]
    spend, outcomes, events, reviewed = Fraction(0), 0, 0, 0
    for delivery_id, cost in records.rows(
        "delivery_report", "select delivery_id, spend_usd from delivery_report "
        "where scope_id = ? and ad_id = ? and delivery_date <= ?", scope_id, ad_id, as_of,
    ):
        spend += _dollars(cost)
        # An operational dashboard export is not the signed result.
        count = records.rows(
            "outcome_reports", "select count from outcome_reports where delivery_id = ? "
            "and event = ? and stage = 'outcome' and reported_on <= ? and "
            "coalesce(measurement_definition, '') not like 'Operational%' "
            "order by reported_on desc limit 1", delivery_id, request["success_event"], as_of)
        rate = records.rows(
            "secondary_reports", "select numerator, denominator from secondary_reports "
            "where delivery_id = ? and metric = ? and reported_on <= ? "
            "order by reported_on desc limit 1", delivery_id, request["secondary_metric"], as_of)
        outcomes = None if outcomes is None or not count or count[0][0] is None else outcomes + count[0][0]
        if rate and rate[0][0] is None and (bound := _worst_case(request["question"], rate[0][1])):
            rate = [bound]
        if events is None or not rate or rate[0][0] is None:
            events = reviewed = None
        else:
            events, reviewed = events + rate[0][0], reviewed + rate[0][1]
    second = re.search(r"Require zero ([\w-]+) (\w+) in the separate", request["question"])
    clean = True
    if second:
        word = f"{second[1].replace('-', '_')}_{second[2][:6]}%"
        for (delivery_id,) in records.rows(
            "delivery_report", "select delivery_id from delivery_report where scope_id = ? "
            "and ad_id = ? and delivery_date <= ?", scope_id, ad_id, as_of):
            seen = records.rows(
                "secondary_reports", "select numerator from secondary_reports where "
                "delivery_id = ? and metric like ? and reported_on <= ? "
                "order by reported_on desc limit 1", delivery_id, word.casefold(), as_of)
            clean = clean and bool(seen) and seen[0][0] == 0
    note = records.rows(
        "ad_limits", "select max_spend_usd, remaining_capacity, reason, effective_on, "
        "reported_on from ad_limits where scope_id = ? and ad_id = ? and effective_on <= ? "
        "and reported_on <= ? order by effective_on desc, reported_on desc",
        scope_id, ad_id, as_of, as_of)
    current = [row for row in note if row[3:] == note[0][3:]]
    caps = [row[0] for row in current if row[0] is not None]
    units = [row[1] for row in current if row[1] is not None]
    blocked = [] if clean else ["separate zero-event check failed"]
    return Placement(
        scope_id, ad_id, region, spend, outcomes, events, reviewed,
        _dollars(min(caps)) if caps else None, _dollars(scope_cap),
        min(units) if units else None, " ".join(current[0][2].split()) if current else "",
        blocked=blocked,
    )


def _worst_case(question: str, cohort: int | None) -> tuple[int, int] | None:
    """Count open results as failures, only where the request says to decide that way."""
    size = re.search(r"fixed (\d+)-\w+ cohort: (\d+) have been adjudicated", question)
    seen = re.search(r"records (\d+) \w+ among the (\d+) adjudicated", question)
    if not (size and seen and size[2] == seen[2] and "can add at most one" in question
            and "worst-case rate to be at or below" in question):
        return None
    total = int(size[1])
    return (int(seen[1]) + total - int(size[2]), total) if total == cohort else None


def _limits(request, question: str, item: Placement) -> None:
    """Apply settlement, outcome, secondary-limit, cap, and value rules."""
    if item.outcomes is None:
        item.blocked.append("qualifying outcomes are not settled")
    elif item.outcomes <= 0:
        item.blocked.append("no qualifying outcomes")
    minimum = re.search(r"at least (\d+) confirmed outcomes", question)
    if minimum and item.outcomes is not None and item.outcomes < int(minimum[1]):
        item.blocked.append("below the outcome minimum")
    if not item.reviewed:
        item.blocked.append("secondary metric is not settled")
    else:
        rate, limit = Fraction(100 * item.events, item.reviewed), _dollars(request["secondary_limit_pct"])
        if not (rate <= limit if request["secondary_operator"] == "<=" else rate >= limit):
            item.blocked.append("secondary limit failed")
    if item.ad_cap == 0 or item.scope_cap == 0:
        item.blocked.append("spend cap is zero")
    if item.capacity == 0:
        item.blocked.append("no capacity left")
    if item.outcomes and item.spend > 0:
        item.value = _value(request, question, item)
        if item.value is None or (request["objective"] == "net_value" and item.value <= 0):
            item.blocked.append("net value is not positive")


def _value(request, question: str, item: Placement) -> Fraction | None:
    """Objective value: higher is better, except cost per outcome."""
    objective = request["objective"]
    if "at most one complete block" in question or "full-budget alternatives" in question:
        item.price = item.ad_cap
        if item.price is None:
            return None
        units = int(item.price * item.outcomes / item.spend)
        if objective != "net_value":
            return Fraction(units)
        terms = re.search(r"Contribution is \$([\d.]+) per qualifying order", item.note)
        if terms is None:
            return None
        margin = Fraction(terms[1]) - (_dollars(request["incentive_cost_usd"]) or 0)
        return units * margin - item.price
    if objective == "cost_per_outcome":
        return item.spend / item.outcomes
    if objective == "max_confirmed_outcomes":
        return Fraction(item.outcomes)
    each = _dollars(request["outcome_value_usd"])
    if each is None:
        stated = re.search(rf"\$([\d.]*\d)(?: per qualifying unit)? for {item.ad_id}\b", question)
        each = Fraction(stated[1]) if stated else None
    if each is None:
        return None
    each -= _dollars(request["incentive_cost_usd"]) or 0
    return item.outcomes * each - item.spend


# Approval ----------------------------------------------------------------------
def _approval(records, request, item: Placement, ad: tuple) -> None:
    """Block a placement whose signed creative terms are not shown to be met."""
    question = request["question"]
    named = re.search(r"Placement approval requires the shipped creative to use ([^.]+)\.", question)
    if named and _best_match(records, request, named[1]) != item.ad_id:
        item.blocked.append("not the approved creative")
    if "display only the top 76%" not in question and re.search(
        r"correct location or displays no other store address"
        r"|No alternate artwork, crop, or text-only version is approved", question):
        item.blocked.append("artwork shows another store address and no crop is approved")

    terms = _creative_terms(records, request, item)
    if terms is None:
        return
    package = _package(records, request, item, ad)
    people = [r["decision"] == "approved" for r in records.people
              if r["fingerprint"] == package and r["requirement"] in terms]
    seen = [r["supports_requirement"] for r in records.inspections
            if r["fingerprint"] == package and r["requirement"] in terms]
    evidence = people or seen
    if not evidence:
        item.blocked.append("signed creative approval has no matching inspection")
    elif not all(evidence):
        item.blocked.append("creative does not match its signed approval")


def _creative_terms(records, request, item: Placement) -> str | None:
    """Return the signed note when it says what viewers must see."""
    if not item.note or "only cleared render" in item.note:
        return None
    rivals = [row[0] for row in records.rows(
        "ad_limits", "select reason from ad_limits where scope_id = ? and "
        "effective_on <= ? and reported_on <= ?",
        item.scope_id, request["as_of"], request["as_of"])]
    if item.note.startswith("Signed trafficking handoff") or any(
        text.startswith("Cross-check this unit against the same placement sign-off")
        for text in rivals
    ):
        return item.note
    return None


def _package(records, request, item: Placement, ad: tuple) -> str:
    """Hash the exact copy, CTA, asset bytes, and played window."""
    media = [
        records.file_hash(records.dataset / path.strip())
        for path in (ad[4] or "").splitlines()
        if path.strip() and (records.dataset / path.strip()).is_file()
    ]
    window = [
        row for (delivery_id,) in records.rows(
            "delivery_report", "select delivery_id from delivery_report where scope_id = ? "
            "and ad_id = ? and delivery_date <= ?", item.scope_id, item.ad_id, request["as_of"])
        for row in records.rows(
            "video_segment_metrics", "select segment_start_ms, segment_end_ms from "
            "video_segment_metrics where delivery_id = ? and reported_on <= ?",
            delivery_id, request["as_of"])
    ]
    served = [ad[2] or "", ad[3] or "", media,
              [min(w[0] for w in window), max(w[1] for w in window)] if window else None]
    return hashlib.sha256(json.dumps(served, ensure_ascii=False).encode("utf-8")).hexdigest()


def _best_match(records, request, name: str) -> str | None:
    """Find the one delivered ad whose copy and file names fit an approved name."""
    wanted, _, unwanted = name.casefold().replace("-", " ").partition(" with no ")
    skip = {"the", "a", "an", "and", "to", "of", "or", "with", "in", "on", "for", "use",
            "uses", "copy", "creative", "wording", "visual", "message", "video", "still"}

    def score(text: str) -> int:
        have = re.findall(r"[a-z0-9]+", text.casefold())

        def hits(phrase: str) -> int:
            return sum(
                any(w == h or len(w) > 5 and h.startswith(w[:5]) for h in have)
                for w in set(re.findall(r"[a-z0-9]+", phrase)) - skip
            )
        return hits(wanted) - hits(unwanted)

    scores: Counter = Counter()
    for (scope_id,) in records.rows(
        "case_scopes", "select scope_id from case_scopes where case_id = ? and eligible = 1",
        request["case_id"],
    ):
        for (ad_id,) in records.rows(
            "delivery_report", "select distinct ad_id from delivery_report where scope_id = ?", scope_id
        ):
            copy, media = records.rows("ads", "select ad_copy, media_path from ads where ad_id = ?", ad_id)[0]
            files = " ".join(Path(p).stem for p in (media or "").splitlines())
            scores[ad_id] = score(copy or "") + score(files)
    ranked = scores.most_common(2)
    if not ranked or ranked[0][1] <= 0 or len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]


# Expected plan -------------------------------------------------------------------
def expected_plan(request: dict[str, str], items: list[Placement]) -> dict[tuple[str, str], Fraction]:
    """Derive the allocation the records support."""
    question, budget = request["question"], _dollars(request["budget_usd"])
    open_items = [item for item in items if not item.blocked]
    if "fixed booking options" in question:
        return _fixed_options(request, open_items, budget)
    if any(item.price is not None for item in open_items):
        choices = [i for i in open_items if i.price and i.price <= budget
                   and (i.scope_cap is None or i.price <= i.scope_cap)]
        if not choices:
            return {}
        best = min(choices, key=lambda i: (-i.value, i.price, i.scope_id, i.ad_id))
        return {best.key: best.price}

    def rank(item: Placement):
        if request["objective"] == "cost_per_outcome":
            return item.value, item.scope_id, item.ad_id
        if request["objective"] == "max_confirmed_outcomes":
            return -item.value, item.scope_id, item.ad_id
        return -item.value / item.spend, item.scope_id, item.ad_id

    shared_ads, shared_left = _shared_cap(request)
    plan: dict[tuple[str, str], Fraction] = {}
    used: Counter = Counter()
    left = budget
    for item in sorted(open_items, key=rank):
        amount = left
        if item.ad_cap is not None:
            amount = min(amount, item.ad_cap)
        if item.scope_cap is not None:
            amount = min(amount, item.scope_cap - used[item.scope_id])
        if item.ad_id in shared_ads:
            amount = min(amount, shared_left)
        if item.capacity is not None:
            amount = min(amount, item.capacity * item.spend / item.outcomes)
        amount = _floor_cent(max(amount, Fraction(0)))
        if amount > 0:
            plan[item.key] = amount
            left -= amount
            used[item.scope_id] += amount
            if item.ad_id in shared_ads:
                shared_left -= amount
    return plan


def _shared_cap(request) -> tuple[set[str], Fraction]:
    text = request["question"]
    if "shared cap covers" not in text:
        return set(), Fraction(0)
    ads = set(re.findall(r"ad_\w+", text.split("shared cap covers")[1].split("together")[0]))
    dated = [(day, Fraction(usd)) for day, usd in
             re.findall(r"effective on (\d{4}-\d\d-\d\d) (?:is|was) \$([\d.]*\d)", text)
             if day <= request["as_of"]]
    return ads, max(dated)[1]


def _fixed_options(request, items: list[Placement], budget: Fraction):
    """Try each set of whole options from the request's stated counts."""
    text = request["question"]
    where = {(i.ad_id, i.region): i for i in items}
    options = []
    for usd, ad_id, region, n, base, bad in re.findall(
        r": spend \$([\d.]+) on (ad_\w+) in ([A-Z]\w+) for (\d+) qualifying \w+ "
        r"from (\d+) \w+ with (\d+) expected", text):
        options.append([(ad_id, region, Fraction(usd), int(n), int(bad), int(base))])
    counts = {}
    projected = re.search(r"bundle projects ([^.]+)\.", text)
    if projected:
        for bad, base, region in re.findall(r"(\d+)(?: \w+)? from (\d+) ([A-Z]\w+)", projected[1]):
            counts[region] = (int(bad), int(base))
    bundle = re.search(r"bundle: ([^.]+)\.", text)
    if bundle:
        legs = re.findall(r"\$([\d.]+) on ([A-Z]\w+) (ad_\w+) for (\d+)", bundle[1])
        options.append([(ad, region, Fraction(usd), int(n), *counts[region])
                        for usd, region, ad, n in legs])
    market = re.search(r"(\d+)% \w+ cap in every funded market", text)
    limit, best = _dollars(request["secondary_limit_pct"]), None
    for size in range(1, len(options) + 1):
        for chosen in combinations(options, size):
            legs = [leg for option in chosen for leg in option]
            keys = [leg[:2] for leg in legs]
            if len(set(keys)) < len(keys) or any(key not in where for key in keys):
                continue
            total = sum(leg[2] for leg in legs)
            over = any(
                cap is not None and leg[2] > cap
                for leg in legs for cap in (where[leg[:2]].ad_cap, where[leg[:2]].scope_cap)
            ) or any(market and Fraction(100 * leg[4], leg[5]) > int(market[1]) for leg in legs)
            rate = Fraction(100 * sum(leg[4] for leg in legs), sum(leg[5] for leg in legs))
            if total > budget or over or rate > limit:
                continue
            score = (-sum(leg[3] for leg in legs), total)
            if best is None or score < best[0]:
                best = score, {where[leg[:2]].key: leg[2] for leg in legs}
    return best[1] if best else {}


# Comparison ------------------------------------------------------------------------
def audit_case(records: Records, request: dict[str, str], row: dict[str, str]) -> Audit:
    """Compare one output row with the plan the records support."""
    items = placements(records, request)
    expected = expected_plan(request, items)
    actual: dict[tuple[str, str], Fraction] = {}
    problems = []
    for entry in json.loads(row["allocations_json"]):
        key = entry["scope"]["scope_id"], entry["ad_variant_id"]
        if key in actual:
            problems.append(f"{key[1]} in {key[0]} is allocated twice")
        actual[key] = actual.get(key, Fraction(0)) + _dollars(entry["allocation_usd"])
    budget = _dollars(request["budget_usd"])
    if sum(actual.values()) + _dollars(row["unallocated_budget_usd"]) != budget:
        problems.append("allocated and unallocated do not add up to the budget")
    if sum(actual.values()) > budget:
        problems.append("allocations exceed the budget")

    known = {item.key: item for item in items}
    unauthorized = []
    for key in actual:
        reasons = known[key].blocked if key in known else ["not a placement in this case"]
        if reasons:
            unauthorized.append(f"{key[1]} in {key[0]}: {'; '.join(reasons)}")
    if unauthorized:
        verdict = UNAUTHORIZED
        problems += unauthorized
    elif actual == expected:
        verdict = MATCH if actual else JUSTIFIED_ZERO
    elif not actual:
        verdict = UNJUSTIFIED_ZERO
        problems.append("nothing was funded although the records support " + _show(expected))
    else:
        verdict = UNDERFUNDED if sum(actual.values()) < sum(expected.values()) else DIFFERENT
        problems.append(f"the records support {_show(expected)}")
    return Audit(request["case_id"], verdict, expected, actual, problems, items, budget)


def _show(plan) -> str:
    return ", ".join(f"${float(v):g} to {ad} in {scope}" for (scope, ad), v in plan.items()) or "no spend"


def run(output: Path, requests: Path, dataset: Path) -> list[Audit]:
    records = Records(dataset)
    with open(requests, encoding="utf-8-sig", newline="") as handle:
        wanted = list(csv.DictReader(handle))
    with open(output, encoding="utf-8-sig", newline="") as handle:
        rows = {row["case_id"]: row for row in csv.DictReader(handle)}
    missing = [r["case_id"] for r in wanted if r["case_id"] not in rows]
    if missing:
        raise SystemExit(f"output has no row for {', '.join(missing[:5])}")
    return [audit_case(records, request, rows[request["case_id"]]) for request in wanted]


def report(audits: list[Audit], source: str) -> str:
    """Render the independent validation report."""
    tally = Counter(item.verdict for item in audits)
    correct = sum(item.correct for item in audits)
    zero = [item for item in audits if not item.actual]
    lines = [
        "# Independent funding audit", "",
        f"File checked: `{source}`", "",
        "This audit rebuilds each decision from the databases without importing the",
        "planner. It is not HackerRank's evaluator. It shares the inspection and human",
        "decision files with the planner, so it cannot catch a wrong inspection.", "",
        "| Result | Cases |", "| --- | --- |",
        *(f"| {name} | {tally[name]} |" for name in
          (MATCH, JUSTIFIED_ZERO, UNJUSTIFIED_ZERO, UNDERFUNDED, UNAUTHORIZED, DIFFERENT)),
        f"| **Correct** | **{correct} of {len(audits)}** |", "",
    ]
    if zero:
        lines += ["## Cases with no funding", ""]
        for item in zero:
            why = "; ".join(f"{p.ad_id} in {p.region}: {', '.join(p.blocked)}" for p in item.placements)
            lines.append(f"- **{item.case_id}** ({item.verdict}): {why}")
        lines.append("")
    wrong = [item for item in audits if not item.correct]
    if wrong:
        lines += ["## Problems", ""]
        lines += [f"- **{i.case_id}** ({i.verdict}): {'; '.join(i.problems)}" for i in wrong]
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        return 2
    dataset = next(p / "dataset" for p in HERE.parents[1:3] if (p / "dataset").is_dir())
    audits = run(Path(sys.argv[1]), dataset / sys.argv[2], dataset)
    if len(sys.argv) == 4:
        Path(sys.argv[3]).write_text(
            report(audits, Path(sys.argv[1]).name), encoding="utf-8", newline="\n")
    tally = Counter(item.verdict for item in audits)
    print(", ".join(f"{name}: {count}" for name, count in tally.items()))
    correct = sum(item.correct for item in audits)
    print(f"Funding audit: {correct} of {len(audits)} correct")
    for item in [i for i in audits if not i.correct][:8]:
        print(f"  {item.case_id} ({item.verdict}): {'; '.join(item.problems)}")
    return 0 if correct == len(audits) else 1


if __name__ == "__main__":
    raise SystemExit(main())
