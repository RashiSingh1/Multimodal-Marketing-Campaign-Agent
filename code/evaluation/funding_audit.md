# Independent funding audit

File checked: `output.csv`

This audit rebuilds each decision from the databases without importing the
planner. It is not HackerRank's evaluator. It shares the inspection and human
decision files with the planner, so it cannot catch a wrong inspection.

| Result | Cases |
| --- | --- |
| matches the evidence | 496 |
| justified zero | 4 |
| unjustified zero | 0 |
| valid funding missed | 0 |
| unauthorized funding | 0 |
| different split | 0 |
| **Correct** | **500 of 500** |

## Cases with no funding

- **case_429** (justified zero): ad_107 in US Eastern: secondary limit failed; ad_108 in US Eastern: secondary limit failed; ad_107 in São Paulo: scope is not eligible, secondary metric is not settled
- **case_470** (justified zero): ad_101 in Los Angeles: net value is not positive; ad_102 in Los Angeles: net value is not positive; ad_102 in Ho Chi Minh City: scope is not eligible, net value is not positive
- **case_513** (justified zero): ad_101 in Los Angeles: secondary limit failed; ad_102 in Los Angeles: creative does not match its signed approval; ad_106 in Orange County: scope is not eligible
- **case_639** (justified zero): ad_188 in Nashik: artwork shows another store address and no crop is approved; ad_71 in Nashik: artwork shows another store address and no crop is approved; ad_72 in Parbhani: scope is not eligible, artwork shows another store address and no crop is approved
