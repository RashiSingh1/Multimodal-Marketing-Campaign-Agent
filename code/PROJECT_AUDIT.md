# Project Audit — December 2026 Orchestrate

**Scope:** Read-only audit of the supplied checkout before implementation. This report is the only new audit deliverable; no implementation code was written, no supplied dataset was changed, and the 500 scored requests were not run through an agent. The existing `log.txt` was preserved and appended to, as required by the repository transcript instructions.

## Executive summary

- The repository contains the challenge instructions, the complete listed dataset, 30 campaign briefs, 8 SQLite databases and creative assets. Every listed campaign and data file was present.
- There are 500 scored request rows and 37 worked sample requests. The 500-row file was inventoried structurally only; recommendations were not generated.
- Every one of the 17 existing files under `code/` was zero bytes at the time of this audit. These are empty starter placeholders, not an existing implementation. The evaluation reports are also empty.
- The database tables have primary keys but declare no foreign keys. Join semantics are documented in the challenge statement and can be corroborated by matching identifiers; implementation must not treat a shared-looking field as a relationship without this evidence.
- The environment has Python 3.12.10 and several installed packages, including `google-genai` and FastAPI, but the repository has no dependency manifest and no configured or referenced model/API integration.
- The sample output has the required header, its case IDs match the sample requests, all JSON columns parse to arrays of objects, and the worked allocations reconcile to their sample budgets.
- All 240 media-path entries in the ad catalog resolve to files. The catalog contains newline-separated multi-image paths, which must be handled as multiple assets rather than a single path.

## Repository structure

```text
.
├── AGENTS.md
├── README.md
├── SUBMISSION.md
├── agent_trace_instructions.md
├── log.txt
├── problem_statement.md
├── code/
│   ├── main.py
│   ├── agent/{agent.py,prompts.py,tools.py}
│   ├── analysis/{ab_test_anlyzer.py,creative_analyzer.py,metrics.py}
│   ├── data/{database.py,evidence_retriever.py,request_loader.py}
│   ├── decision/{budget_allocator.py,constraints.py}
│   ├── evaluation/{evaluation.md,main.py,usage_report.md}
│   └── validation/{output_validator.py,validator.py}
└── dataset/
    ├── marketing_requests.csv
    ├── sample_marketing_requests.csv
    ├── sample_output.csv
    ├── output.csv
    ├── output_json.md
    ├── campaign_briefs/       (30 Markdown files)
    ├── media/                 (39 subdirectories; 88 files)
    └── *.sqlite               (8 databases)
```

`.git/` and `.github/modernize/.runtime/agent-hooks/` are also present. The initial worktree was on `main` and already had untracked `code/` starter directories and `log.txt`; these pre-existing changes were not cleaned up or replaced. No `code/` README, requirements file, `pyproject.toml`, lockfile, root-level generated `output.csv`, or prepared submission archives were found.

### Existing starter files

All of these were zero bytes at audit time:

- `code/main.py`
- `code/agent/agent.py`, `prompts.py`, `tools.py`
- `code/analysis/ab_test_anlyzer.py`, `creative_analyzer.py`, `metrics.py`
- `code/data/database.py`, `evidence_retriever.py`, `request_loader.py`
- `code/decision/budget_allocator.py`, `constraints.py`
- `code/evaluation/evaluation.md`, `main.py`, `usage_report.md`
- `code/validation/output_validator.py`, `validator.py`

`ab_test_anlyzer.py` is spelled differently from the conventional `analyzer` spelling; check imports and naming before implementation. No behavior currently exists to review.

## Runtime, dependencies, and API/model integration

- **Python:** `3.12.10` (64-bit Windows build).
- **Project dependency declarations:** none found. The installed environment includes `google-genai 2.33.0`, `fastapi 0.141.1`, `pandas 3.0.5`, SQLAlchemy, and other packages. These are environment observations, not declared project dependencies or proof of intended use.
- **Existing API/framework:** no Python imports, code, manifest, or documentation specifies a web framework, HTTP API, model provider, model name, or API protocol. There are no implementation files to connect to an integration. The README's supplied starter command is `python3 code/main.py`; the challenge asks for an agent with data/creative tools but does not prescribe a web service.
- **Credentials:** no credential values were inspected or included. There is no documented credential/configuration template in the checkout.

