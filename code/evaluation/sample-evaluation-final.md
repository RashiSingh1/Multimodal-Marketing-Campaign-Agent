# Evaluation

- Cases: 37
- Passed: 37
- Failed: 0
- Cases with allocations: 35
- Total allocated budget: $4407.0
- Run status: PASS

## Scope and known limitations

This is the repository's internal evaluator, not the official HackerRank evaluator.
Each row is checked both by the structural/planner validator and by an independent pass that derives settlement, metrics, thresholds, reservation values, budget limits, test costs, and citations from dated source records.
The independent pass does not call the planner's metric or constraint calculations. It is still software authored for this submission and is not an official score or a substitute for human review.

## case_01: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-06-05; 2 scopes (2 eligible), 4 client deliveries, and 9 campaign ads available.
- Metric review: 4 placement rows checked from source records; primary statuses confirmed=4; secondary statuses confirmed=3, pending=1.
- Placement metric details: ad_13/scope_110: primary 6.0 USD (confirmed), secondary 12.0% (confirmed; limit <=10.0; meets_limit=False); ad_12/scope_110: primary 9.0 USD (confirmed), secondary 4.0% (confirmed; limit <=10.0; meets_limit=True); ad_13/scope_29: primary 6.0 USD (confirmed), secondary 3.33% (confirmed; limit <=10.0; meets_limit=True); ad_12/scope_29: primary 10.0 USD (confirmed), secondary None% (pending; limit <=10.0; meets_limit=None)
- Decision and budget: 2 funded placements; $165.0 allocated + $15.00 unallocated against $180.0 budget.
- Recommendations and provenance: 1 creative recommendations, 2 comparisons, and 23 cited source IDs (ab-test_01, ad-limit_01, ad_12, ad_13, arm_01, arm_02, case_01, delivery_01, and 15 more)
- Funded placements: ad_13/scope_29 $110.0, ad_12/scope_110 $55.0.

Verdict reason: All structural and independent source-record checks passed.

## case_02: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-01-17; 4 scopes (2 eligible), 20 client deliveries, and 9 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_01/scope_40: primary 4.77 USD (confirmed), secondary 7.14% (confirmed; limit <=8.0; meets_limit=True); ad_03/scope_40: primary 5.8 USD (confirmed), secondary 9.09% (confirmed; limit <=8.0; meets_limit=False); ad_02/scope_40: primary 5.12 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None); ad_05/scope_40: primary 3.6 USD (confirmed), secondary 20.0% (confirmed; limit <=8.0; meets_limit=False); ad_04/scope_40: primary 3.95 USD (confirmed), secondary 5.0% (confirmed; limit <=8.0; meets_limit=True); ad_03/scope_54: primary 5.0 USD (confirmed), secondary 7.14% (confirmed; limit <=8.0; meets_limit=True); ad_02/scope_54: primary 3.24 USD (confirmed), secondary 19.23% (confirmed; limit <=8.0; meets_limit=False); ad_05/scope_54: primary 2.74 USD (confirmed), secondary 5.0% (confirmed; limit <=8.0; meets_limit=True); ad_04/scope_54: primary 5.12 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None); ad_01/scope_54: primary 9.88 USD (confirmed), secondary 11.11% (confirmed; limit <=8.0; meets_limit=False)
- Decision and budget: 2 funded placements; $154.0 allocated + $17.00 unallocated against $171.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_01, ad_02, ad_03, ad_04, ad_05, case_02, delivery_05, delivery_06, and 30 more)
- Funded placements: ad_05/scope_54 $77.0, ad_04/scope_40 $77.0.

Verdict reason: All structural and independent source-record checks passed.

## case_03: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-12-11; 4 scopes (2 eligible), 20 client deliveries, and 7 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_08/scope_115: primary 17 count (confirmed), secondary 19.05% (confirmed; limit <=6.0; meets_limit=False); ad_06/scope_115: primary 14 count (confirmed), secondary 6.67% (confirmed; limit <=6.0; meets_limit=False); ad_09/scope_115: primary 8 count (confirmed), secondary 11.11% (confirmed; limit <=6.0; meets_limit=False); ad_07/scope_115: primary 6 count (confirmed), secondary 14.29% (confirmed; limit <=6.0; meets_limit=False); ad_11/scope_115: primary 11 count (confirmed), secondary None% (pending; limit <=6.0; meets_limit=None); ad_07/scope_76: primary 5 count (confirmed), secondary 16.67% (confirmed; limit <=6.0; meets_limit=False); ad_06/scope_76: primary 15 count (confirmed), secondary 4.17% (confirmed; limit <=6.0; meets_limit=True); ad_09/scope_76: primary 9 count (confirmed), secondary 10.0% (confirmed; limit <=6.0; meets_limit=False); ad_08/scope_76: primary 19 count (confirmed), secondary 17.39% (confirmed; limit <=6.0; meets_limit=False); ad_11/scope_76: primary 13 count (confirmed), secondary None% (pending; limit <=6.0; meets_limit=None)
- Decision and budget: 1 funded placements; $73.0 allocated + $112.00 unallocated against $185.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_06, ad_07, ad_08, ad_09, ad_11, case_03, delivery_25, delivery_26, and 30 more)
- Funded placements: ad_06/scope_76 $73.0.

Verdict reason: All structural and independent source-record checks passed.

## case_04: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-05-26; 4 scopes (2 eligible), 20 client deliveries, and 9 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_12/scope_103: primary 4.29 USD (confirmed), secondary 2.5% (confirmed; limit <=14.0; meets_limit=True); ad_15/scope_103: primary 6.5 USD (confirmed), secondary None% (pending; limit <=14.0; meets_limit=None); ad_14/scope_103: primary 10.29 USD (confirmed), secondary 2.78% (confirmed; limit <=14.0; meets_limit=True); ad_13/scope_103: primary 4.44 USD (confirmed), secondary 17.24% (confirmed; limit <=14.0; meets_limit=False); ad_16/scope_103: primary 5.0 USD (confirmed), secondary 2.13% (confirmed; limit <=14.0; meets_limit=True); ad_14/scope_69: primary 3.37 USD (confirmed), secondary 18.42% (confirmed; limit <=14.0; meets_limit=False); ad_16/scope_69: primary 3.94 USD (confirmed), secondary 3.33% (confirmed; limit <=14.0; meets_limit=True); ad_15/scope_69: primary 5.85 USD (confirmed), secondary None% (pending; limit <=14.0; meets_limit=None); ad_13/scope_69: primary 6.2 USD (confirmed), secondary 2.56% (confirmed; limit <=14.0; meets_limit=True); ad_12/scope_69: primary 11.33 USD (confirmed), secondary 2.56% (confirmed; limit <=14.0; meets_limit=True)
- Decision and budget: 1 funded placements; $81.0 allocated + $84.00 unallocated against $165.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_12, ad_13, ad_14, ad_15, ad_16, case_04, delivery_45, delivery_46, and 30 more)
- Funded placements: ad_16/scope_69 $81.0.

