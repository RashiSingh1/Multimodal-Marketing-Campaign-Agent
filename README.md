<div align="center">

# Multimodal AI-Powered Marketing Campaign Intelligence & Optimization Agent

**Decides which ads to fund, where to run them, and how much to spend, and cites the record behind every decision.**

**Python 3.12 · Google Gemini · Groq · SQLite · pytest**

[Problem](#the-problem) · [Example](#one-decision-end-to-end) · [Architecture](#architecture) · [AI](#ai-capabilities) · [Results](#validation-results) · [Setup](#setup) · [Limitations](#limitations)

</div>

---

| 500 | 37 / 37 | 6,701 | 259 |
| :---: | :---: | :---: | :---: |
| budget requests planned | published sample allocations matched | source citations checked, 0 violations | automated tests passing |

Built for the HackerRank Orchestrate challenge (December 2026), which covers 30 client campaigns.

## The problem

An agency must decide where each client's next dollar goes. The obvious answer is often wrong:

- The ad with the cheapest clicks may not produce customers.
- The cheapest result may break a second limit, such as returns or no-shows.
- The newest number may still be open, and an open result is not a zero.
- The best performer may not match the creative the client signed off.

This agent reads campaign briefs, eight SQLite databases, and the ad creatives. It returns a budget split, the metrics behind it, creative edits, A/B test designs, and citations. When the evidence does not support spending, it leaves the money unallocated and says why.

## One decision, end to end

Request `case_75` has $130 and two ads in the same market. Performance cannot separate them:

| Ad | Cost per attended demo | No-show rate (limit 20%) | What the artwork shows | Decision |
| --- | ---: | ---: | --- | --- |
| `ad_54` | $12.58 | 17.74% | Spend by team, project, or key | **Funded, $130** |
| `ad_55` | $12.58 | 16.98% | Changes by provider and model | Blocked |

The client's signed placement note requires artwork with an **ownership breakdown**. Only `ad_54` has one. `ad_55` has the better no-show rate and still gets nothing, because approval is a hard rule.

## Architecture

**The model gathers evidence and suggests ideas. Deterministic code decides the money.**

```mermaid
flowchart TB
    REQ["Client request"]

    subgraph SRC["Evidence sources, read-only"]
        DB[("8 SQLite databases")]
        BRIEF["Campaign briefs"]
        MEDIA["Images and videos"]
    end

    subgraph AI["Model layer, optional"]
        LOOP["Tool-calling agent<br/>Gemini or Groq"]
        CHECK["Grounding checks<br/>IDs and numbers"]
        SAVED[("Saved findings")]
        LOOP --> CHECK --> SAVED
    end

    subgraph CORE["Deterministic core"]
        RET["Evidence retrieval<br/>and settlement rules"]
        MET["Metrics"]
        GATE["Constraints and<br/>creative approval gate"]
        ALLOC["Budget allocator"]
        RET --> MET --> GATE --> ALLOC
    end

    REC["Recommendations<br/>and human-review items"]

    subgraph QA["Validation"]
        VAL["Output validator"]
        AUD["Evidence auditor"]
        FUND["SQL funding audit"]
    end

    OUT["output.csv and case traces"]

    REQ --> RET
    REQ --> LOOP
    SRC --> RET
    SRC --> LOOP
    ALLOC --> REC
    SAVED -. "advice only, never amounts" .-> REC
    REC --> VAL --> OUT
    REC --> AUD --> OUT
    OUT --> FUND
```

The dotted line is the key design choice: no model output reaches the allocator.

## Workflow

1. **Load** the request, its evidence cutoff date, and the campaign brief.
2. **Retrieve** scopes, deliveries, outcomes, limits, and tests for that case only.
3. **Settle** each result: the latest report available at the cutoff counts, and open reports stay pending.
4. **Measure** the primary metric and the client's second limit.
5. **Gate** every placement on eligibility, limits, spend caps, and signed creative terms.
6. **Allocate** by objective, up to each cap. Block and reservation requests are funded as whole bookings.
7. **Recommend** creative edits and single-change A/B tests, with a decision rule for each test.
8. **Validate** the plan against the source records before `output.csv` is replaced.

## AI capabilities

| Capability | How it works |
| --- | --- |
| **Model-chosen tools** | The model picks from 11 tools: ten read-only evidence tools, and one to submit findings. It chooses the calls, the arguments, and the order. |
| **Multimodal inspection** | Asks a specific question about the real asset. Gemini handles images and video. Groq handles images. |
| **Grounding checks** | A finding is dropped if its IDs or numbers did not come from a tool result, or if it promises future performance. |
| **Two providers** | Gemini and Groq share the same prompts, tools, and checks. The Groq connector uses only the standard library. |
| **Safe failure** | A failed or missing model never becomes an approval. The plan falls back to the deterministic steps and the trace says so. |
| **Usage records** | Requests, tokens, model names, and tool sequences are saved for each investigated case. |

**How much of this run used a model?** One of the 500 cases (`case_36`) was completed by a live model, Qwen 3.8 27B on Groq. It chose its own tools across 5 turns and used 26,075 tokens. The other 499 used the deterministic path, with creative observations an AI assistant had recorded beforehand. Free-tier quotas limited wider use.

## Key features

- **Approval as a hard constraint.** Missing, provisional, conflicting, or mismatched sign-offs block funding.
- **No silent zeros.** An audit fails any plan that withholds budget the evidence supports.
- **Honest A/B logic.** A creative element gets credit only when a completed test isolated it.
- **Human review without fake confidence.** The agent lists concrete reasons to look, not an uncalibrated score.
- **Traceable output.** Each scored case has a JSON trace from evidence to verdict.
- **Exact money.** Budget arithmetic uses `Decimal`.

## Validation results

Latest full run, 29 December 2026:

| Check | Result |
| --- | --- |
| Automated tests | 259 passed |
| Published sample plans, budget allocation | **37 of 37 match** |
| Rule check in plain SQL | 0 violations across 6,701 citations |
| Funding audit, rebuilt from the databases | 500 of 500 agree |
| Scored output | 496 cases funded, 4 justified zeros |
| Budget placed | $63,054 of $70,136 |

### Against simple baselines

| Strategy | Sample plans matched | Agrees with funding audit | Cases with unauthorized funding |
| --- | ---: | ---: | ---: |
| **This agent** | **37 / 37** | **500 / 500** | **0** |
| Lowest cost per outcome | 2 / 37 | 246 / 500 | 136 |
| Cheapest click | 1 / 37 | 165 / 500 | 129 |
| Fund nothing | 2 / 37 | 4 / 500 | 0 |

> [!NOTE]
> Only the 37 samples have published answers. The funding audit shares no planner code, but this project wrote both, and both read the same creative inspections. Read 500 of 500 as internal consistency, not as an official accuracy score.

Reports: [decision quality](code/evaluation/decision_quality.md) · [funding audit](code/evaluation/funding_audit.md) · [per-case evaluation](code/evaluation/evaluation.md) · [model usage](code/evaluation/usage_report.md)

## Tech stack

| Area | Tools |
| --- | --- |
| Core | Python 3.12, mostly the standard library |
| Data | SQLite, CSV, JSON |
| AI | Google Gemini (`google-genai`), Groq chat API |
| Testing | pytest, `unittest`, scripted clients, local HTTP stand-ins |

## Project structure

```text
code/
├── agent/         Orchestration, tool-calling agent, prompts
├── data/          Request loading, evidence retrieval, settlement rules
├── analysis/      Metrics, creative inspection, approval gate, model connectors
├── decision/      Constraints, allocator, recommendations, human review
├── validation/    Output contract checks
├── evaluation/    Audits, baselines, reports, case traces
├── tests/         Test suite
├── main.py        Build output.csv
├── investigate.py Run the model-driven agent
└── run_all.py     Tests, samples, full run, and audits
output.csv         500 finished plans
```

## Setup

**You need** Python 3.12 or later and the challenge's `dataset/` folder at the repository root. The dataset belongs to HackerRank and is not included, so the pipeline and most tests will not run without it.

```bash
git clone https://github.com/RashiSingh1/orchestrate-campaign-agent.git
cd orchestrate-campaign-agent
python -m pip install -r code/requirements.txt
```

**Run everything.** No API key is needed:

```bash
python code/run_all.py
```

**Read one decision:**

```bash
python code/check_agent.py --case case_75
```

**Use a model (optional).** Copy `code/.env.example` to `.env` at the repository root and add a Gemini or Groq key. Keep `ENABLE_GEMINI_CREATIVE_ANALYSIS=false` so that normal runs make no calls. Git ignores `.env`.

```bash
python code/investigate.py --check      # one small request to test the key
python code/investigate.py --limit 5    # investigate five cases
python code/run_all.py                  # rebuild the output with the findings
```

## Limitations

- **Little live model coverage.** One scored case so far. The benefit of model-led investigation has not been measured.
- **Creative matching depends on recorded inspections.** A person can overrule any of them, but few have been reviewed.
- **Grounding is partial.** The checks confirm that IDs and numbers are real, not that a record fully supports the claim.
- **Saved findings can go stale.** Reuse checks the request, report IDs, and prompts, but not yet changes to report values, briefs, or assets.
- **Creative quality is not scored.** Some recommendations are still generic.

**Next:** content-based expiry for saved findings, claim-to-record checks, and a comparison with and without the model.

---

<div align="center">

## Author

**Rashi Kumari**