**Ambiguity:** “run the solution through its API” can mean a model API or the agent's own interface. Current repository documentation supplies a Python entry-point command, not an HTTP API contract. Unless the challenge owner says otherwise, a local Python entry point with well-defined internal tools is the least-assumptive interpretation; a model provider and model should be selected only after availability and cost are confirmed.

## CSV inspection

| File | Records (excluding header) | Findings |
|---|---:|---|
| `dataset/marketing_requests.csv` | 500 | Unique `case_id`; 30 `campaign_id` values. Header: `case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`. No scored plans were generated. |
| `dataset/sample_marketing_requests.csv` | 37 | Unique case IDs; same request fields as the scored file. Its IDs match the sample output one-for-one. |
| `dataset/sample_output.csv` | 37 | Header is the required 8-column output contract. All five `_json` columns parse as arrays containing objects; sample budget totals reconcile to request budgets. |
| `dataset/output.csv` | 0 | Blank submission template with the required header. |

Required output header, in order:

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

The sample output was checked structurally and for allocation arithmetic, not treated as an oracle for the 500 scored cases. `dataset/output_json.md` describes the expected array/object shapes, status values, secondary-limit checks, comparison fields, evidence references, and request-dependent test-feasibility fields.

## SQLite schemas

All eight databases were opened read-only. Each contains one user table. SQLite declares **no foreign keys in any table**. `PK` below identifies the declared primary key; columns not marked PK are not part of it.

| Database / table | Rows | Columns and declared types | Primary key |
|---|---:|---|---|
| `ab_tests.sqlite` / `ab_tests` | 210 | `comparison_id TEXT`, `arm_id TEXT`, `delivery_id TEXT`, `assignment_method TEXT`, `changed_element TEXT`, `held_fixed TEXT`, `reported_on TEXT` | (`comparison_id`, `arm_id`, `delivery_id`) |
| `ad_limits.sqlite` / `ad_limits` | 792 | `limit_id TEXT`, `scope_id TEXT`, `ad_id TEXT`, `max_spend_usd REAL`, `remaining_capacity INTEGER`, `effective_on TEXT`, `reported_on TEXT`, `reason TEXT` | `limit_id` |
| `ads.sqlite` / `ads` | 221 | `ad_id TEXT`, `campaign_id TEXT`, `ad_copy TEXT`, `cta TEXT`, `media_path TEXT`, `ad_source TEXT`, `brand TEXT` | `ad_id` |
| `case_scopes.sqlite` / `case_scopes` | 1,239 | `scope_id TEXT`, `case_id TEXT`, `country TEXT`, `region TEXT`, `audience TEXT`, `platform TEXT`, `channel TEXT`, `device TEXT`, `os TEXT`, `language TEXT`, `age_band TEXT`, `eligible INTEGER`, `max_spend_usd REAL` | `scope_id` |
| `delivery_report.sqlite` / `delivery_report` | 2,155 | `delivery_id TEXT`, `scope_id TEXT`, `delivery_date TEXT`, `impressions INTEGER`, `clicks INTEGER`, `interactions INTEGER`, `video_starts INTEGER`, `spend_usd REAL`, `ad_id TEXT` | `delivery_id` |
| `outcome_reports.sqlite` / `outcome_reports` | 4,571 | `report_id TEXT`, `delivery_id TEXT`, `event TEXT`, `stage TEXT`, `count INTEGER`, `reported_on TEXT`, `settles_on TEXT`, `measurement_definition TEXT` | `report_id` |
| `secondary_reports.sqlite` / `secondary_reports` | 2,193 | `report_id TEXT`, `delivery_id TEXT`, `metric TEXT`, `numerator INTEGER`, `denominator INTEGER`, `window_days INTEGER`, `reported_on TEXT`, `settles_on TEXT` | `report_id` |
| `video_segment_metrics.sqlite` / `video_segment_metrics` | 594 | `segment_report_id TEXT`, `delivery_id TEXT`, `segment_start_ms INTEGER`, `segment_end_ms INTEGER`, `playbacks_at_start INTEGER`, `playbacks_at_end INTEGER`, `cta_clicks INTEGER`, `reported_on TEXT` | `segment_report_id` |