Verdict reason: All structural and independent source-record checks passed.

## case_05: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-12-07; 4 scopes (2 eligible), 20 client deliveries, and 8 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_18/scope_117: primary 4.0 USD (confirmed), secondary 5.56% (confirmed; limit <=11.0; meets_limit=True); ad_23/scope_117: primary 2.58 USD (confirmed), secondary 18.75% (confirmed; limit <=11.0; meets_limit=False); ad_21/scope_117: primary 2.41 USD (confirmed), secondary 4.35% (confirmed; limit <=11.0; meets_limit=True); ad_22/scope_117: primary 4.46 USD (confirmed), secondary 7.14% (confirmed; limit <=11.0; meets_limit=True); ad_19/scope_117: primary 3.0 USD (confirmed), secondary None% (pending; limit <=11.0; meets_limit=None); ad_22/scope_88: primary 3.79 USD (confirmed), secondary None% (pending; limit <=11.0; meets_limit=None); ad_21/scope_88: primary 4.0 USD (confirmed), secondary 6.67% (confirmed; limit <=11.0; meets_limit=True); ad_19/scope_88: primary 3.04 USD (confirmed), secondary 20.0% (confirmed; limit <=11.0; meets_limit=False); ad_23/scope_88: primary 3.5 USD (confirmed), secondary 4.35% (confirmed; limit <=11.0; meets_limit=True); ad_18/scope_88: primary 4.18 USD (confirmed), secondary 5.56% (confirmed; limit <=11.0; meets_limit=True)
- Decision and budget: 2 funded placements; $161.0 allocated + $21.00 unallocated against $182.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_18, ad_19, ad_21, ad_22, ad_23, case_05, delivery_65, delivery_66, and 30 more)
- Funded placements: ad_21/scope_117 $87.0, ad_23/scope_88 $74.0.

Verdict reason: All structural and independent source-record checks passed.

## case_06: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-02-04; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_27/scope_02: primary 2.83 USD (confirmed), secondary 5.26% (confirmed; limit <=7.0; meets_limit=True); ad_24/scope_02: primary 2.8 USD (confirmed), secondary 20.0% (confirmed; limit <=7.0; meets_limit=False); ad_25/scope_02: primary 4.5 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None); ad_26/scope_02: primary 5.85 USD (confirmed), secondary 7.14% (confirmed; limit <=7.0; meets_limit=False); ad_24/scope_104: primary 4.73 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None); ad_25/scope_104: primary 5.75 USD (confirmed), secondary 7.69% (confirmed; limit <=7.0; meets_limit=False); ad_26/scope_104: primary 2.6 USD (confirmed), secondary 20.0% (confirmed; limit <=7.0; meets_limit=False); ad_27/scope_104: primary 2.84 USD (confirmed), secondary 5.0% (confirmed; limit <=7.0; meets_limit=True)
- Decision and budget: 2 funded placements; $160.0 allocated + $0.00 unallocated against $160.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_24, ad_25, ad_26, ad_27, case_06, delivery_85, delivery_86, delivery_87, and 23 more)
- Funded placements: ad_27/scope_02 $74.0, ad_27/scope_104 $86.0.

Verdict reason: All structural and independent source-record checks passed.

## case_07: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-03-10; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_29/scope_48: primary 5.21 USD (confirmed), secondary 17.65% (confirmed; limit <=14.0; meets_limit=False); ad_30/scope_48: primary 12.4 USD (confirmed), secondary 16.67% (confirmed; limit <=14.0; meets_limit=False); ad_28/scope_48: primary 5.62 USD (confirmed), secondary 7.14% (confirmed; limit <=14.0; meets_limit=True); ad_31/scope_48: primary 7.0 USD (confirmed), secondary None% (pending; limit <=14.0; meets_limit=None); ad_30/scope_92: primary 9.86 USD (confirmed), secondary 12.5% (confirmed; limit <=14.0; meets_limit=True); ad_28/scope_92: primary 4.71 USD (confirmed), secondary 17.65% (confirmed; limit <=14.0; meets_limit=False); ad_31/scope_92: primary 5.08 USD (confirmed), secondary 7.14% (confirmed; limit <=14.0; meets_limit=True); ad_29/scope_92: primary 9.12 USD (confirmed), secondary None% (pending; limit <=14.0; meets_limit=None)
- Decision and budget: 2 funded placements; $143.0 allocated + $57.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_28, ad_29, ad_30, ad_31, case_07, delivery_101, delivery_102, delivery_103, and 23 more)
- Funded placements: ad_31/scope_92 $65.0, ad_28/scope_48 $78.0.

Verdict reason: All structural and independent source-record checks passed.

## case_08: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-05-07; 4 scopes (2 eligible), 20 client deliveries, and 6 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_32/scope_119: primary 6.42 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_35/scope_119: primary 3.2 USD (confirmed), secondary 20.0% (confirmed; limit <=9.0; meets_limit=False); ad_36/scope_119: primary 3.4 USD (confirmed), secondary 6.25% (confirmed; limit <=9.0; meets_limit=True); ad_33/scope_119: primary 6.1 USD (confirmed), secondary 9.09% (confirmed; limit <=9.0; meets_limit=False); ad_34/scope_119: primary 8.75 USD (confirmed), secondary 11.11% (confirmed; limit <=9.0; meets_limit=False); ad_33/scope_24: primary 8.43 USD (confirmed), secondary 12.5% (confirmed; limit <=9.0; meets_limit=False); ad_35/scope_24: primary 4.67 USD (confirmed), secondary 6.25% (confirmed; limit <=9.0; meets_limit=True); ad_34/scope_24: primary 5.33 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_32/scope_24: primary 7.0 USD (confirmed), secondary 9.09% (confirmed; limit <=9.0; meets_limit=False); ad_36/scope_24: primary 2.5 USD (confirmed), secondary 20.0% (confirmed; limit <=9.0; meets_limit=False)
- Decision and budget: 1 funded placements; $82.0 allocated + $49.00 unallocated against $131.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_32, ad_33, ad_34, ad_35, ad_36, case_08, delivery_117, delivery_118, and 30 more)
- Funded placements: ad_36/scope_119 $82.0.

Verdict reason: All structural and independent source-record checks passed.

