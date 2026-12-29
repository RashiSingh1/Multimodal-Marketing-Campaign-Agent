# What `settles_on` means

**Rule used:** a report is settled at the cutoff when it was published by the cutoff, carries its measured value, and has no settlement still outstanding. `settles_on` is the date an *open* review is expected to close. It is empty once the number is final.

Implemented in `code/data/settlement.py`. The auditor and `evaluation/source_check.py` each implement it separately.

## Why the earlier rule was wrong

The pipeline treated an empty `settles_on` as "settlement unknown, so pending". That rejected every usable record and left every budget unallocated. The guide defines `confirmed` as "settled by the cutoff"; it does not say an empty date means unsettled. Four independent sources show what an empty date means.

| Source | Evidence |
| --- | --- |
| All records | In 4,571 outcome and 2,193 secondary rows, a value is present exactly when `settles_on` is empty. There are 0 exceptions. All 139 dated rows have no value. |
| Record text | All 60 rows described as "Qualification review still open for this cohort" have a date and no count. The reports that close them are described as "Final unique qualifying outcomes after reconciliation" and have a count and no date. |
| Follow-up reports | An open row is followed by a separate measured row. For example, `secondary-report_04` (no value, `settles_on` June 8) is followed on June 8 by `secondary-report_05` (0 of 28, no date). |
| Worked plans | `sample_output.csv` marks 270 of 270 primary and 206 secondary metrics `confirmed`, and every one has an empty date. All 64 it marks `pending` have a date and no value. The case_01 plan says the uninstall report "arrives Jun 8", which is that row's `settles_on`. |

The rule does not copy `reported_on` into `settles_on`, invent a date, or relax any check. A missing value stays pending with or without a date, including when its expected date has passed.

`test_dataset_uses_settles_on_only_for_open_reviews` fails if future data breaks the pattern.

## Choosing between snapshots

- The latest published report wins, so a signed review replaces a cumulative snapshot.
- A row that labels itself an "Operational dashboard export" never replaces a signed reconciliation (`case_164`, `case_323`).
- 21 scored deliveries have a cumulative count whose signed replacement is published only after the cutoff. Nothing visible at the cutoff marks that count as provisional, so it is used as the latest settled report.