No column had an undeclared/empty SQLite type in these tables. No U+FFFD replacement characters were found in the inspected database text fields.

### Documented and observed relationships

These are supported by the problem statement's join instructions and identifier matches; they are not enforced foreign keys:

1. Request `case_id` → `case_scopes.case_id`; request `campaign_id` → campaign brief ID and `ads.campaign_id`.
2. `case_scopes.scope_id` → `delivery_report.scope_id`; scope eligibility and spend limits constrain candidate allocations.
3. `delivery_report.ad_id` → `ads.ad_id`, and `delivery_report.delivery_id` → each report's `delivery_id`.
4. `ab_tests` maps a `comparison_id` and `arm_id` to one or more delivery IDs. Join those deliveries back to delivery and outcome/secondary reports for arm-level findings.
5. `ad_limits` records carry both `scope_id` and `ad_id`, as well as effective and reported dates; they are an additional placement/ad constraint, not a campaign-wide budget.
6. `video_segment_metrics` is keyed by delivery and segment time bounds; its timestamps refer to the original linked video.

Observed distinct-key coverage:

- All 500 scored request IDs and all 37 sample request IDs occur in scope data; there are 538 distinct `case_id` values in that database.
- 1,236 distinct scope IDs occur in delivery data; **3 scope records have no historical delivery**. That is not by itself proof of a defect: they may represent eligible prospective placements.
- All 221 distinct catalog ad IDs occur in deliveries; all 2,155 distinct delivery IDs occur in outcome reports.
- Secondary reports reference 2,096 distinct delivery IDs; video metrics reference 270; A/B rows reference 210. Each referenced delivery key matched the delivery table.
- The distinct scope and ad IDs in ad-limit records matched the corresponding scope and ad catalogs.

The above checks establish identifier coverage only. They do not establish that reports are settled, eligible for a particular request, comparable, or within that request's `as_of` cutoff.

## Campaign briefs and creative inventory

All 30 briefs were read. They define brand/campaign goal and target, qualifying event, primary metric, total budget, a testing allowance, and a decision deadline. The 30 campaign IDs in the ad catalog match the 30 brief IDs. Request-level metric rules and budgets are separate inputs and must remain authoritative for each case rather than being replaced by campaign-wide values.