## case_09: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-07; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_38/scope_118: primary 3.28 USD (confirmed), secondary 5.26% (confirmed; limit <=12.0; meets_limit=True); ad_40/scope_118: primary 3.85 USD (confirmed), secondary 7.14% (confirmed; limit <=12.0; meets_limit=True); ad_37/scope_118: primary 2.6 USD (confirmed), secondary 20.0% (confirmed; limit <=12.0; meets_limit=False); ad_39/scope_118: primary 3.93 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None); ad_37/scope_90: primary 2.8 USD (confirmed), secondary 20.0% (confirmed; limit <=12.0; meets_limit=False); ad_38/scope_90: primary 4.46 USD (confirmed), secondary 7.14% (confirmed; limit <=12.0; meets_limit=True); ad_40/scope_90: primary 4.29 USD (confirmed), secondary 5.56% (confirmed; limit <=12.0; meets_limit=True); ad_39/scope_90: primary 4.27 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None)
- Decision and budget: 2 funded placements; $164.0 allocated + $36.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_37, ad_38, ad_39, ad_40, case_09, delivery_137, delivery_138, delivery_139, and 23 more)
- Funded placements: ad_38/scope_118 $98.0, ad_40/scope_90 $66.0.

Verdict reason: All structural and independent source-record checks passed.

## case_10: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-03-21; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_45/scope_36: primary 8.56 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None); ad_42/scope_36: primary 8.43 USD (confirmed), secondary 12.5% (confirmed; limit <=8.0; meets_limit=False); ad_43/scope_36: primary 3.65 USD (confirmed), secondary 19.05% (confirmed; limit <=8.0; meets_limit=False); ad_41/scope_36: primary 4.92 USD (confirmed), secondary 7.14% (confirmed; limit <=8.0; meets_limit=True); ad_42/scope_42: primary 3.06 USD (confirmed), secondary 19.05% (confirmed; limit <=8.0; meets_limit=False); ad_45/scope_42: primary 10.33 USD (confirmed), secondary 14.29% (confirmed; limit <=8.0; meets_limit=False); ad_41/scope_42: primary 4.57 USD (confirmed), secondary 6.67% (confirmed; limit <=8.0; meets_limit=True); ad_43/scope_42: primary 7.33 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None)
- Decision and budget: 2 funded placements; $177.0 allocated + $0.00 unallocated against $177.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_41, ad_42, ad_43, ad_45, case_10, delivery_153, delivery_154, delivery_155, and 23 more)
- Funded placements: ad_41/scope_42 $103.0, ad_41/scope_36 $74.0.

Verdict reason: All structural and independent source-record checks passed.

## case_11: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-08-07; 4 scopes (2 eligible), 16 client deliveries, and 6 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_47/scope_17: primary 3.73 USD (confirmed), secondary 93.75% (confirmed; limit >=92.0; meets_limit=True); ad_49/scope_17: primary 6.8 USD (confirmed), secondary 90.91% (confirmed; limit >=92.0; meets_limit=False); ad_46/scope_17: primary 4.31 USD (confirmed), secondary None% (pending; limit >=92.0; meets_limit=None); ad_48/scope_17: primary 4.05 USD (confirmed), secondary 80.0% (confirmed; limit >=92.0; meets_limit=False); ad_48/scope_96: primary 4.62 USD (confirmed), secondary 94.12% (confirmed; limit >=92.0; meets_limit=True); ad_49/scope_96: primary 7.7 USD (confirmed), secondary 90.91% (confirmed; limit >=92.0; meets_limit=False); ad_47/scope_96: primary 4.26 USD (confirmed), secondary 82.61% (confirmed; limit >=92.0; meets_limit=False); ad_46/scope_96: primary 4.36 USD (confirmed), secondary None% (pending; limit >=92.0; meets_limit=None)
- Decision and budget: 2 funded placements; $144.0 allocated + $56.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_46, ad_47, ad_48, ad_49, case_11, delivery_169, delivery_170, delivery_171, and 23 more)
- Funded placements: ad_47/scope_17 $78.0, ad_48/scope_96 $66.0.

Verdict reason: All structural and independent source-record checks passed.

## case_12: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-12-16; 4 scopes (2 eligible), 16 client deliveries, and 5 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_53/scope_101: primary 329.0 USD (confirmed), secondary 6.25% (confirmed; limit <=13.0; meets_limit=True); ad_52/scope_101: primary 266.0 USD (confirmed), secondary None% (pending; limit <=13.0; meets_limit=None); ad_50/scope_101: primary 132.0 USD (confirmed), secondary 11.11% (confirmed; limit <=13.0; meets_limit=True); ad_51/scope_101: primary 392.0 USD (confirmed), secondary 18.18% (confirmed; limit <=13.0; meets_limit=False); ad_51/scope_46: primary 436.0 USD (confirmed), secondary 17.39% (confirmed; limit <=13.0; meets_limit=False); ad_53/scope_46: primary 343.0 USD (confirmed), secondary 5.88% (confirmed; limit <=13.0; meets_limit=True); ad_50/scope_46: primary 150.0 USD (confirmed), secondary 11.11% (confirmed; limit <=13.0; meets_limit=True); ad_52/scope_46: primary 232.0 USD (confirmed), secondary None% (pending; limit <=13.0; meets_limit=None)
- Decision and budget: 2 funded placements; $125.0 allocated + $0.00 unallocated against $125.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_50, ad_51, ad_52, ad_53, case_12, delivery_185, delivery_186, delivery_187, and 23 more)
- Funded placements: ad_53/scope_101 $75.0, ad_53/scope_46 $50.0.

Verdict reason: All structural and independent source-record checks passed.

## case_13: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-01-19; 4 scopes (2 eligible), 16 client deliveries, and 6 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=3, pending=5.
- Placement metric details: ad_57/scope_105: primary 4.69 USD (confirmed), secondary 25.0% (confirmed; limit <=15.0; meets_limit=False); ad_56/scope_105: primary 8.12 USD (confirmed), secondary None% (pending; limit <=15.0; meets_limit=None); ad_55/scope_105: primary 5.92 USD (confirmed), secondary 28.57% (confirmed; limit <=15.0; meets_limit=False); ad_54/scope_105: primary 8.57 USD (confirmed), secondary 25.0% (confirmed; limit <=15.0; meets_limit=False); ad_54/scope_25: primary 5.64 USD (confirmed), secondary None% (pending; limit <=15.0; meets_limit=None); ad_56/scope_25: primary 8.0 USD (confirmed), secondary None% (pending; limit <=15.0; meets_limit=None); ad_57/scope_25: primary 7.86 USD (confirmed), secondary None% (pending; limit <=15.0; meets_limit=None); ad_55/scope_25: primary 6.58 USD (confirmed), secondary None% (pending; limit <=15.0; meets_limit=None)
- Decision and budget: 0 funded placements; $0 allocated + $200.0 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_54, ad_55, ad_56, ad_57, case_13, delivery_201, delivery_202, delivery_203, and 23 more)
- No placement was funded; allocation constraints recorded: secondary_limit_not_met; secondary_not_confirmed.

