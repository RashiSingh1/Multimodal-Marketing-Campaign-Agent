# Model Usage and Cost Report

## Run summary

- Scored requests processed: 500
- External model provider: Groq
- Model name: qwen/qwen3.8-27b
- Gemini integration enabled: False
- Gemini client available: False
- These two lines describe live asset calls while the CSV was built.

## Model-driven evidence gathering

A model investigated 1 of 500 cases and chose its own tools. The other 499 followed the fixed evidence steps.

| Model requested | Model that answered | Cases | Tool calls it chose | Generation calls | Input tokens | Output tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| qwen/qwen3.8-27b | qwen/qwen3.8-27b | 1 | 10 | 5 | 21130 | 4945 |

The tool sequence for each case is in `evaluation/model_runs/`. These calls ran in `investigate.py`. The totals below include them.

## API request accounting

| Request type | Count |
| --- | ---: |
| Content-generation requests | 5 |
| File uploads | 0 |
| Video file-status polls | 0 |
| File deletion requests | 0 |
| Budgeted requests (excluding cleanup) | 5 |
| Total API requests (including cleanup) | 5 |

## Creative analysis

| Metric | Count |
| --- | ---: |
| Successful model analyses | 0 |
| Cache hits | 0 |
| Assets matched to local annotations | 32 |
| Assets successfully analyzed by Gemini | 0 |
| API errors | 0 |
| Cleanup errors | 0 |

- Gemini inspection method: multimodal model analysis
- Local inspection method: SHA-256 matched visual annotations (recorded beforehand, not a model call)

## Token and cost measurements

| Metric | Recorded value |
| --- | --- |
| Input tokens | 21130 |
| Output tokens | 4945 |
| Total tokens | 26075 |
| Average tokens per scored request | 52.15 |
| Estimated model/API cost | Not calculated; model pricing has not been configured |
| Estimated model/API cost per scored request | Not calculated |

## Per-model breakdown

| Provider | Model | Generation calls | Uploads | Polls | Deletions | Input tokens | Output tokens | Total tokens | Errors | Disabled |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Groq | qwen/qwen3.8-27b | 5 | 0 | 0 | 0 | 21130 | 4945 | 26075 | 0 | no |

- Descriptions answered by a fallback model: 0
- Responses without usable token counts: 0
- Output tokens include thinking tokens, which are billed as output.

Cost is not estimated unless model pricing has been explicitly configured.
Local execution costs are not measured.
