import os
from pathlib import Path
from collections.abc import Mapping


def _count(usage: Mapping[str, object], key: str) -> int:
    value = usage.get(key, 0)
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _model_row(item: Mapping[str, object]) -> str:
    counts = " | ".join(
        str(_count(item, key))
        for key in (
            "api_calls", "upload_calls", "file_poll_calls", "file_delete_calls",
            "input_tokens", "output_tokens", "total_tokens", "errors",
        )
    )
    return (
        f"| {item.get('provider') or 'none'} | {item.get('model') or 'none'} | "
        f"{counts} | {item.get('disabled_reason') or 'no'} |"
    )


_SUMS = ("api_calls", "upload_calls", "file_poll_calls", "file_delete_calls",
         "input_tokens", "output_tokens", "total_tokens", "errors",
         "cleanup_errors", "responses_without_usage")


def _price(model: str, tokens: Mapping[str, int]) -> float | None:
    """Cost at the MODEL_PRICING_USD_PER_MTOK rate for one model, if given."""
    for entry in os.getenv("MODEL_PRICING_USD_PER_MTOK", "").split(","):
        name, _, rates = entry.strip().partition("=")
        if name.strip() == model:
            try:
                rate_in, rate_out = (float(x) for x in rates.split("/"))
            except ValueError:
                return None
            return (tokens["input_tokens"] * rate_in + tokens["output_tokens"] * rate_out) / 1e6
    return None