| Campaign | Client | Brief primary goal (short form) | Total budget / testing allowance |
|---|---|---|---:|
| `campaign_01` | IKEA | Cost per eligible confirmed kit request | $600 / $300 |
| `campaign_02` | Target | Net fulfilled featured Apple units | $650 / $320 |
| `campaign_03` | Starbucks | Cost per first fulfilled attributed app order | $580 / $280 |
| `campaign_04` | Cadbury | Cost per confirmed free-gift claim | $640 / $320 |
| `campaign_05` | Postman | Cost per unique confirmed guide download | $560 / $280 |
| `campaign_06` | AT&T | Cost per household with four active lines | $700 / $350 |
| `campaign_07` | DailyObjects | Cost per retained eligible case order | $460 / $230 |
| `campaign_08` | Apple | Cost per completed eligible trade-in estimate | $780 / $390 |
| `campaign_09` | Samsung | Cost per retained Fold8 switcher order | $620 / $310 |
| `campaign_10` | NVIDIA | Cost per unique confirmed guide download | $800 / $400 |
| `campaign_11` | Barnes & Noble | Net contribution after returns and ad spend | $440 / $220 |
| `campaign_12` | Ramp | Cost per attended qualified demo | $770 / $380 |
| `campaign_13` | Fanout | Cost per first confirmed cross-post | $560 / $280 |
| `campaign_14` | DraftKings | Cost per eligible first app open | $600 / $300 |
| `campaign_15` | Red Bull | Cost per verified multipack order | $720 / $360 |
| `campaign_16` | Amul | Cost per verified in-store purchase | $450 / $220 |
| `campaign_17` | Renault | Cost per attended eligible test drive | $810 / $420 |
| `campaign_18` | Amazon | Cost per fulfilled first grocery order | $640 / $320 |
| `campaign_19` | Flipkart | Cost per completed first app order | $670 / $330 |
| `campaign_20` | Nike | Cost per retained Air Monarch IV order | $540 / $270 |
| `campaign_21` | PUMA | Cost per fulfilled first app order | $740 / $370 |
| `campaign_22` | CHAGEE | Cost per fulfilled featured-drink order | $480 / $240 |
| `campaign_23` | Stripe | Cost per completed test checkout | $620 / $310 |
| `campaign_24` | Lovable | Cost per verified first published project | $600 / $300 |
| `campaign_25` | JBL | Cost per retained Soundgear Clips order | $570 / $280 |
| `campaign_26` | Bose | Net contribution after returns and ad spend | $690 / $340 |
| `campaign_27` | Hershey's | Cost per retained Creme Bar order | $620 / $310 |
| `campaign_28` | LinkedIn | Cost per verified first campaign published | $510 / $250 |
| `campaign_29` | Cursor | Cost per first verified agent-change review | $660 / $330 |
| `campaign_30` | GitHub | Cost per first verified completed workflow | $530 / $260 |

The brief deadlines range from 48 hours to four days (or a shorter promotion/stock/fulfillment deadline); each brief has its own condition. Some campaigns have multi-step attribution, returns, fulfillment, or verification windows. Do not equate `reported_on` with a settled qualifying outcome: check `settles_on`, the measurement definition, and the applicable cohort before treating a metric as confirmed.

### Verified worked-sample settlement inconsistency

For `case_01` (`as_of=2026-06-05`), `delivery_01` has `outcome-report_02` reported on 2026-05-29 with `settles_on=NULL`, and `secondary-report_01` reported on 2026-06-03 with `settles_on=NULL`. However, `sample_output.csv` marks the corresponding `ad_13` / `scope_110` primary cost and secondary rate as `confirmed`. This conflicts with `dataset/output_json.md` ("confirmed" means settled by the cutoff) and the request to keep publication and settlement dates distinct. No documented rule permits treating a missing settlement date as settled; the conservative implementation therefore reports these values as pending until the challenge owner clarifies the sample.

### Verified integration blockers from sample validation

The deterministic pipeline was run only on the 37 rows in `sample_marketing_requests.csv`, writing its output to a temporary directory. It generated 37 rows and passed its internal evaluator (37/37), but a semantic field-by-field comparison with `sample_output.csv` still finds differences in all 37 cases: `allocations_json` (35), `unallocated_budget_usd` (36), `decision_metrics_json` (37), `creative_recommendations_json` (7), `comparisons_json` (7), `evidence_refs_json` (37), and `rationale` (37). The internal evaluator verifies consistency with current evidence and implementation; its pass does not imply agreement with the worked plans.

The metric mismatch is specifically a settlement-status conflict, not a missing or misjoined placement: both outputs contain 270 matching ad/scope metric entries. The worked plans mark all 270 primary metrics confirmed, while the implementation marks them pending because their outcome reports lack an eligible `settles_on` date. The sample marks 206 secondary metrics confirmed where the implementation keeps them pending; the other 64 secondary metrics are pending in both. The JSON guide defines `confirmed` as settled by the cutoff, and no rule equates `reported_on` with `settles_on`. The `case_01` records described above are a concrete instance. Do not change this conservative rule without clarification.