Verdict reason: All structural and independent source-record checks passed.

## case_14: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-04-01; 4 scopes (2 eligible), 20 client deliveries, and 7 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_62/scope_14: primary 6.11 USD (confirmed), secondary 90.0% (confirmed; limit >=89.0; meets_limit=True); ad_59/scope_14: primary 4.25 USD (confirmed), secondary None% (pending; limit >=89.0; meets_limit=None); ad_61/scope_14: primary 7.71 USD (confirmed), secondary 87.5% (confirmed; limit >=89.0; meets_limit=False); ad_58/scope_14: primary 2.89 USD (confirmed), secondary 82.61% (confirmed; limit >=89.0; meets_limit=False); ad_60/scope_14: primary 4.31 USD (confirmed), secondary 94.12% (confirmed; limit >=89.0; meets_limit=True); ad_59/scope_57: primary 4.29 USD (confirmed), secondary 94.44% (confirmed; limit >=89.0; meets_limit=True); ad_60/scope_57: primary 7.0 USD (confirmed), secondary 91.67% (confirmed; limit >=89.0; meets_limit=True); ad_58/scope_57: primary 3.1 USD (confirmed), secondary 80.0% (confirmed; limit >=89.0; meets_limit=False); ad_62/scope_57: primary 5.64 USD (confirmed), secondary None% (pending; limit >=89.0; meets_limit=None); ad_61/scope_57: primary 8.86 USD (confirmed), secondary 87.5% (confirmed; limit >=89.0; meets_limit=False)
- Decision and budget: 2 funded placements; $157.0 allocated + $3.00 unallocated against $160.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_58, ad_59, ad_60, ad_61, ad_62, case_14, delivery_217, delivery_218, and 30 more)
- Funded placements: ad_59/scope_57 $69.0, ad_60/scope_14 $88.0.

Verdict reason: All structural and independent source-record checks passed.

## case_15: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-09-20; 4 scopes (2 eligible), 16 client deliveries, and 6 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_65/scope_73: primary 3.58 USD (confirmed), secondary 5.0% (confirmed; limit <=5.0; meets_limit=True); ad_64/scope_73: primary 2.57 USD (confirmed), secondary 19.23% (confirmed; limit <=5.0; meets_limit=False); ad_66/scope_73: primary 5.0 USD (confirmed), secondary None% (pending; limit <=5.0; meets_limit=None); ad_63/scope_73: primary 6.17 USD (confirmed), secondary 7.69% (confirmed; limit <=5.0; meets_limit=False); ad_66/scope_99: primary 3.59 USD (confirmed), secondary 18.52% (confirmed; limit <=5.0; meets_limit=False); ad_65/scope_99: primary 4.0 USD (confirmed), secondary None% (pending; limit <=5.0; meets_limit=None); ad_64/scope_99: primary 6.83 USD (confirmed), secondary 7.69% (confirmed; limit <=5.0; meets_limit=False); ad_63/scope_99: primary 3.44 USD (confirmed), secondary 4.0% (confirmed; limit <=5.0; meets_limit=True)
- Decision and budget: 1 funded placements; $70.0 allocated + $101.00 unallocated against $171.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_63, ad_64, ad_65, ad_66, case_15, delivery_237, delivery_238, delivery_239, and 23 more)
- Funded placements: ad_63/scope_99 $70.0.

Verdict reason: All structural and independent source-record checks passed.

## case_16: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-12-17; 4 scopes (2 eligible), 16 client deliveries, and 5 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_67/scope_121: primary 2.95 USD (confirmed), secondary 20.0% (confirmed; limit <=10.0; meets_limit=False); ad_69/scope_121: primary 4.36 USD (confirmed), secondary None% (pending; limit <=10.0; meets_limit=None); ad_68/scope_121: primary 6.33 USD (confirmed), secondary 7.69% (confirmed; limit <=10.0; meets_limit=True); ad_70/scope_121: primary 4.56 USD (confirmed), secondary 5.26% (confirmed; limit <=10.0; meets_limit=True); ad_67/scope_93: primary 4.0 USD (confirmed), secondary None% (pending; limit <=10.0; meets_limit=None); ad_68/scope_93: primary 3.35 USD (confirmed), secondary 20.0% (confirmed; limit <=10.0; meets_limit=False); ad_69/scope_93: primary 3.62 USD (confirmed), secondary 5.88% (confirmed; limit <=10.0; meets_limit=True); ad_70/scope_93: primary 6.64 USD (confirmed), secondary 8.33% (confirmed; limit <=10.0; meets_limit=True)
- Decision and budget: 3 funded placements; $164.0 allocated + $36.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 32 cited source IDs (ad-limit_05, ad_67, ad_68, ad_69, ad_70, case_16, delivery_253, delivery_254, and 24 more)
- Funded placements: ad_69/scope_93 $30.0, ad_70/scope_121 $89.0, ad_70/scope_93 $45.0.

Verdict reason: All structural and independent source-record checks passed.

## case_17: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-05-10; 4 scopes (2 eligible), 16 client deliveries, and 6 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_71/scope_114: primary 3.65 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None); ad_74/scope_114: primary 5.08 USD (confirmed), secondary 7.14% (confirmed; limit <=12.0; meets_limit=True); ad_72/scope_114: primary 3.32 USD (confirmed), secondary 18.52% (confirmed; limit <=12.0; meets_limit=False); ad_73/scope_114: primary 3.11 USD (confirmed), secondary 5.26% (confirmed; limit <=12.0; meets_limit=True); ad_73/scope_63: primary 4.0 USD (confirmed), secondary 7.14% (confirmed; limit <=12.0; meets_limit=True); ad_71/scope_63: primary 3.4 USD (confirmed), secondary 4.76% (confirmed; limit <=12.0; meets_limit=True); ad_74/scope_63: primary 3.94 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None); ad_72/scope_63: primary 3.0 USD (confirmed), secondary 17.86% (confirmed; limit <=12.0; meets_limit=False)
- Decision and budget: 2 funded placements; $128.0 allocated + $0.00 unallocated against $128.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 34 cited source IDs (ad-limit_02, ad-limit_03, ad-limit_04, ad_71, ad_72, ad_73, ad_74, case_17, and 26 more)
- Funded placements: ad_73/scope_114 $69.0, ad_71/scope_63 $59.0.

Verdict reason: All structural and independent source-record checks passed.

