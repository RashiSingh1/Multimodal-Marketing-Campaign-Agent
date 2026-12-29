# Improvement plan: 2026-12-28

Written from an audit of the submitted ZIP and project before any code changed.
The submission scored 62.2 of 100.

## Existing architecture

```text
main.py: run_pipeline
  data/request_loader.py    load_marketing_requests, load_campaign_brief
  agent/agent.py            CampaignAgent.plan_request (fixed order of steps)
    agent/tools.py          CampaignAgentTools: brief, case evidence, metrics, creative records
    analysis/creative_analyzer.py, model_router.py   optional Gemini calls on assets
    decision/budget_allocator.py  allocate_budget
      analysis/metrics.py         calculate_metrics
      decision/constraints.py     assess_placement_constraints
        analysis/creative_clearance.py  signed creative conditions
        analysis/creative_policy.py     storefront address rule
    decision/recommendations.py   build_recommendation_layer
  evaluation/evaluator.py   validation/output_validator.py + evaluation/independent_audit.py
  output.csv, traces, usage report
```

## Data

| Database | Table | Key columns |
| --- | --- | --- |
| `case_scopes` | `case_scopes` | `scope_id`, `case_id`, `region`, `eligible`, `max_spend_usd` |
| `ad_limits` | `ad_limits` | `limit_id`, `scope_id`, `ad_id`, `max_spend_usd`, `remaining_capacity`, `effective_on`, `reported_on`, `reason` |
| `ads` | `ads` | `ad_id`, `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source`, `brand` |
| `delivery_report` | `delivery_report` | `delivery_id`, `scope_id`, `ad_id`, `delivery_date`, `spend_usd` |
| `outcome_reports` | `outcome_reports` | `report_id`, `delivery_id`, `event`, `stage`, `count`, `reported_on`, `settles_on` |
| `secondary_reports` | `secondary_reports` | `report_id`, `delivery_id`, `metric`, `numerator`, `denominator`, `reported_on`, `settles_on` |
| `ab_tests` | `ab_tests` | `comparison_id`, `arm_id`, `delivery_id`, `changed_element`, `held_fixed` |
| `video_segment_metrics` | `video_segment_metrics` | `segment_report_id`, `delivery_id`, start and end times |

There is no approval table. Signed approvals are the text of `ad_limits.reason`,
with `effective_on` and `reported_on` as their validity dates. There is no
signature or expiry column. A later record replaces an earlier one.

## What works

Metrics, settlement, caps, blocks, reservations, and fixed options. All 37 worked
samples match. Tests, traces, and the CSV contract are in place.

## Defects

| # | Feedback | Cause in the code |
| --- | --- | --- |
| 1 | Model has no shown role | `plan_request` runs every step itself. The scored run made 0 model calls |
| 2 | Fixed sequence | Same. No model ever chooses a tool |
| 3 | Prompts do not cover evidence or planning | `agent/prompts.py` has only two asset prompts |
| 4 | Asset-specific observations, phrase matching | `creative_policy._VERIFIED_ASSET_ANNOTATIONS`, `creative_clearance._HANDOFF` and `_SIGNOFF_PEER` |
| 5, 6 | Validation passes an unallocated plan | `independent_audit.py` checks what is funded. Nothing checks what should have been |
| 7 | Approval is not a hard constraint | It is one reason among many, and placements record no approval status |
| 8 | Signed approvals withheld | `assess_creative_clearance` asks for a second human sign-off on top of the client's signed note. 38 cases were left unfunded |
| 9, 10 | Thin evidence in the CSV | `decision/recommendations.py` cites IDs without counts, report dates, settlement, or approval terms |

Defect 8 was a design error. The signed note **is** the approval. What remains is a
question of fact: does the served creative match the signed terms?

## Changes, in order

| Step | Files | Tests |
| --- | --- | --- |
| 1. Approval gate | `analysis/creative_clearance.py`, `decision/constraints.py`, `evaluation/independent_audit.py` | `tests/test_approval_gate.py` |
| 2. Funding-quality audit from raw SQL | `evaluation/funding_audit.py` (new), `run_all.py` | `tests/test_funding_audit.py`: the six cases in the task, plus agreement with the 37 worked plans |
| 3. Model-driven evidence agent | `agent/evidence_agent.py` (new), `agent/prompts.py`, `agent/agent.py`, `main.py` | `tests/test_evidence_agent.py` with a scripted client |
| 4. Asset interpretation | `analysis/creative_policy.py`, evidence agent `inspect_creative` tool | Same, plus the unavailable path |
| 5. CSV evidence | `decision/recommendations.py`, `decision/evidence_notes.py` (new) | `tests/test_csv_evidence.py` |
| 6. Human review list | `decision/review.py` (new), traces | `tests/test_csv_evidence.py`, `tests/test_evidence_agent.py` |
| 7. Baseline comparison | `evaluation/baseline.py` (new) | Runs on 500 requests and 37 worked samples |
| 8. Full run, reports, ZIP | `run_all.py` | `check_agent.py` |

## Status

All eight steps are implemented and tested. What remains is a real Gemini run of
`code/investigate.py` on the owner's computer. Results are in
[`code/IMPLEMENTATION_REPORT.md`](./code/IMPLEMENTATION_REPORT.md).

## Limits known in advance

- This workspace cannot reach Google, so model steps can only be tested with a
  scripted client here. The live run has to happen on the owner's computer.
- The 500 scored requests have no published answers. Only the 37 samples do.
