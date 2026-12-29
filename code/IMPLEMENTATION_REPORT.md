# Implementation report: 2026-12-28

This round answers the evaluator feedback on the submission that scored 62.2.
The plan written before the changes is in `../IMPROVEMENT_PLAN.md`.

**`evaluation/usage_report.md` states how many cases a model investigated.** The
model-driven agent is built and tested against scripted and stand-in servers. It
has also run on real cases. `evaluation/model_runs/` has every finished one. See "Not completed".

## Feedback and what changed

| Feedback | Change | Where |
| --- | --- | --- |
| Model role not shown; fixed tool sequence | A Gemini tool-calling loop. The model picks tools, arguments, and when to stop | `agent/evidence_agent.py`, `investigate.py` |
| Prompts lack retrieval and planning duties | Role, tools, evidence rules, approval limits, and when to ask for clarification | `agent/prompts.py` |
| Asset-specific notes, narrow phrases | `inspect_creative` tool answers a question about the asset in context. Any signed note that sets creative terms counts, not only fixed phrases. Recorded observations moved from code to data | `agent/evidence_agent.py`, `analysis/creative_clearance.py`, `analysis/recorded_inspections.json` |
| Checks do not show a decision is right; an all-unallocated plan passes | An audit rebuilds the expected plan from raw SQL | `evaluation/funding_audit.py` |
| Approval not a hard constraint; signed approvals withheld | One gate, applied to every placement | `analysis/creative_clearance.py`, `decision/constraints.py` |
| Vague CSV evidence | Counts, spend, report and settlement dates, note terms, and the figure behind each zero | `decision/evidence_notes.py`, `decision/recommendations.py`, `decision/answers.py` |
| Human review unclear | A list of concrete reasons, no confidence score | `decision/review.py` |

## Results

| Check | Result |
| --- | --- |
| Tests | 259 passed, 809 subtests passed, 0 failed, 0 skipped |
| Worked samples | 37 of 37 allocations match |
| Scored run | 500 rows, 496 funded, 584 placements, $63,054 of $70,136 |
| Project evaluator | 500 of 500 |
| Source check | 0 violations in 6,701 citations |
| Funding audit | 500 of 500, and 37 of 37 worked plans |
| Repeat run | Identical file |
| CSV header | Unchanged |
| `dataset/`, `.env` | Unchanged |

## Submitted output against the new output

| | Submitted | New |
| --- | ---: | ---: |
| Cases funded | 458 | 496 |
| Budget placed | $57,849 | $63,054 |
| Correct by the funding audit | 462 | 500 |
| Valid funding withheld | 38 | 0 |
| Citations with a publication date | 0 | 2,512 |
| Cases with creative advice | 152 | 263 |
| Cases with a comparison or proposed test | 170 | 170 |

All 38 changed allocations went from $0 to funded. No funded case changed.
Whether the official score improves is unknown.

## The approval change, stated plainly

The submitted version treated the client's signed note as a requirement and then
asked for a second human sign-off. 38 cases had no such sign-off, so they stayed
at $0. The signed note is now the approval.

The remaining question is whether the served ad matches the note. For 38 funded
placements that answer rests only on observations an **AI assistant** recorded
from the files. The project owner confirmed 3 more funded placements, and 20 are
matched by name in the catalog. An earlier version of this project also funded 496 cases,
and its output was changed because that task asked for a person's sign-off. A
person can still overrule any ad in `evaluation/clearance-review.html`.

Missing, provisional, not-yet-effective, and conflicting notes block funding.

## Another rule found

Cases 382 and 429 ask for zero live-mode misroutes in a separate review. That was
not checked before. It is now. Both counts are zero, so no budget changed.

## How the model part was tested

- Scripted clients in `tests/test_evidence_agent.py`.
- All 500 cases over HTTP against a local stand-in, with the real SDK: 2,523
  requests, 0 failures, 0 changes to any budget. The stand-in's answers are
  invented, so this shows that the code works, not that Gemini does.
- The 2026-12-27 live check covered other calls. It is not evidence that a model
  powered the scored run.

## Not completed

1. **A real Gemini run of the evidence agent.** This workspace cannot reach
   Google. Run `python code/investigate.py` with your key, then rebuild.