## case_18: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-04-13; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_80/scope_12: primary 11.83 USD (confirmed), secondary 14.29% (confirmed; limit <=18.0; meets_limit=True); ad_79/scope_12: primary 5.27 USD (confirmed), secondary 16.67% (confirmed; limit <=18.0; meets_limit=True); ad_76/scope_12: primary 3.85 USD (confirmed), secondary 7.14% (confirmed; limit <=18.0; meets_limit=True); ad_75/scope_12: primary 7.8 USD (confirmed), secondary None% (pending; limit <=18.0; meets_limit=None); ad_79/scope_122: primary 11.0 USD (confirmed), secondary 12.5% (confirmed; limit <=18.0; meets_limit=True); ad_80/scope_122: primary 4.5 USD (confirmed), secondary 20.0% (confirmed; limit <=18.0; meets_limit=False); ad_75/scope_122: primary 5.92 USD (confirmed), secondary 7.69% (confirmed; limit <=18.0; meets_limit=True); ad_76/scope_122: primary 6.7 USD (confirmed), secondary None% (pending; limit <=18.0; meets_limit=None)
- Decision and budget: 2 funded placements; $146.0 allocated + $54.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_75, ad_76, ad_79, ad_80, case_18, delivery_285, delivery_286, delivery_287, and 23 more)
- Funded placements: ad_76/scope_12 $78.0, ad_75/scope_122 $68.0.

Verdict reason: All structural and independent source-record checks passed.

## case_19: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-07-07; 4 scopes (2 eligible), 16 client deliveries, and 7 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_81/scope_28: primary 2.64 USD (confirmed), secondary 18.52% (confirmed; limit <=7.0; meets_limit=False); ad_84/scope_28: primary 3.5 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None); ad_83/scope_28: primary 5.57 USD (confirmed), secondary 6.67% (confirmed; limit <=7.0; meets_limit=True); ad_82/scope_28: primary 3.15 USD (confirmed), secondary 4.76% (confirmed; limit <=7.0; meets_limit=True); ad_83/scope_74: primary 4.87 USD (confirmed), secondary 6.25% (confirmed; limit <=7.0; meets_limit=True); ad_81/scope_74: primary 3.64 USD (confirmed), secondary 18.52% (confirmed; limit <=7.0; meets_limit=False); ad_82/scope_74: primary 3.45 USD (confirmed), secondary 4.76% (confirmed; limit <=7.0; meets_limit=True); ad_84/scope_74: primary 3.18 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None)
- Decision and budget: 1 funded placements; $81.0 allocated + $101.00 unallocated against $182.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_81, ad_82, ad_83, ad_84, case_19, delivery_301, delivery_302, delivery_303, and 23 more)
- Funded placements: ad_82/scope_74 $81.0.

Verdict reason: All structural and independent source-record checks passed.

## case_20: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-27; 4 scopes (2 eligible), 20 client deliveries, and 13 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_90/scope_09: primary 2.95 USD (confirmed), secondary 19.23% (confirmed; limit <=11.0; meets_limit=False); ad_87/scope_09: primary 3.56 USD (confirmed), secondary 5.26% (confirmed; limit <=11.0; meets_limit=True); ad_89/scope_09: primary 4.67 USD (confirmed), secondary 7.69% (confirmed; limit <=11.0; meets_limit=True); ad_86/scope_09: primary 7.78 USD (confirmed), secondary 10.0% (confirmed; limit <=11.0; meets_limit=True); ad_85/scope_09: primary 4.5 USD (confirmed), secondary None% (pending; limit <=11.0; meets_limit=None); ad_90/scope_34: primary 2.7 USD (confirmed), secondary 17.86% (confirmed; limit <=11.0; meets_limit=False); ad_87/scope_34: primary 2.8 USD (confirmed), secondary 4.76% (confirmed; limit <=11.0; meets_limit=True); ad_85/scope_34: primary 3.59 USD (confirmed), secondary None% (pending; limit <=11.0; meets_limit=None); ad_89/scope_34: primary 4.86 USD (confirmed), secondary 6.67% (confirmed; limit <=11.0; meets_limit=True); ad_86/scope_34: primary 5.78 USD (confirmed), secondary 10.0% (confirmed; limit <=11.0; meets_limit=True)
- Decision and budget: 2 funded placements; $168.0 allocated + $23.00 unallocated against $191.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_85, ad_86, ad_87, ad_89, ad_90, case_20, delivery_317, delivery_318, and 30 more)
- Funded placements: ad_87/scope_34 $94.0, ad_87/scope_09 $74.0.

Verdict reason: All structural and independent source-record checks passed.

## case_21: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-09-30; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_93/scope_08: primary 4.21 USD (confirmed), secondary 17.39% (confirmed; limit <=10.0; meets_limit=False); ad_92/scope_08: primary 6.11 USD (confirmed), secondary 10.0% (confirmed; limit <=10.0; meets_limit=True); ad_94/scope_08: primary 4.71 USD (confirmed), secondary 5.56% (confirmed; limit <=10.0; meets_limit=True); ad_96/scope_08: primary 5.92 USD (confirmed), secondary None% (pending; limit <=10.0; meets_limit=None); ad_92/scope_68: primary 3.94 USD (confirmed), secondary 5.88% (confirmed; limit <=10.0; meets_limit=True); ad_96/scope_68: primary 3.33 USD (confirmed), secondary 18.18% (confirmed; limit <=10.0; meets_limit=False); ad_93/scope_68: primary 4.5 USD (confirmed), secondary None% (pending; limit <=10.0; meets_limit=None); ad_94/scope_68: primary 7.27 USD (confirmed), secondary 8.33% (confirmed; limit <=10.0; meets_limit=True)
- Decision and budget: 2 funded placements; $154.0 allocated + $0.00 unallocated against $154.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_92, ad_93, ad_94, ad_96, case_21, delivery_337, delivery_338, delivery_339, and 23 more)
- Funded placements: ad_92/scope_68 $99.0, ad_94/scope_08 $55.0.

Verdict reason: All structural and independent source-record checks passed.

## case_22: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-10-16; 4 scopes (2 eligible), 16 client deliveries, and 5 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_98/scope_109: primary 2.95 USD (confirmed), secondary 18.18% (confirmed; limit <=8.0; meets_limit=False); ad_97/scope_109: primary 4.53 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None); ad_99/scope_109: primary 4.35 USD (confirmed), secondary 2.22% (confirmed; limit <=8.0; meets_limit=True); ad_100/scope_109: primary 4.33 USD (confirmed), secondary 2.56% (confirmed; limit <=8.0; meets_limit=True); ad_100/scope_23: primary 3.45 USD (confirmed), secondary 18.37% (confirmed; limit <=8.0; meets_limit=False); ad_98/scope_23: primary 5.4 USD (confirmed), secondary 1.96% (confirmed; limit <=8.0; meets_limit=True); ad_99/scope_23: primary 3.88 USD (confirmed), secondary 3.12% (confirmed; limit <=8.0; meets_limit=True); ad_97/scope_23: primary 4.33 USD (confirmed), secondary None% (pending; limit <=8.0; meets_limit=None)
- Decision and budget: 2 funded placements; $156.0 allocated + $44.00 unallocated against $200.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_100, ad_97, ad_98, ad_99, case_22, delivery_353, delivery_354, delivery_355, and 23 more)
- Funded placements: ad_99/scope_23 $78.0, ad_100/scope_109 $78.0.