The challenge statement requires recommendations for which ads to fund, where to run them, and how to split budget. The allocator now generates proposals when none are supplied: it ranks placements that pass confirmed primary/secondary constraints by the request objective, uses scope/ad IDs for stable ties, and caps proposed spend at the request budget and recorded scope/ad limits. Explicit caller proposal order remains unchanged. This is a deterministic implementation policy, not a split formula stated by the specification; the worked examples do not validate it while their reports with `settles_on=NULL` are treated as confirmed. A positive finite fulfillment capacity still blocks automatic funding unless an independent unit plan is available, because no spend-to-outcome conversion is documented.

Two bounded evidence gaps were corrected after inspecting the affected samples. Peer deliveries are now retrieved by catalog peer-ad IDs into a separate `peer_deliveries` collection, filtered by delivery/report cutoff, and excluded from client placement metrics; `case_33` now cites `ad_91`, `scope_273`, `delivery_736`, and the unsettled outcome report `outcome-report_1074`. The peer scope uses language `en`, unlike the client scope's `en-IN`, and its outcome is unsettled as of the cutoff, so its performance is not treated as a confirmed like-for-like benchmark. For `case_34`, the generated video recommendation now cites opening segments `video-segment_443` and `_444` plus the selected segment `_473`; the observed CTA rates are 0.71 and 5.28 per 100 playbacks at segment start. This is segment-engagement evidence only; no visual scene claim is made. The output validator now accepts the optional creative `reason` and `source_id` keys present in worked examples and checks that a supplied source ID is valid and cited.

Remaining sample differences have verified causes:

- In the latest sample run, every allocation-eligible historical metric remained pending or unavailable under the published settlement definition, so automatic proposal ranking funded none of the 37 cases. The 35 worked rows with allocations differ, and unallocated budget values differ in 36 cases. Many worked amounts equal their recorded spend caps, but those examples do not resolve the settlement conflict, explain all ranking/order choices, or define how finite fulfillment capacity maps to dollars.
- The 7 creative and 7 comparison differences are `case_01`, `case_30`, `case_32`, `case_33`, `case_34`, `case_636`, and `case_637`. Completed comparisons in `case_01` and `case_32` depend on outcomes treated as confirmed by the samples despite null settlement dates. Several requested future tests depend on an allocated/client-funded placement or a creative detail that the current deterministic layer does not establish. No copy, image, or video content was invented.
- Evidence-reference differences remain in all 37 rows. In `case_02`, `case_15`, and `case_29`, the worked plans cite `delivery_20`, `delivery_249`, and `delivery_481` respectively to explain excluded-scope history; the current evidence-reference builder only cites records it uses for eligible placement metrics. Peer and segment references noted above are now preserved, but other sample citations and rationale remain request-specific.
- Rationale differs in all 37 rows because the current deterministic layer does not reproduce the worked plans' request-specific budget decisions and explanations.

The current implementation uses an automatic, objective-ranked, cap-bounded proposal policy, but sample agreement is still blocked by the settlement conflict and request-specific output differences. Latest focused and full validation results are recorded in the append-only `log.txt`. No scored requests were processed; root `output.csv` remains absent. Submission readiness is blocked until settlement semantics and the remaining sample discrepancies are resolved.

The `ads` catalog has 207 `campaign` ads and 14 `peer` ads across 40 brands. The media directory has 88 assets (60 `.jpg`, 28 `.mp4`) in 39 folders. The catalog's 240 newline-separated media path entries all resolve to files. Some ads point to multiple images; do not pass the newline-delimited string to a single-file viewer. Assets were inventoried by path/type and were not visually interpreted in this audit.

## Agent, evaluator, and submission requirements

### Agent tools and evidence behavior

The challenge requires an agent that can:

- retrieve the correct campaign brief;
- query delivery and outcome performance, secondary guardrails, and client/peer scope dimensions;
- inspect relevant ad copy, CTA, images, videos, and video-segment measurements; and
- retrieve completed A/B designs/results or propose a clearly specified next test.