def _with_investigations(
    usage: Mapping[str, object], request_count: int,
) -> tuple[Mapping[str, object], str]:
    """Add the model calls behind the findings used in this run to its totals.

    They ran in code/investigate.py, before the CSV was built from the saved
    findings, and belong to the same result.
    """
    runs = [r for r in usage.get("investigations") or () if r["status"] == "completed"]
    lines = ["## Model-driven evidence gathering", ""]
    if not runs:
        lines += [
            "No model investigation was used in this run. Every case followed the fixed "
            "evidence steps, and no text in the CSV came from a model call in this run. The creative inspections in `analysis/` were recorded beforehand by an AI assistant and are not counted here.", "",
        ]
        return usage, "\n".join(lines)
    merged = {key: _count(usage, key) + sum(r["usage"].get(key, 0) for r in runs) for key in _SUMS}
    merged["budgeted_api_requests"] = sum(merged[k] for k in _SUMS[:3])
    merged["total_api_requests"] = sum(merged[k] for k in _SUMS[:4])
    rows, costs = [], []
    lines += [
        f"A model investigated {len(runs)} of {request_count} cases and chose its own tools. "
        f"The other {request_count - len(runs)} followed the fixed evidence steps.", "",
        "| Model requested | Model that answered | Cases | Tool calls it chose | Generation calls "
        "| Input tokens | Output tokens |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for model in sorted({r["model"] for r in runs}):
        own = [r for r in runs if r["model"] == model]
        totals = {key: sum(r["usage"].get(key, 0) for r in own) for key in _SUMS}
        served = ", ".join(sorted({name for r in own for name in r["served_models"]}))
        lines.append(
            f"| {model} | {served or 'not named'} | {len(own)} | {sum(s['tool'] != 'submit_findings' for r in own for s in r['steps'])} "
            f"| {totals['api_calls']} | {totals['input_tokens']} | {totals['output_tokens']} |"
        )
        costs.append(_price(model, totals))
        rows.append({"provider": own[0].get("provider") or "Google Gemini", "model": model, **totals})
    lines += ["", "The tool sequence for each case is in `evaluation/model_runs/`. These calls ran in "
              "`investigate.py`. The totals below include them.", ""]
    own_cost = usage.get("estimated_cost_usd") if _count(usage, "total_tokens") else 0
    result = {
        **usage, **merged, "provider": ", ".join(sorted({row["provider"] for row in rows})),
        "model": ", ".join(row["model"] for row in rows),
        "models": [*rows, *(m for m in usage.get("models") or () if _count(m, "total_api_requests"))],
        "estimated_cost_usd": None if None in (*costs, own_cost) else sum(costs) + own_cost,
    }
    return result, "\n".join(lines)


def write_usage_report(
    report_path: Path,
    usage: Mapping[str, object],
    request_count: int,
) -> None:
    usage, investigation_section = _with_investigations(usage, request_count)
    generation_calls = _count(usage, "api_calls")
    upload_calls = _count(usage, "upload_calls")
    poll_calls = _count(usage, "file_poll_calls")
    delete_calls = _count(usage, "file_delete_calls")

    budgeted_requests = _count(usage, "budgeted_api_requests")
    total_requests = _count(usage, "total_api_requests")

    if "budgeted_api_requests" not in usage:
        budgeted_requests = generation_calls + upload_calls + poll_calls

    if "total_api_requests" not in usage:
        total_requests = (
            generation_calls + upload_calls + poll_calls + delete_calls
        )

    successful_analyses = _count(usage, "successful_analyses")
    cached_analyses = _count(usage, "cached_analyses")
    input_tokens = _count(usage, "input_tokens")
    output_tokens = _count(usage, "output_tokens")
    total_tokens = _count(usage, "total_tokens")
    errors = _count(usage, "errors")
    cleanup_errors = _count(usage, "cleanup_errors")

    locally_matched = _count(usage, "assets_inspected_locally")
    gemini_assets = _count(usage, "assets_inspected_by_gemini")

    enabled = bool(usage.get("enabled", False))
    available = bool(usage.get("available", False))

    provider = str(usage.get("provider") or "none")
    model = str(usage.get("model") or "none")

    if generation_calls:
        average_value = (
            f"{total_tokens / request_count:.2f}"
            if request_count > 0
            else "Not applicable"
        )
    else:
        average_value = "Not applicable; no generation calls"

    if total_requests == 0:
        cost_value = "$0.00; no external API requests"
        cost_per_request = "$0.00"
    elif isinstance(usage.get("estimated_cost_usd"), (int, float)):
        cost = float(usage["estimated_cost_usd"])
        cost_value = f"${cost:.4f} (MODEL_PRICING_USD_PER_MTOK rates)"
        cost_per_request = (
            f"${cost / request_count:.6f}" if request_count > 0 else "Not applicable"
        )
    else:
        cost_value = "Not calculated; model pricing has not been configured"
        cost_per_request = "Not calculated"

    models = usage.get("models")
    if not isinstance(models, (list, tuple)) or not models:
        models = [
            {
                **usage,
                "provider": provider,
                "model": model,
                "api_calls": generation_calls,
            }
        ]
    model_rows = "\n".join(_model_row(item) for item in models)

    inspection_methods = usage.get("inspection_methods", {})
    if isinstance(inspection_methods, Mapping):
        gemini_method = str(inspection_methods.get("gemini", "not recorded"))
        local_method = str(inspection_methods.get("local", "not recorded"))
    else:
        gemini_method = "not recorded"
        local_method = "not recorded"

    content = f"""# Model Usage and Cost Report

## Run summary

- Scored requests processed: {request_count}
- External model provider: {provider}
- Model name: {model}
- Gemini integration enabled: {enabled}
- Gemini client available: {available}
- These two lines describe live asset calls while the CSV was built.

{investigation_section}
## API request accounting

| Request type | Count |
| --- | ---: |
| Content-generation requests | {generation_calls} |
| File uploads | {upload_calls} |
| Video file-status polls | {poll_calls} |
| File deletion requests | {delete_calls} |
| Budgeted requests (excluding cleanup) | {budgeted_requests} |
| Total API requests (including cleanup) | {total_requests} |

## Creative analysis

| Metric | Count |
| --- | ---: |
| Successful model analyses | {successful_analyses} |
| Cache hits | {cached_analyses} |
| Assets matched to local annotations | {locally_matched} |
| Assets successfully analyzed by Gemini | {gemini_assets} |
| API errors | {errors} |
| Cleanup errors | {cleanup_errors} |

- Gemini inspection method: {gemini_method}
- Local inspection method: {local_method} (recorded beforehand, not a model call)

## Token and cost measurements

| Metric | Recorded value |
| --- | --- |
| Input tokens | {input_tokens} |
| Output tokens | {output_tokens} |
| Total tokens | {total_tokens} |
| Average tokens per scored request | {average_value} |
| Estimated model/API cost | {cost_value} |
| Estimated model/API cost per scored request | {cost_per_request} |

## Per-model breakdown

| Provider | Model | Generation calls | Uploads | Polls | Deletions | Input tokens | Output tokens | Total tokens | Errors | Disabled |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
{model_rows}

- Descriptions answered by a fallback model: {_count(usage, "fallbacks_used")}
- Responses without usable token counts: {_count(usage, "responses_without_usage")}
- Output tokens include thinking tokens, which are billed as output.

Cost is not estimated unless model pricing has been explicitly configured.
Local execution costs are not measured.
"""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(content, encoding="utf-8", newline="\n")
