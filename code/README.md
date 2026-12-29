# Campaign planning implementation

## Runtime

The implementation uses Python 3.12. The default pipeline requires
`python-dotenv` to load optional local configuration; Gemini support is
optional and needs a local API key. `evaluation/usage_report.md` states whether a
model took part in the run behind the current `output.csv`.

Install the declared dependencies from the repository root:

```powershell
python -m pip install -r code/requirements.txt
```

In the extracted code archive, use `python -m pip install -r requirements.txt`.

From the repository root, run the focused/regression suite and compilation
check with:

```powershell
python -m unittest discover -s code/tests -v
python -m compileall -q code
```

The archive contains these solution files at its root. When running an
extracted archive beside the supplied `dataset/`, use `python main.py`.

The sample pipeline can be run without touching the scored request file:

```powershell
python code/main.py --requests dataset/sample_marketing_requests.csv --output "$env:TEMP\campaign-sample-output.csv"
```

The main entry point defaults to `dataset/marketing_requests.csv` and writes
`output.csv` at the repository root. Add `--trace-dir <new-directory>` to
write one JSON trace per request from the same run. Each trace records the
request, brief, retrieved evidence, metrics, allocation, recommendations,
output row, and internal evaluator verdict. Trace directories must not
already exist.
An existing CSV can be reevaluated with:

```powershell
$env:PYTHONPATH = "code"
python -m evaluation.main --output output.csv --requests dataset/marketing_requests.csv
```

The pipeline keeps request order, validates each row against retrieved
evidence and deterministic metrics, checks the CSV round trip, and only then
replaces its requested output path. `evaluation/evaluator.py` renders one
verdict per case with the evidence cutoff, metric statuses/values, decision,
budget, recommendations, and cited source IDs.

From the repository root, reproduce the scored output with:

```powershell
python code/main.py
```

To regenerate the per-case report after the output run:

```powershell
$env:PYTHONPATH = "code"
python -m evaluation.main --output output.csv --requests dataset/marketing_requests.csv --report code/evaluation/evaluation.md
```

## Architecture

```text
request
  |-- model-driven evidence agent (optional, run first with investigate.py)
  |     Gemini picks tools -> tool results -> ... -> submit_findings
  |     check_findings drops unsupported claims; the rest is saved per case
  |
  '-- fixed evidence steps -> metrics -> constraints + approval gate -> allocation
                                                                          |
        saved findings add advice, tests, and review questions only ----> |
                                                                          v
              recommendations -> validator, auditor, funding audit -> output.csv
```

Python code makes every budget decision. No model output reaches the allocator.

## Model-driven evidence gathering

```powershell
python code/investigate.py --limit 5   # try 5 cases
python code/investigate.py             # all remaining cases; stop and resume freely
python code/run_all.py --package       # rebuild output.csv with the findings
```

- **Provider.** Groq if `.env` has `GROQ_API_KEY`, otherwise Gemini. Force one with
  `--provider`. `--check` sends one tiny request to test the key. Groq cannot watch
  video, so a video is reported as not inspected. `GROQ_MODEL` sets the model;
  the default can read images, and `openai/gpt-oss-120b` cannot.
- **Tools.** The model gets eleven tools and decides which to call, on which ads
  and scopes, and when to stop. Definitions and instructions are in
  `agent/prompts.py`. The loop is in `agent/evidence_agent.py`.
- **Checks.** A finding is kept only if its source IDs came back from tools the
  model called, its numbers appear in those results, and it promises no future
  performance. Everything dropped is recorded with the reason.
- **Replay.** Findings are saved in `evaluation/model_runs/`, one file per case,
  with tool calls, model name, and tokens. `main.py` reuses them only while the
  request, evidence, and prompts are unchanged, so the CSV is reproducible.
- **No model.** The plan uses the fixed steps and the trace says `not_run`.

## Creative approval gate

A client's signed placement note (`ad_limits.reason`, dated by `effective_on` and
`reported_on`) is the approval. There is no other approval table.

| Situation | Status | Funding |
| --- | --- | --- |
| Signed note in force, and the served ad matches its terms | Met | Allowed if every other rule passes |
| The ad contradicts the terms | Not met | Blocked |
| Note is provisional, not in force yet, or conflicts with another | Awaiting a person | Blocked |
| No evidence of what the served ad shows, or the ad changed | Awaiting a person | Blocked |

Whether an ad matches is a question of fact. The answer comes from
`analysis/creative_evidence.json`: observations an AI assistant recorded from the
files, tied to the exact copy, button, asset bytes, and played window. A person
can confirm or overrule any of them in `evaluation/clearance-review.html`, which
downloads a new `analysis/human_clearances.json`. A person's decision wins.

Notes that name the approved creative ("Placement approval requires ...") are
matched against the ad catalog.