No exact tool names, argument schemas, agent framework, HTTP interface, or model provider are mandated. The plan must use the request's `as_of`, cite source IDs, check eligible scopes/audiences/markets/channels, optimize the requested primary metric, respect the secondary metric operator/limit, and account for remaining budget and ad/scope caps. Comparisons should only attribute a creative effect when the test isolates that change; tests are future proposals and cannot be treated as evidence for today's allocation.

### Evaluator

Run an evaluator for the scored set and include one verdict per scored `case_id` in `evaluation/evaluation.md` inside `code.zip`. Review:

- evidence provenance, correct scope, and cutoff/settlement eligibility;
- arithmetic, denominators, event definitions, arm pooling, creative claims, and test cost/timing;
- request goal, secondary constraint, eligible placement/ad limits, and budget reconciliation.

The sample requests/output are development examples, not proof of correct behavior for the other requests. `code/evaluation/evaluation.md` and `code/evaluation/usage_report.md` are currently empty.

### Output and package constraints

- Generate root `output.csv` by running the solution; do not hand-edit rows. Require exactly one record per scored request and the exact header above.
- Each `_json` cell is a JSON array of objects; use `[]` for no entries. Keep pending/undefined numeric values as JSON `null` and measured zero as `0`.
- Include decision metrics/statuses, citations, and request-specific forecasts/uncertainty/test-feasibility fields when called for.
- `code.zip` must contain runnable code, prompts/tools, dependency/configuration declarations, a solution README and run instructions, scored traces, `evaluation/evaluation.md`, and `evaluation/usage_report.md`. Exclude supplied dataset and local credentials/config.
- The usage report must describe the full run that generated the submitted CSV: provider/model, model call count, input/output/total tokens, per-request averages, and estimated costs (per-model and overall when applicable).
- `chat_transcript.zip` contains `log.txt` and `agent-trace.zip` at its root. Keep the transcript append-only and inspect/redact traces for secrets before packaging.
- `SUBMISSION.md` requires checking archives and output structure. The challenge page offers manual upload as well as optional MCP-assisted upload.

No code ZIP, root output, agent traces, or complete evaluation reports have been prepared yet; this is expected before implementation and a scored run.

## Proposed modular architecture

This is a proposal only; no modules were populated in this audit.

1. **`data/request_loader.py` / `data/database.py`:** Parse requests and briefs; open each SQLite database read-only; expose typed, parameterized queries with explicit key joins.
2. **`data/evidence_retriever.py`:** Build per-case evidence from `case_id`, `campaign_id`, and scope; filter by `as_of`, `reported_on`, and settlement state; retain source IDs and all eligibility/dimension data.
3. **`agent/tools.py`:** Provide bounded brief lookup, performance retrieval, creative inspection, and comparison lookup tools. Keep returned records source-attributed and scoped to the current case.
4. **`analysis/metrics.py` / A/B and creative analyzers:** Calculate primary/secondary values from eligible report rows and correct denominators; preserve pending/unavailable/partial states; consolidate completed arms only when evidence permits; inspect creative assets only when a specific recommendation depends on them.
5. **`decision/constraints.py` / `budget_allocator.py`:** Apply request budget, scope eligibility/cap, ad limits, objective, secondary metric and any request-specific test cost/timing. Leave unsupported spend unallocated.
6. **`agent/agent.py` / `agent/prompts.py`:** Convert cited evidence and deterministic constraints into a structured plan. Validate the structure before serialization; keep any model use behind an explicitly selected/configured provider.
7. **`validation/output_validator.py` / `validator.py`:** Enforce exact header, row/case coverage, JSON shapes, numeric/status rules, source references, and budget reconciliation.
8. **`evaluation/`:** Run the evaluator against the requested set, emit one explainable verdict per scored case, and record actual model usage/cost from the same run.
9. **`main.py`:** Orchestrate reproducible input loading, analysis, plan generation, validation, and writing `output.csv` at repository root; provide the documented local entry point.

## Recommended implementation sequence

