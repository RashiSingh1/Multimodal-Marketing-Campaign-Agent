# Live validation report: 2026-12-27

## Result: passed on the owner's computer

| Item | Value |
| --- | --- |
| Command | `python code/live_check.py` |
| Endpoint | Google API |
| SDK | google-genai 2.33.0 |
| Models requested | `gemini-3.5-flash`, `gemini-3.1-flash-lite` |
| Checks | 22 passed, 0 failed, 1 for information |
| Generation requests | 22 |
| Total tokens | 28,232 |
| Two-model independence | Passed: the API named two different models |

Source: the console output the owner supplied. The exact model names Google
returned and the per-step counts are in `live-check-report.json` on that computer.

## What passed

- Text, image, and video requests for each model, with token counts
- Uploaded videos deleted, and cached answers reused without a new call
- Two-model verdicts on a still and a video, for true and false requirements
- A missing model reported as an error, and fallback after that real error
- An incomplete answer rejected

## What this does not show

- **That a model powered the scored run.** This was a connectivity and behavior
  check. `evaluation/usage_report.md` states what the scored run used.
- **The evidence agent.** `investigate.py` was written afterwards and is not
  covered here.

- **Disagreement.** Both models gave the same answer to the debatable question, so
  a real disagreement was not seen. Local tests cover it.
- **Failures that cannot be forced safely**, such as rate limits, timeouts, and
  failed deletions. Local tests cover them.
- **Quality across all ads.** Only one still and one video were checked.

## Where it was not possible

The workspace where the code was built cannot reach Google. An early run there
attempted 14 requests, all refused by that network. It counts as no evidence.