Verdict reason: All structural and independent source-record checks passed.

## case_23: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-07-19; 4 scopes (2 eligible), 20 client deliveries, and 8 campaign ads available.
- Metric review: 10 placement rows checked from source records; primary statuses confirmed=10; secondary statuses confirmed=8, pending=2.
- Placement metric details: ad_102/scope_59: primary 3.0 USD (confirmed), secondary 19.35% (confirmed; limit <=9.0; meets_limit=False); ad_103/scope_59: primary 3.48 USD (confirmed), secondary 4.55% (confirmed; limit <=9.0; meets_limit=True); ad_104/scope_59: primary 3.71 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_106/scope_59: primary 5.4 USD (confirmed), secondary 6.25% (confirmed; limit <=9.0; meets_limit=True); ad_101/scope_59: primary 5.77 USD (confirmed), secondary 7.14% (confirmed; limit <=9.0; meets_limit=True); ad_102/scope_79: primary 3.5 USD (confirmed), secondary 4.35% (confirmed; limit <=9.0; meets_limit=True); ad_101/scope_79: primary 5.33 USD (confirmed), secondary 7.69% (confirmed; limit <=9.0; meets_limit=True); ad_104/scope_79: primary 2.3 USD (confirmed), secondary 17.86% (confirmed; limit <=9.0; meets_limit=False); ad_106/scope_79: primary 2.68 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_103/scope_79: primary 4.94 USD (confirmed), secondary 5.88% (confirmed; limit <=9.0; meets_limit=True)
- Decision and budget: 1 funded placements; $77.0 allocated + $60.00 unallocated against $137.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 38 cited source IDs (ad_101, ad_102, ad_103, ad_104, ad_106, case_23, delivery_369, delivery_370, and 30 more)
- Funded placements: ad_103/scope_59 $77.0.

Verdict reason: All structural and independent source-record checks passed.

## case_24: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-10-08; 4 scopes (2 eligible), 16 client deliveries, and 11 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_112/scope_38: primary 6.31 USD (confirmed), secondary None% (pending; limit <=4.0; meets_limit=None); ad_111/scope_38: primary 6.64 USD (confirmed), secondary 8.33% (confirmed; limit <=4.0; meets_limit=False); ad_108/scope_38: primary 4.21 USD (confirmed), secondary 17.39% (confirmed; limit <=4.0; meets_limit=False); ad_107/scope_38: primary 3.0 USD (confirmed), secondary 0.0% (confirmed; limit <=4.0; meets_limit=True); ad_112/scope_66: primary 6.73 USD (confirmed), secondary 8.33% (confirmed; limit <=4.0; meets_limit=False); ad_108/scope_66: primary 4.82 USD (confirmed), secondary 3.57% (confirmed; limit <=4.0; meets_limit=True); ad_107/scope_66: primary 5.07 USD (confirmed), secondary None% (pending; limit <=4.0; meets_limit=None); ad_111/scope_66: primary 2.6 USD (confirmed), secondary 20.0% (confirmed; limit <=4.0; meets_limit=False)
- Decision and budget: 2 funded placements; $177.0 allocated + $0.00 unallocated against $177.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_107, ad_108, ad_111, ad_112, case_24, delivery_389, delivery_390, delivery_391, and 23 more)
- Funded placements: ad_107/scope_38 $84.0, ad_108/scope_66 $93.0.

Verdict reason: All structural and independent source-record checks passed.

## case_25: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-02-15; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_116/scope_53: primary 4.15 USD (confirmed), secondary None% (pending; limit >=94.0; meets_limit=None); ad_114/scope_53: primary 7.6 USD (confirmed), secondary 90.91% (confirmed; limit >=94.0; meets_limit=False); ad_113/scope_53: primary 3.37 USD (confirmed), secondary 82.61% (confirmed; limit >=94.0; meets_limit=False); ad_115/scope_53: primary 4.0 USD (confirmed), secondary 93.75% (confirmed; limit >=94.0; meets_limit=False); ad_115/scope_94: primary 4.12 USD (confirmed), secondary 80.95% (confirmed; limit >=94.0; meets_limit=False); ad_113/scope_94: primary 3.33 USD (confirmed), secondary 94.0% (confirmed; limit >=94.0; meets_limit=True); ad_114/scope_94: primary 4.38 USD (confirmed), secondary None% (pending; limit >=94.0; meets_limit=None); ad_116/scope_94: primary 5.89 USD (confirmed), secondary 90.0% (confirmed; limit >=94.0; meets_limit=False)
- Decision and budget: 1 funded placements; $65.0 allocated + $106.00 unallocated against $171.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_113, ad_114, ad_115, ad_116, case_25, delivery_405, delivery_406, delivery_407, and 23 more)
- Funded placements: ad_113/scope_94 $65.0.

Verdict reason: All structural and independent source-record checks passed.

## case_26: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-07-23; 4 scopes (2 eligible), 16 client deliveries, and 9 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_117/scope_113: primary 5.86 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None); ad_118/scope_113: primary 5.09 USD (confirmed), secondary 8.33% (confirmed; limit <=12.0; meets_limit=True); ad_121/scope_113: primary 3.17 USD (confirmed), secondary 18.18% (confirmed; limit <=12.0; meets_limit=False); ad_120/scope_113: primary 4.82 USD (confirmed), secondary 5.56% (confirmed; limit <=12.0; meets_limit=True); ad_117/scope_70: primary 7.11 USD (confirmed), secondary 10.0% (confirmed; limit <=12.0; meets_limit=True); ad_121/scope_70: primary 2.74 USD (confirmed), secondary 17.39% (confirmed; limit <=12.0; meets_limit=False); ad_118/scope_70: primary 4.29 USD (confirmed), secondary None% (pending; limit <=12.0; meets_limit=None); ad_120/scope_70: primary 4.5 USD (confirmed), secondary 5.88% (confirmed; limit <=12.0; meets_limit=True)
- Decision and budget: 3 funded placements; $162.0 allocated + $0.00 unallocated against $162.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 32 cited source IDs (ad-limit_06, ad_117, ad_118, ad_120, ad_121, case_26, delivery_421, delivery_422, and 24 more)
- Funded placements: ad_120/scope_70 $25.0, ad_120/scope_113 $87.0, ad_117/scope_70 $50.0.

Verdict reason: All structural and independent source-record checks passed.