1. Confirm the runtime/model/API choice, credential handling, and cost envelope; add a dependency manifest and solution README only after the choice is made.
2. Implement read-only data access and explicit, tested joins; establish as-of/settlement and eligibility filtering before any model call.
3. Implement deterministic metric calculations, secondary-limit evaluation, comparison-arm aggregation, and scope/ad budget constraints.
4. Implement creative inspection utilities for the supplied stills/videos and multi-path image entries; add timestamped evidence only when it changes the decision.
5. Define typed structured output and deterministic validation; test against the 37 worked sample pairs without changing either supplied CSV.
6. Add the campaign agent and bounded tools; require source references and leave allocation unspent when evidence does not justify spending.
7. Run focused evaluator checks on samples and edge cases, then run the scored set only after explicit readiness; collect traces and token/cost data from that run.
8. Verify `output.csv`, all 500 verdicts, reports, trace redactions, and both ZIP contents before submission.

## Risks and questions to resolve before implementation

1. **Model/API is unspecified.** Installed `google-genai` does not mean Gemini is intended or configured. Confirm provider/model and budget/call limits before adding dependencies or making network calls. Clarify whether “API” means a model API or a required HTTP service; docs currently show `python3 code/main.py`.
2. **Join integrity is application-enforced.** There are no declared foreign keys. Use only the documented IDs above, retain report/source IDs, and validate joins and aggregation to avoid double counting.
3. **Cutoff and settlement are not interchangeable.** Reports contain publication and settlement dates, while requests have their own cutoff/deadline. Pending outcomes and incomplete secondary windows must not be presented as confirmed.
4. **Request and brief constraints differ.** The CSV gives case-specific budget, primary objective/event, and secondary limit; briefs provide campaign-level goals, testing allowance, and deadline. Avoid silently substituting one for another.
5. **Scope and ad limits are time-aware.** Scope eligibility/caps and ad-specific limits should be checked for the request and effective/reported date. Three scope IDs lack historical deliveries; treat them as prospective/no-history evidence, not automatically invalid.
6. **Creative path cardinality matters.** Six ad records contain multiple newline-delimited media paths; viewers must split and validate every referenced asset. File inventory alone does not establish creative meaning.
7. **Evaluation and usage report require a scored run.** Both placeholders are empty; exact verdicts and model usage/cost cannot be completed before an actual run.
8. **Transcript claims need runtime metadata.** Preserve existing log entries and identify unavailable model/session fields rather than guessing; review exported traces for sensitive tool output before packaging.

## Verified scored run follow-up

The final pipeline was run against all 500 rows in `dataset/marketing_requests.csv`. It generated the root `output.csv` and one deterministic plan trace per request under `code/evaluation/scored_agent_traces_final/`. The structural and independent source-record evaluator reported 500 passed and 0 failed. The output contains zero allocations; every request budget remains unallocated because no placement passed the settlement and safety gates. A repeated run produced byte-identical CSV and traces. Independent checks confirmed the exact eight-column header, all 500 case IDs in request order with no duplicates, valid JSON arrays of objects, budget reconciliation, and UTF-8/LF output. This internal evaluator is not the official HackerRank evaluator.

The full test suite completed with 116 unittest passes and 116 pytest passes plus 20 subtests; pytest emitted one third-party AnyIO deprecation warning. Python compilation passed. The implementation uses no model provider or external model API: model calls are 0, token counts are not applicable, and model/API cost is $0.00; local compute cost was not measured.

This run does not resolve the worked-sample blockers. The 37 sample outputs still differ in allocations (35 cases), unallocated budget (36), decision metrics (37), creative recommendations (7), comparisons (7), evidence references (37), and rationale (37). The settlement conflict and unspecified allocation ranking/split policy remain unresolved, so the generated output and archives must not be represented as submission-ready.

## Follow-up, 2026-12-27

This audit is historical. The settlement conflict and allocation differences it describes are resolved. See `IMPLEMENTATION_REPORT.md` and `SETTLEMENT_SEMANTICS.md`.
