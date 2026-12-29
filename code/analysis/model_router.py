"""Routing, fallback, and corroboration across creative-inspection models.

Two rules keep model output separate from verified evidence:

* ``analyze_asset`` uses the primary model and falls back to the next one. Its
  output is a test hypothesis and can never fund a placement.
* ``verify_requirement`` asks every configured model. Evidence is corroborated
  only when the API names two different models as the ones that answered and
  both say "yes" with visible evidence. One model alone, an unnamed model, or
  any disagreement leaves it unverified.

Both outputs are AI evidence. Neither can release budget: a named person must
clear a signed creative requirement. See ``creative_clearance``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from analysis.creative_analyzer import DEFAULT_GEMINI_MODEL, GeminiCreativeAnalyzer


DEFAULT_SECONDARY_MODEL = "gemini-3.5-flash-lite"
MINIMUM_VERDICT_CONFIDENCE = 0.7
REQUIRED_AGREEING_MODELS = 2
_MAX_CONSECUTIVE_FAILURES = 3
# Bad key, no permission, or unknown model: later calls would fail the same way.
_PERMANENT_ERROR_CODES = {401, 403, 404}

ProviderFactory = Callable[..., GeminiCreativeAnalyzer]
PROVIDERS: dict[str, ProviderFactory] = {"gemini": GeminiCreativeAnalyzer}

_SUMMED_COUNTERS = (
    "api_calls",
    "upload_calls",
    "file_poll_calls",
    "file_delete_calls",
    "budgeted_api_requests",
    "total_api_requests",
    "successful_analyses",
    "cached_analyses",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "errors",
    "cleanup_errors",
    "responses_without_usage",
)


class ModelConfigurationError(ValueError):
    """Raised when the configured model chain cannot be interpreted."""


def configured_models() -> tuple[tuple[str, str], ...]:
    """Return ordered ``(provider, model)`` pairs from the environment.

    ``CREATIVE_MODEL_CHAIN`` is a comma-separated list such as
    ``gemini:gemini-3.8-flash,gemini:gemini-3.5-flash-lite``. Without it the
    chain is ``GEMINI_MODEL`` followed by ``GEMINI_SECONDARY_MODEL``.
    """
    raw = os.getenv("CREATIVE_MODEL_CHAIN", "").strip()
    if not raw:
        primary = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
        secondary = (
            os.getenv("GEMINI_SECONDARY_MODEL", "").strip()
            or DEFAULT_SECONDARY_MODEL
        )
        raw = f"gemini:{primary},gemini:{secondary}"

    chain: list[tuple[str, str]] = []
    for entry in raw.split(","):
        provider, separator, model = entry.strip().partition(":")
        if not separator or not provider or not model.strip():
            raise ModelConfigurationError(
                f"CREATIVE_MODEL_CHAIN entry {entry.strip()!r} must be "
                "provider:model"
            )
        if provider not in PROVIDERS:
            raise ModelConfigurationError(
                f"Unknown model provider {provider!r}; available: "
                + ", ".join(sorted(PROVIDERS))
            )
        pair = (provider, model.strip())
        if pair not in chain:
            chain.append(pair)
    return tuple(chain)


class CreativeModelRouter:
    """Expose one analyzer interface over an ordered chain of models."""

    def __init__(
        self,
        analyzers: Sequence[GeminiCreativeAnalyzer] | None = None,
        *,
        cache_dir: str | Path | None = None,
        replay_only: bool = False,
    ) -> None:
        if analyzers is None:
            saved = os.getenv("CREATIVE_MODEL_CACHE_DIR", "").strip()
            directory = cache_dir or saved or (
                Path(__file__).resolve().parents[1] / ".model_cache"
            )
            analyzers = [
                PROVIDERS[provider](
                    model, cache_dir=directory, replay_only=replay_only,
                )
                for provider, model in configured_models()
            ]
        if not analyzers:
            raise ModelConfigurationError("At least one model is required")
        self.analyzers = tuple(analyzers)
        self.fallbacks_used = 0
        self._failures = [0] * len(self.analyzers)
        self._disabled: dict[int, str] = {}

    @property
    def available(self) -> bool:
        return any(
            analyzer.available and index not in self._disabled
            for index, analyzer in enumerate(self.analyzers)
        )

    def _record(self, index: int, result: dict[str, Any]) -> None:
        """Stop calling a model that cannot succeed for the rest of the run."""
        if result.get("status") == "success":
            self._failures[index] = 0
            return
        if result.get("status") != "error":
            return
        self._failures[index] += 1
        if result.get("error_code") in _PERMANENT_ERROR_CODES:
            self._disabled[index] = f"HTTP {result['error_code']}"
        elif result.get("error_kind") == "invalid_key":
            self._disabled[index] = "API key rejected"
        elif self._failures[index] >= _MAX_CONSECUTIVE_FAILURES:
            self._disabled[index] = (
                f"{_MAX_CONSECUTIVE_FAILURES} consecutive failures"
            )

    def _attempts(self, call: Callable[[Any], dict[str, Any]]):
        for index, analyzer in enumerate(self.analyzers):
            if index in self._disabled:
                yield index, {
                    "status": "skipped",
                    "model": analyzer.model,
                    "analysis": None,
                    "error": f"Model disabled this run: {self._disabled[index]}",
                }
                continue
            result = call(analyzer)
            self._record(index, result)
            yield index, result

    def analyze_asset(
        self,
        asset_path: str | Path,
        context: str | None = None,
    ) -> dict[str, Any]:
        """Return the first valid description, with every attempt recorded."""
        attempts: list[dict[str, object]] = []
        first: dict[str, Any] | None = None
        for index, result in self._attempts(
            lambda analyzer: analyzer.analyze_asset(asset_path, context)
        ):
            attempts.append(_attempt(result))
            first = first or result
            if result.get("status") == "success":
                if index:
                    self.fallbacks_used += 1
                return {**result, "fallback": index > 0, "attempts": attempts}
        assert first is not None
        return {**first, "fallback": False, "attempts": attempts}

    def verify_requirement(
        self,
        asset_path: str | Path,
        requirement: str,
        window_ms: tuple[int, int] | None = None,
        context: str | None = None,
    ) -> dict[str, Any]:
        """Return a corroborated verdict on one signed requirement.

        ``status`` is ``corroborated``, ``rejected`` (a model saw the
        requirement fail and none saw it pass), or ``unverified``.
        """
        verdicts: list[dict[str, Any]] = []
        attempts: list[dict[str, object]] = []
        for _, result in self._attempts(
            lambda analyzer: analyzer.verify_requirement(
                asset_path, requirement, window_ms, context,
            )
        ):
            attempts.append(_attempt(result))
            if result.get("status") == "success":
                identity = _identity(result)
                response_id = result.get("response_id")
                # Two configured names can reach the same model, and a repeated
                # response is the same opinion. Neither counts twice.
                # An answer that does not name its model proves nothing about
                # independence.
                duplicate = identity is None or any(
                    item["served_model"] == identity
                    or (response_id and item["response_id"] == response_id)
                    for item in verdicts
                )
                attempts[-1]["counted"] = not duplicate
                if not duplicate:
                    verdicts.append(
                        {
                            "model": result["model"],
                            "served_model": identity,
                            "response_id": response_id,
                            "cached": bool(result.get("cached", False)),
                            **result["analysis"],
                        }
                    )

        confident = [
            item for item in verdicts
            if item["confidence"] >= MINIMUM_VERDICT_CONFIDENCE
        ]
        yes = {item["served_model"] for item in confident
               if item["requirement_met"] == "yes"}
        no = {item["served_model"] for item in confident
              if item["requirement_met"] == "no"}
        undecided = len(confident) != len(verdicts) or any(
            item["requirement_met"] == "unclear" for item in verdicts
        )
        if no and not yes:
            status = "rejected"
        elif len(yes) >= REQUIRED_AGREEING_MODELS and not no and not undecided:
            status = "corroborated"
        else:
            status = "unverified"
        return {
            "status": status,
            "independent_models": sorted(item["served_model"] for item in verdicts),
            "independence_established": len(verdicts) >= REQUIRED_AGREEING_MODELS,
            "verdicts": verdicts,
            "attempts": attempts,
        }

    def usage_report(self) -> dict[str, Any]:
        """Return run totals plus one record per model."""
        reports = [analyzer.usage_report() for analyzer in self.analyzers]
        for index, report in enumerate(reports):
            report["disabled_reason"] = self._disabled.get(index)
        totals: dict[str, Any] = {
            key: sum(int(report.get(key) or 0) for report in reports)
            for key in _SUMMED_COUNTERS
        }
        costs = [
            report.get("estimated_cost_usd")
            for report in reports
            if report.get("total_tokens")
        ]
        return {
            **reports[0],
            **totals,
            "provider": ", ".join(
                dict.fromkeys(str(report["provider"]) for report in reports)
            ),
            "model": ", ".join(str(report["model"]) for report in reports),
            "enabled": any(report["enabled"] for report in reports),
            "available": self.available,
            "fallbacks_used": self.fallbacks_used,
            "estimated_cost_usd": (
                None if not costs or any(cost is None for cost in costs)
                else sum(costs)
            ),
            "models": reports,
        }


def _identity(result: dict[str, Any]) -> str | None:
    """Return the model the API says answered, without its revision number."""
    name = str(result.get("served_model") or "").strip()
    if not name:
        return None
    return re.sub(r"-\d{3}$", "", name.removeprefix("models/").casefold())


def _attempt(result: dict[str, Any]) -> dict[str, object]:
    return {
        "model": result.get("model"),
        "served_model": result.get("served_model"),
        "status": result.get("status"),
        "error": result.get("error"),
        "cached": bool(result.get("cached", False)),
    }


__all__ = [
    "CreativeModelRouter",
    "DEFAULT_SECONDARY_MODEL",
    "ModelConfigurationError",
    "configured_models",
]