## case_27: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-06-27; 4 scopes (2 eligible), 16 client deliveries, and 5 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_124/scope_07: primary 688.0 USD (confirmed), secondary 18.18% (confirmed; limit <=7.0; meets_limit=False); ad_123/scope_07: primary 536.0 USD (confirmed), secondary 6.67% (confirmed; limit <=7.0; meets_limit=True); ad_125/scope_07: primary 384.0 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None); ad_126/scope_07: primary 304.0 USD (confirmed), secondary 10.0% (confirmed; limit <=7.0; meets_limit=False); ad_126/scope_26: primary 727.0 USD (confirmed), secondary 17.39% (confirmed; limit <=7.0; meets_limit=False); ad_125/scope_26: primary 345.0 USD (confirmed), secondary 9.09% (confirmed; limit <=7.0; meets_limit=False); ad_124/scope_26: primary 620.0 USD (confirmed), secondary 5.88% (confirmed; limit <=7.0; meets_limit=True); ad_123/scope_26: primary 434.0 USD (confirmed), secondary None% (pending; limit <=7.0; meets_limit=None)
- Decision and budget: 2 funded placements; $170.0 allocated + $27.00 unallocated against $197.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_123, ad_124, ad_125, ad_126, case_27, delivery_437, delivery_438, delivery_439, and 23 more)
- Funded placements: ad_124/scope_26 $84.0, ad_123/scope_07 $86.0.

Verdict reason: All structural and independent source-record checks passed.

## case_28: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-05-18; 4 scopes (2 eligible), 16 client deliveries, and 7 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_129/scope_22: primary 4.77 USD (confirmed), secondary 7.14% (confirmed; limit <=9.0; meets_limit=True); ad_127/scope_22: primary 2.78 USD (confirmed), secondary 17.86% (confirmed; limit <=9.0; meets_limit=False); ad_128/scope_22: primary 4.1 USD (confirmed), secondary 4.76% (confirmed; limit <=9.0; meets_limit=True); ad_130/scope_22: primary 4.47 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_127/scope_81: primary 2.7 USD (confirmed), secondary 4.76% (confirmed; limit <=9.0; meets_limit=True); ad_128/scope_81: primary 3.73 USD (confirmed), secondary 18.52% (confirmed; limit <=9.0; meets_limit=False); ad_130/scope_81: primary 3.0 USD (confirmed), secondary None% (pending; limit <=9.0; meets_limit=None); ad_129/scope_81: primary 4.93 USD (confirmed), secondary 6.67% (confirmed; limit <=9.0; meets_limit=True)
- Decision and budget: 2 funded placements; $154.0 allocated + $23.00 unallocated against $177.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_127, ad_128, ad_129, ad_130, case_28, delivery_453, delivery_454, delivery_455, and 23 more)
- Funded placements: ad_127/scope_81 $76.0, ad_128/scope_22 $78.0.

Verdict reason: All structural and independent source-record checks passed.

## case_29: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-09-08; 4 scopes (2 eligible), 16 client deliveries, and 5 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_134/scope_47: primary 5.0 USD (confirmed), secondary 80.0% (confirmed; limit >=90.0; meets_limit=False); ad_132/scope_47: primary 3.4 USD (confirmed), secondary 93.75% (confirmed; limit >=90.0; meets_limit=True); ad_133/scope_47: primary 5.09 USD (confirmed), secondary None% (pending; limit >=90.0; meets_limit=None); ad_131/scope_47: primary 7.62 USD (confirmed), secondary 88.89% (confirmed; limit >=90.0; meets_limit=False); ad_132/scope_55: primary 4.0 USD (confirmed), secondary 93.75% (confirmed; limit >=90.0; meets_limit=True); ad_131/scope_55: primary 5.2 USD (confirmed), secondary None% (pending; limit >=90.0; meets_limit=None); ad_133/scope_55: primary 3.0 USD (confirmed), secondary 80.95% (confirmed; limit >=90.0; meets_limit=False); ad_134/scope_55: primary 10.43 USD (confirmed), secondary 87.5% (confirmed; limit >=90.0; meets_limit=False)
- Decision and budget: 1 funded placements; $96.0 allocated + $49.00 unallocated against $145.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_131, ad_132, ad_133, ad_134, case_29, delivery_469, delivery_470, delivery_471, and 23 more)
- Funded placements: ad_132/scope_55 $96.0.

Verdict reason: All structural and independent source-record checks passed.

## case_30: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-10-21; 4 scopes (2 eligible), 16 client deliveries, and 8 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_137/scope_27: primary 3.93 USD (confirmed), secondary 6.67% (confirmed; limit <=16.0; meets_limit=True); ad_136/scope_27: primary 7.18 USD (confirmed), secondary None% (pending; limit <=16.0; meets_limit=None); ad_135/scope_27: primary 3.88 USD (confirmed), secondary 19.05% (confirmed; limit <=16.0; meets_limit=False); ad_138/scope_27: primary 6.62 USD (confirmed), secondary 11.11% (confirmed; limit <=16.0; meets_limit=True); ad_136/scope_71: primary 3.12 USD (confirmed), secondary 19.05% (confirmed; limit <=16.0; meets_limit=False); ad_135/scope_71: primary 3.62 USD (confirmed), secondary 5.88% (confirmed; limit <=16.0; meets_limit=True); ad_138/scope_71: primary 7.0 USD (confirmed), secondary None% (pending; limit <=16.0; meets_limit=None); ad_137/scope_71: primary 5.6 USD (confirmed), secondary 9.09% (confirmed; limit <=16.0; meets_limit=True)
- Decision and budget: 2 funded placements; $152.0 allocated + $36.00 unallocated against $188.0 budget.
- Recommendations and provenance: 1 creative recommendations, 1 comparisons, and 31 cited source IDs (ad_135, ad_136, ad_137, ad_138, case_30, delivery_485, delivery_486, delivery_487, and 23 more)
- Funded placements: ad_135/scope_71 $71.0, ad_137/scope_27 $81.0.

Verdict reason: All structural and independent source-record checks passed.

