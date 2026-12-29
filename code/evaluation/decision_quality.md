# Decision quality against simple baselines

## 37 sample cases, against the challenge's worked plans

This is the only comparison with published answers.

| System | Same allocation as the worked plan |
| --- | ---: |
| Orchestrate | 37 of 37 |
| A: cheapest click | 1 of 37 |
| B: cheapest outcome | 2 of 37 |
| C: fund nothing | 2 of 37 |

## 500 scored cases, against an independent reconstruction

These cases have no published answers. “Correct” means the plan equals the one
`funding_audit.py` derives from the databases. That program shares no code with
the planner and agrees with all 37 worked plans, but the same project wrote both.
Do not read this as an accuracy score from HackerRank.

| Measure | Orchestrate | A: cheapest click | B: cheapest outcome | C: fund nothing |
| --- | ---: | ---: | ---: | ---: |
| Cases evaluated | 500 | 500 | 500 | 500 |
| Correct decisions | 500 | 165 | 246 | 4 |
| Incorrect decisions | 0 | 335 | 254 | 496 |
| Cases with unauthorized funding | 0 | 129 | 136 | 0 |
| Cases with all valid funding missed | 0 | 0 | 0 | 496 |
| Other differences in split or amount | 0 | 206 | 118 | 0 |
| Funded placements in an eligible scope | 100.0% | 100.0% | 100.0% | none funded |
| Funded placements that meet the second metric | 100.0% | 88.8% | 84.8% | none funded |
| Funded placements without a matching approval | 0 | 32 | 32 | 0 |
| Funded placements over a spend cap | 0 | 164 | 153 | 0 |
| Cases where the budget balances | 500 | 500 | 500 | 500 |
| Budget placed | $63,054 of $70,136 | $70,136 of $70,136 | $70,136 of $70,136 | $0 of $70,136 |
| Supported budget placed correctly | 100.0% | 45.5% | 64.8% | 0.0% |

## Evidence in the CSV

| Measure | Orchestrate |
| --- | ---: |
| Funded placements citing outcome and second-metric reports | 100.0% |
| Funded placements with report dates in the citation | 100.0% |
| Creative recommendations | 319 |
| With an exact copy line, asset, or timestamp | 70.8% |
| With a figure in the reason | 53.9% |

## Baselines

- **A** gives the whole budget to the eligible ad with the cheapest clicks.
- **B** gives it to the eligible ad with the lowest cost per reported outcome.
  It ignores the second metric, caps, booking rules, and approvals.
- **C** funds nothing. Its budget always balances, which is why a balance check
  alone cannot show that a plan is right.

## Limits

- Whether a creative idea is good is not measured. Only its references and
  figures are counted.
- Whether an ad matches its signed terms rests on recorded inspections that
  both the planner and this check read.
- Baselines have no evidence column, so that table covers Orchestrate only.