2. **Token use and cost of that run** are unknown until it happens.
3. **Creative quality is not measured.** Only references and figures are counted.

## Remaining risks

- The funding audit shares no code with the planner, but the same project wrote
  both, and both read the same inspection records. Only the 37 samples have
  published answers.
- About 29% of creative recommendations have no exact copy line, asset, or timestamp.
- Without a model, most creative text comes from templates.
- In an extracted `code.zip`, one test fails because it looks for the project's
  `.gitignore`, which is not part of the archive. All others pass there.

## Changes to existing tests

Three tests from the previous round asserted the second sign-off. They were
rewritten for the rule above, and none was removed:

| Test | Now asserts |
| --- | --- |
| `test_two_agreeing_models_...` | Agreement confirms a match with the signed note |
| `test_ai_evidence_alone_never_releases_budget`, now `test_an_uninspected_creative_waits_for_a_person` | No evidence means no funding |
| `test_auditor_rejects_funding_without_...` | The auditor rejects funding without matching evidence |

New files: `test_approval_gate.py`, `test_funding_audit.py`,
`test_evidence_agent.py`, `test_csv_evidence.py`, `test_groq.py`.

## Groq, added 2026-12-29

`analysis/groq_analyzer.py` lets the same evidence agent run on a Groq model. The
tools, checks, and prompts are shared with Gemini. It was tested against a local
server, and it finished one real case, case_36. Groq has no video input, so videos are reported as not inspected.

## Defects fixed across all rounds

| # | Defect | Effect |
| --- | --- | --- |
| 1 | Empty `settles_on` read as pending | All budgets unallocated in all 500 cases |
| 2 | Model suggestions cited a file path as a source ID | Enabling Gemini failed the whole run with no output |
| 3 | Block bookings funded partially and twice | 10 scored cases |
| 4 | Shared caps across ads ignored | 8 scored cases over the cap, 18 affected |
| 5 | Signed creative requirements never checked | 42 signed notes and 20 named approvals |
| 6 | Provisional limits still applied after a signed revision | 8 placements under-funded |
| 7 | Dashboard export replaced a signed reconciliation | case_323 |
| 8 | Any positive remaining capacity blocked funding | case_01 |
| 9 | Default `gemini-2.5-flash` is limited to existing users | New keys may be refused |
| 10 | Thinking tokens left out of output tokens | Usage under-reported |
| 11 | Evaluator called the models again | False mismatches and double cost |
| 12 | Sample runs overwrote the scored usage report | Wrong submission report |
| 13 | A model suggestion replaced the evidence-based test | Lost recommendations |
| 14 | Auditor compared a rounded rate with the limit | Could disagree at the boundary |
| 15 | Word matching: "book", "keep", "location", "ad" inside other words | Irrelevant advice, 4 cases wrongly blocked |
| 16 | Tests with failed assignment audits reported as ordinary results | Unsupported credit |
| 17 | "Copy held fixed" reported when the copy was what changed | Wrong test design |
| 18 | Any reference accepted if the ad had an image | Unsupported citations |
| 19 | The standalone evaluator did not load `.env` | A good Gemini run would be marked as failed |
| 20 | Two names for one model could count as two opinions | False agreement could release budget |
| 21 | Two agreeing models, or an AI review, could release budget | AI acted as an approver. A person now decides |
| 22 | A model the API did not name was assumed to be the requested one | Independence could be claimed without proof |
| 23 | Invalid keys were treated like any other error; waits ignored Google's requested delay | Wasted requests |
| 24 | Responses without usable token counts were not reported | Totals could look complete when they were not |
| 25 | A second sign-off was required on top of a signed note | 38 cases with valid funding left at $0 |
| 26 | Nothing checked for wrongly withheld budget | A plan funding nothing passed |
| 27 | Separate zero-misroute requirement not checked | Cases 382 and 429 |
| 28 | A live review that settled nothing cancelled a recorded inspection | Valid funding could be withheld |

Row 21 describes the earlier rule. Row 25 replaces it.

## Commands

```powershell
python code/investigate.py --limit 5   # real Gemini calls, 5 cases
python code/investigate.py             # the rest; safe to stop and resume
python code/run_all.py --package       # all checks, output.csv, code.zip
python code/check_agent.py             # rules of the problem statement
```