## case_31: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-26; 4 scopes (2 eligible), 16 client deliveries, and 7 campaign ads available.
- Metric review: 8 placement rows checked from source records; primary statuses confirmed=8; secondary statuses confirmed=6, pending=2.
- Placement metric details: ad_141/scope_61: primary 3.7 USD (confirmed), secondary 20.0% (confirmed; limit <=6.0; meets_limit=False); ad_139/scope_61: primary 3.75 USD (confirmed), secondary 5.88% (confirmed; limit <=6.0; meets_limit=True); ad_140/scope_61: primary 5.31 USD (confirmed), secondary None% (pending; limit <=6.0; meets_limit=None); ad_142/scope_61: primary 6.22 USD (confirmed), secondary 10.0% (confirmed; limit <=6.0; meets_limit=False); ad_139/scope_82: primary 3.06 USD (confirmed), secondary 5.56% (confirmed; limit <=6.0; meets_limit=True); ad_142/scope_82: primary 4.33 USD (confirmed), secondary None% (pending; limit <=6.0; meets_limit=None); ad_141/scope_82: primary 4.16 USD (confirmed), secondary 17.39% (confirmed; limit <=6.0; meets_limit=False); ad_140/scope_82: primary 7.4 USD (confirmed), secondary 9.09% (confirmed; limit <=6.0; meets_limit=False)
- Decision and budget: 2 funded placements; $151.0 allocated + $0.00 unallocated against $151.0 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 31 cited source IDs (ad_139, ad_140, ad_141, ad_142, case_31, delivery_501, delivery_502, delivery_503, and 23 more)
- Funded placements: ad_139/scope_82 $79.0, ad_139/scope_61 $72.0.

Verdict reason: All structural and independent source-record checks passed.

## case_32: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-07-12; 1 scopes (1 eligible), 2 client deliveries, and 8 campaign ads available.
- Metric review: 2 placement rows checked from source records; primary statuses confirmed=2; secondary statuses confirmed=2.
- Placement metric details: ad_102/scope_123: primary 2.0 USD (confirmed), secondary 2.0% (confirmed; limit <=8.0; meets_limit=True); ad_101/scope_123: primary 3.0 USD (confirmed), secondary 3.0% (confirmed; limit <=8.0; meets_limit=True)
- Decision and budget: 1 funded placements; $40.0 allocated + $0.00 unallocated against $40 budget.
- Recommendations and provenance: 1 creative recommendations, 2 comparisons, and 13 cited source IDs (ab-test_32, ad_101, ad_102, arm_01, arm_02, case_32, delivery_517, delivery_518, and 5 more)
- Funded placements: ad_102/scope_123 $40.0.

Verdict reason: All structural and independent source-record checks passed.

## case_33: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-18; 1 scopes (1 eligible), 1 client deliveries, and 13 campaign ads available.
- Metric review: 1 placement rows checked from source records; primary statuses confirmed=1; secondary statuses confirmed=1.
- Placement metric details: ad_85/scope_124: primary 4.0 USD (confirmed), secondary 4.0% (confirmed; limit <=10.0; meets_limit=True)
- Decision and budget: 1 funded placements; $50.0 allocated + $0.00 unallocated against $50 budget.
- Recommendations and provenance: 1 creative recommendations, 1 comparisons, and 28 cited source IDs (ad_85, ad_88, ad_91, case_33, delivery_1984, delivery_2187, delivery_519, delivery_734, and 20 more)
- Funded placements: ad_85/scope_124 $50.0.

Verdict reason: All structural and independent source-record checks passed.

## case_34: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-06-15; 1 scopes (1 eligible), 1 client deliveries, and 9 campaign ads available.
- Metric review: 1 placement rows checked from source records; primary statuses confirmed=1; secondary statuses confirmed=1.
- Placement metric details: ad_13/scope_125: primary 6.0 USD (confirmed), secondary 7.14% (confirmed; limit <=10.0; meets_limit=True)
- Decision and budget: 0 funded placements; $0 allocated + $0 unallocated against $0 budget.
- Recommendations and provenance: 1 creative recommendations, 1 comparisons, and 9 cited source IDs (ad_13, case_34, delivery_520, outcome-report_1040, scope_125, secondary-report_581, video-segment_443, video-segment_444, and 1 more)
- No placement was funded; allocation constraints recorded: zero_proposal; zero_spend_cap.

Verdict reason: All structural and independent source-record checks passed.

## case_35: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-04-15; 1 scopes (1 eligible), 2 client deliveries, and 8 campaign ads available.
- Metric review: 2 placement rows checked from source records; primary statuses confirmed=2; secondary statuses confirmed=2.
- Placement metric details: ad_75/scope_126: primary 3.0 USD (confirmed), secondary 10.0% (confirmed; limit <=18.0; meets_limit=True); ad_76/scope_126: primary 5.0 USD (confirmed), secondary 10.0% (confirmed; limit <=18.0; meets_limit=True)
- Decision and budget: 1 funded placements; $50.0 allocated + $20.00 unallocated against $70 budget.
- Recommendations and provenance: 0 creative recommendations, 0 comparisons, and 12 cited source IDs (ad-limit_07, ad-limit_08, ad_75, ad_76, case_35, delivery_521, delivery_522, outcome-report_1042, and 4 more)
- Funded placements: ad_76/scope_126 $50.0.

Verdict reason: All structural and independent source-record checks passed.

## case_636: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-22; 1 scopes (1 eligible), 2 client deliveries, and 7 campaign ads available.
- Metric review: 2 placement rows checked from source records; primary statuses confirmed=2; secondary statuses confirmed=2.
- Placement metric details: ad_139/scope_327: primary 4.21 USD (confirmed), secondary 5.0% (confirmed; limit <=6.0; meets_limit=True); ad_142/scope_327: primary 3.64 USD (confirmed), secondary 8.33% (confirmed; limit <=6.0; meets_limit=False)
- Decision and budget: 1 funded placements; $90.0 allocated + $60.00 unallocated against $150 budget.
- Recommendations and provenance: 1 creative recommendations, 1 comparisons, and 11 cited source IDs (ad-limit_69, ad_139, ad_142, case_636, delivery_810, delivery_811, outcome-report_1620, outcome-report_1622, and 3 more)
- Funded placements: ad_139/scope_327 $90.0.

Verdict reason: All structural and independent source-record checks passed.

## case_637: PASS

Evaluation steps:
- Evidence retrieval: cutoff 2026-11-22; 1 scopes (1 eligible), 2 client deliveries, and 7 campaign ads available.
- Metric review: 2 placement rows checked from source records; primary statuses confirmed=2; secondary statuses confirmed=2.
- Placement metric details: ad_139/scope_328: primary 4.21 USD (confirmed), secondary 5.0% (confirmed; limit <=6.0; meets_limit=True); ad_142/scope_328: primary 3.64 USD (confirmed), secondary 8.33% (confirmed; limit <=6.0; meets_limit=False)
- Decision and budget: 1 funded placements; $120.0 allocated + $30.00 unallocated against $150 budget.
- Recommendations and provenance: 1 creative recommendations, 1 comparisons, and 11 cited source IDs (ad-limit_70, ad_139, ad_142, case_637, delivery_812, delivery_813, outcome-report_1624, outcome-report_1626, and 3 more)
- Funded placements: ad_139/scope_328 $120.0.

Verdict reason: All structural and independent source-record checks passed.