## Gemini setup

The default run makes no model calls. To turn Gemini on, copy `.env.example` to
`.env` at the repository root and set the values there.

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Your key |
| `ENABLE_GEMINI_CREATIVE_ANALYSIS` | `true` to allow calls in normal runs |
| `GEMINI_MODEL` | Primary model. Default `gemini-3.8-flash` |
| `GEMINI_SECONDARY_MODEL` | Second model. Default `gemini-3.5-flash-lite` |
| `CREATIVE_MODEL_CHAIN` | Optional full chain, replaces the two above |
| `GEMINI_MAX_API_CALLS`, `GEMINI_MAX_RETRIES` | Limits per model |
| `GEMINI_REQUEST_TIMEOUT_SECONDS`, `GEMINI_VIDEO_TIMEOUT_SECONDS`, `GEMINI_VIDEO_POLL_INTERVAL_SECONDS` | Waiting times |
| `GEMINI_MAX_FILE_SIZE_MB`, `GEMINI_API_VERSION` | Upload limit and API version (`v1beta`) |
| `CREATIVE_MODEL_CACHE_DIR`, `MODEL_PRICING_USD_PER_MTOK` | Saved answers and cost estimate |

## Model routing

- The primary model describes assets. If it fails, the second model is asked and
  the fallback is recorded. No other model is ever substituted.
- For a signed requirement, both models are asked. They count as two only if the
  API names two different models in `model_version`. A missing name, the same
  name, or a repeated response counts as no independence, and the result says so.
- Both defaults are Google models. This is multi-model, not multi-provider.
- Valid answers are saved in `code/.model_cache`. The evaluator replays them and
  makes no calls. Model answers can vary, so delete the cache only for a new run.

## Run everything

```powershell
python code/run_all.py            # tests, samples, scored run, audits, baselines
python code/run_all.py --package  # the same, then build code.zip
```

It stops at the first failure. To check the finished files against each rule in
the problem statement, or to read one plan:

```powershell
python code/check_agent.py
python code/check_agent.py --case case_275
```

## Check Gemini live

```powershell
python code/live_check.py            # about 20 generation requests
python code/live_check.py --reviews  # up to about 205 more
```

It starts with one short text request per model and stops there if either fails.
Results go to `live-check-report.json`, without the key. Exit codes: 0 passed,
1 a check failed, 2 not configured, 3 Google not reachable.

## Usage and errors

Generation, upload, polling, and deletion requests are counted separately, with
input tokens and output tokens including thinking tokens. Responses without
usable token counts are counted too, so a total is never quietly too low. See
`evaluation/usage_report.md`.

| Failure | What happens |
| --- | --- |
| Invalid key, missing model | No retry. The model is off for the rest of the run |
| Rate limit, server error, network, timeout | Retried up to `GEMINI_MAX_RETRIES`, waiting 1, 2, 4, 8 s or the time Google asks for (at most 60 s) |
| Malformed, incomplete, or empty reply | Rejected, second model asked |
| Low confidence or disagreement | Unverified |
| Upload fails or video processing takes too long | Error recorded, upload deleted |
| Deletion fails | Counted and reported |

No failure becomes a clearance.

## Security

`.env` is ignored by Git and must stay out of every ZIP. The code never prints
the key and removes it from error text. Make ZIPs from a clean copy without
`.env`, and list their contents before sharing.

## How decisions are made

- **Comparisons.** Completed tests are reported per arm. A change gets credit
  only when the test isolates it and the assignment audit is clean. Otherwise
  the plan proposes a clean single-change test. Proposed tests never affect
  today's allocation.
- **Allocation.** Placements that pass every check are ranked by the request's
  objective and funded up to their caps. Block and reservation requests fund at
  most one whole booking.
- **Creative requirements.** See the approval gate above.
- **Human review.** `decision/review.py` lists missing or conflicting approvals,
  unconfirmed evidence, rules the code cannot read, and model questions. There is
  no confidence score, because nothing exists to calibrate one.
- **Direct answers.** `decision/answers.py` explains the decision in reply to the
  question. It reads finished results and cannot change an amount.
- **Evaluation.** `evaluation/evaluator.py` runs the output validator and a
  separate auditor. `evaluation/source_check.py` repeats the hard rules in plain
  SQL without importing project code. `evaluation/funding_audit.py` also rebuilds
  what should have been funded, so a plan that withholds valid money fails.
  `evaluation/baseline.py` compares the result with three simple baselines.

## Status and limitations

See [`IMPLEMENTATION_REPORT.md`](./IMPLEMENTATION_REPORT.md) for current results
and limitations, and [`SETTLEMENT_SEMANTICS.md`](./SETTLEMENT_SEMANTICS.md) for
the settlement rule.
