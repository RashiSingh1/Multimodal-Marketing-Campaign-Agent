
"""Optional Gemini-powered inspection of campaign image and video assets.

This module only describes creative content. It never makes budget,
performance, ROI, or funding decisions.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import time
from pathlib import Path
from typing import Any, Callable

from agent.prompts import (
    CREATIVE_ANALYSIS_PROMPT,
    CREATIVE_ANALYSIS_SCHEMA,
    CREATIVE_REQUIREMENT_PROMPT,
    CREATIVE_REQUIREMENT_SCHEMA,
)


# Google limits gemini-2.5-* to projects that already used it, so a new key
# cannot rely on the previous default. Override with GEMINI_MODEL.
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"

# A model sees pixels, not results. Text asserting measured lift is unsupported.
_PERFORMANCE_CLAIM = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|percent|x)\s*(?:\w+\s+){0,3}"
    r"(?:lift|increase|more|higher|better|improvement|conversions?|clicks?|sales|roi)\b"
    r"|\b(?:will|would|did|has|have|proven to|guaranteed to)\s+(?:\w+\s+){0,2}"
    r"(?:increase|improve|boost|raise|lift|double|drive)\w*\s+(?:\w+\s+){0,3}"
    r"(?:conversions?|sales|orders|roi|revenue|clicks?|ctr|purchases)\b",
    re.IGNORECASE,
)


def _text_or_none(response: Any, field: str) -> str | None:
    value = getattr(response, field, None)
    return value.strip() or None if isinstance(value, str) else None


def _makes_performance_claim(*texts: str) -> bool:
    return any(_PERFORMANCE_CLAIM.search(text) for text in texts)


def mp4_duration_seconds(path: Path) -> float | None:
    """Read an MP4/MOV duration from its movie header, or None if absent."""

    def boxes(data: bytes, start: int, end: int):
        while start + 8 <= end:
            size, kind = struct.unpack(">I4s", data[start:start + 8])
            header = 8
            if size == 1 and start + 16 <= end:
                size = struct.unpack(">Q", data[start + 8:start + 16])[0]
                header = 16
            elif size == 0:
                size = end - start
            if size < header:
                return
            yield kind, start + header, min(start + size, end)
            start += size

    try:
        data = path.read_bytes()
        for kind, start, end in boxes(data, 0, len(data)):
            if kind != b"moov":
                continue
            for inner, body, _ in boxes(data, start, end):
                if inner != b"mvhd":
                    continue
                layout, skip = (">IQ", 20) if data[body] == 1 else (">II", 12)
                scale, duration = struct.unpack_from(layout, data, body + skip)
                return duration / scale if scale else None
    except (OSError, struct.error, IndexError):
        return None
    return None


class GeminiCreativeAnalyzer:
    """Inspect creative assets with Gemini when explicitly enabled."""

    IMAGE_TYPES = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }

    VIDEO_TYPES = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".mpeg": "video/mpeg",
        ".mpg": "video/mpeg",
        ".webm": "video/webm",
    }

    provider = "Google Gemini"

    provider = "Google Gemini"

    def __init__(
        self,
        model: str | None = None,
        *,
        cache_dir: str | Path | None = None,
        replay_only: bool = False,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        # Replay answers from the saved cache and never calls the API, so a
        # finished run can be re-evaluated without new cost or model drift.
        self.replay_only = replay_only
        self.last_error: str | None = None
        self.last_uploaded_file: str | None = None
        self.enabled = (
            os.getenv("ENABLE_GEMINI_CREATIVE_ANALYSIS", "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.model = (
            model or os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
        )

        self.max_file_size_mb = self._env_int(
            "GEMINI_MAX_FILE_SIZE_MB", 100, minimum=1
        )
        self.max_api_calls = self._env_int(
            "GEMINI_MAX_API_CALLS", 100, minimum=0
        )
        self.max_output_tokens: int | None = None
        self.max_retries = self._env_int(
            "GEMINI_MAX_RETRIES", 2, minimum=0
        )
        self.request_timeout_seconds = self._env_int(
            "GEMINI_REQUEST_TIMEOUT_SECONDS", 120, minimum=1
        )
        self.video_timeout_seconds = self._env_int(
            "GEMINI_VIDEO_TIMEOUT_SECONDS", 180, minimum=1
        )
        self.video_poll_interval_seconds = self._env_int(
            "GEMINI_VIDEO_POLL_INTERVAL_SECONDS", 5, minimum=1
        )

        self.client: Any | None = None
        # Optional progress messages for a person watching a long run.
        self.notify: Callable[[str], None] | None = None

        # Usage counters.
        self.api_calls = 0
        self.upload_calls = 0
        self.file_poll_calls = 0
        self.file_delete_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.errors = 0
        self.successful_analyses = 0
        self.cached_analyses = 0
        self.cleanup_errors = 0
        self.responses_without_usage = 0

        # In-memory cache: SHA-256 + model identifies an analysis.
        self._cache: dict[str, dict[str, Any]] = {}

        if self.enabled and self.api_key and not replay_only:
            try:
                from google import genai
                from google.genai import types

                self.client = genai.Client(
                    api_key=self.api_key,
                    http_options=types.HttpOptions(
                        # The SDK default moved between major versions; Google
                        # documents structured output under v1beta.
                        api_version=(
                            os.getenv("GEMINI_API_VERSION", "").strip() or "v1beta"
                        ),
                        timeout=self.request_timeout_seconds * 1000
                    ),
                )
            except Exception as exc:
                self.errors += 1
                self.last_error = self._describe_error(exc)
                self.client = None

    @staticmethod
    def _env_int(name: str, default: int, minimum: int = 0) -> int:
        """Read a non-negative integer configuration value."""
        try:
            value = int(os.getenv(name, str(default)))
        except (TypeError, ValueError):
            value = default

        return max(minimum, value)

    @property
    def available(self) -> bool:
        if self.replay_only:
            return self.enabled and self.cache_dir is not None
        return self.enabled and bool(self.api_key) and self.client is not None

    def _describe_error(self, exc: BaseException) -> str:
        """Describe an error for traces without leaking the API key."""
        text = f"{type(exc).__name__}: {exc}"
        if self.api_key:
            text = text.replace(self.api_key, "[redacted]")
        return re.sub(r"(key=)[^&\s'\"]+", r"\1[redacted]", text)

    @property
    def total_api_requests(self) -> int:
        """Count every attempted Gemini API request, including cleanup."""
        return (
            self.api_calls
            + self.upload_calls
            + self.file_poll_calls
            + self.file_delete_calls
        )

    @property
    def budgeted_api_requests(self) -> int:
        """Count analysis requests subject to the configured request cap."""
        return self.api_calls + self.upload_calls + self.file_poll_calls

    def _reserve_api_request(self) -> None:
        """Reject an analysis request when its configured budget is exhausted."""
        if self.budgeted_api_requests >= self.max_api_calls:
            raise RuntimeError("Gemini API-call limit reached.")

    def usage_report(self) -> dict[str, Any]:
        """Return transparent API usage and analysis statistics."""
        return {
            "provider": "Google Gemini",
            "model": self.model,
            "enabled": self.enabled,
            "available": self.available,
            "api_calls": self.api_calls,
            "upload_calls": self.upload_calls,
            "file_poll_calls": self.file_poll_calls,
            "file_delete_calls": self.file_delete_calls,
            "budgeted_api_requests": self.budgeted_api_requests,
            "total_api_requests": self.total_api_requests,
            "successful_analyses": self.successful_analyses,
            "cached_analyses": self.cached_analyses,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "errors": self.errors,
            "cleanup_errors": self.cleanup_errors,
            "responses_without_usage": self.responses_without_usage,
            "max_api_calls": self.max_api_calls,
            "max_file_size_mb": self.max_file_size_mb,
            "estimated_cost_usd": self._estimated_cost_usd(),
        }

    def _estimated_cost_usd(self) -> float | None:
        """Price recorded tokens from MODEL_PRICING_USD_PER_MTOK, if set.

        The variable holds ``model=input/output`` pairs separated by commas.
        Rates change, so none are built in.
        """
        for entry in os.getenv("MODEL_PRICING_USD_PER_MTOK", "").split(","):
            model, separator, rates = entry.strip().partition("=")
            if not separator or model.strip() != self.model:
                continue
            try:
                input_rate, output_rate = (float(x) for x in rates.split("/"))
            except ValueError:
                return None
            return (
                self.input_tokens * input_rate + self.output_tokens * output_rate
            ) / 1_000_000
        return None

    def _record_usage(self, response: Any) -> None:
        metadata = getattr(response, "usage_metadata", None)
        try:
            self._add_tokens(metadata)
        except (AttributeError, TypeError, ValueError):
            # Keep the answer, but report that the totals are incomplete.
            self.responses_without_usage += 1

    def _add_tokens(self, metadata: Any) -> None:
        if metadata is None:
            raise ValueError("The response has no usage metadata.")

        prompt_tokens = int(
            getattr(metadata, "prompt_token_count", 0) or 0
        )
        output_tokens = int(
            getattr(metadata, "candidates_token_count", 0) or 0
        )
        # Thinking tokens are billed as output but reported separately.
        output_tokens += int(
            getattr(metadata, "thoughts_token_count", 0) or 0
        )
        total_tokens = int(
            getattr(metadata, "total_token_count", 0) or 0
        )

        self.input_tokens += prompt_tokens
        self.output_tokens += output_tokens
        self.total_tokens += total_tokens or (
            prompt_tokens + output_tokens
        )

    @staticmethod
    def _load_json_object(response: Any) -> dict[str, Any]:
        """Return the response's JSON object, tolerating a Markdown fence."""
        response_text = getattr(response, "text", None)

        if not response_text:
            raise ValueError("Gemini returned an empty response.")

        cleaned = response_text.strip()

        if cleaned.startswith("```"):
            lines = cleaned.splitlines()

            if lines and lines[0].startswith("```"):
                lines = lines[1:]

            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]

            cleaned = "\n".join(lines).strip()

        result = json.loads(cleaned)

        if not isinstance(result, dict):
            raise ValueError("Gemini response must be a JSON object.")

        return result

    @staticmethod
    def _parse_response(
        response: Any,
        expected_asset_type: str,
        duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Parse and validate Gemini's structured creative observations."""
        result = GeminiCreativeAnalyzer._load_json_object(response)

        asset_type = result.get("asset_type")

        if asset_type not in {"image", "video"}:
            raise ValueError("Invalid or missing asset_type.")

        if asset_type != expected_asset_type:
            raise ValueError(
                f"Expected {expected_asset_type} analysis, "
                f"received {asset_type}."
            )

        observations = result.get("observations")

        if not isinstance(observations, list):
            raise ValueError("Gemini observations must be a list.")

        for index, observation in enumerate(observations):
            if not isinstance(observation, dict):
                raise ValueError(
                    f"Observation {index} must be an object."
                )

            for field in ("detail", "relevance"):
                if not isinstance(observation.get(field), str):
                    raise ValueError(
                        f"Observation {index} has invalid {field}."
                    )

                if not observation[field].strip():
                    raise ValueError(
                        f"Observation {index} has empty {field}."
                    )

            confidence = observation.get("confidence")

            if (
                isinstance(confidence, bool)
                or not isinstance(confidence, (int, float))
                or not math.isfinite(confidence)
                or not 0 <= confidence <= 1
            ):
                raise ValueError(
                    f"Observation {index} confidence must be between 0 and 1."
                )

            timestamp = observation.get("timestamp")

            if "timestamp" not in observation:
                raise ValueError(
                    f"Observation {index} is missing timestamp."
                )

            timestamp = observation["timestamp"]

            if expected_asset_type == "video":
                if (
                    isinstance(timestamp, bool)
                    or not isinstance(timestamp, (int, float))
                    or not math.isfinite(timestamp)
                    or timestamp < 0
                ):
                    raise ValueError(
                        f"Video observation {index} requires a finite, "
                        "non-negative timestamp in seconds."
                    )
                if (
                    duration_seconds is not None
                    and timestamp > duration_seconds + 0.5
                ):
                    raise ValueError(
                        f"Video observation {index} cites {timestamp}s, past "
                        f"the {duration_seconds:.1f}s end of the asset."
                    )
            elif timestamp is not None:
                raise ValueError(
                    "Image observations must have a null timestamp."
                )

        for field in ("strengths", "weaknesses"):
            values = result.get(field, [])

            if not isinstance(values, list) or not all(
                isinstance(value, str) for value in values
            ):
                raise ValueError(f"Gemini {field} must be a list of strings.")

        suggested_test = result.get("suggested_test")

        if suggested_test is not None:
            if not isinstance(suggested_test, dict):
                raise ValueError("suggested_test must be an object or null.")

            for field in ("element", "proposed_change", "reason"):
                if not isinstance(suggested_test.get(field), str):
                    raise ValueError(
                        f"suggested_test has invalid {field}."
                    )

                if not suggested_test[field].strip():
                    raise ValueError(
                        f"suggested_test has empty {field}."
                    )

            if not observations:
                raise ValueError(
                    "suggested_test has no supporting observation."
                )

            if _makes_performance_claim(
                *(suggested_test[field] for field in
                  ("element", "proposed_change", "reason"))
            ):
                raise ValueError(
                    "suggested_test asserts performance the asset cannot show."
                )

        return result

    @staticmethod
    def _parse_requirement_response(
        response: Any,
        expected_asset_type: str,
        window_seconds: tuple[float, float] | None,
    ) -> dict[str, Any]:
        """Validate one placement-requirement verdict."""
        result = GeminiCreativeAnalyzer._load_json_object(response)
        verdict = result.get("requirement_met")
        if verdict not in {"yes", "no", "unclear"}:
            raise ValueError("requirement_met must be yes, no, or unclear.")

        confidence = result.get("confidence")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise ValueError("confidence must be between 0 and 1.")

        evidence = result.get("evidence")
        if not isinstance(evidence, list):
            raise ValueError("evidence must be a list.")
        if verdict != "unclear" and not evidence:
            raise ValueError("A yes or no verdict needs visible evidence.")

        for index, item in enumerate(evidence):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("detail"), str)
                or not item["detail"].strip()
            ):
                raise ValueError(f"evidence {index} needs a detail.")
            timestamp = item.get("timestamp")
            if expected_asset_type == "image":
                if timestamp is not None:
                    raise ValueError("Image evidence must have a null timestamp.")
                continue
            if (
                isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp)
                or timestamp < 0
            ):
                raise ValueError(f"Video evidence {index} needs a timestamp.")
            if window_seconds is not None and not (
                window_seconds[0] - 0.25 <= timestamp <= window_seconds[1] + 0.25
            ):
                raise ValueError(
                    f"Video evidence {index} is outside the played window."
                )
        return {
            "requirement_met": verdict,
            "evidence": [
                {"detail": item["detail"].strip(), "timestamp": item["timestamp"]}
                for item in evidence
            ],
            "confidence": confidence,
        }

    @staticmethod
    def _sha256(path: Path) -> str:
        """Calculate a content hash without loading the whole file."""
        digest = hashlib.sha256()

        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)

        return digest.hexdigest()

    def _error_result(
        self,
        status: str,
        path: Path,
        message: str,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "asset": path.name,
            "model": self.model,
            "analysis": None,
            "error": message,
        }

    @staticmethod
    def _error_kind(exc: Exception) -> str:
        """Classify a failure for reports and for the router."""
        code, text = getattr(exc, "code", None), str(exc)
        # Google reports a bad key as HTTP 400, unlike other bad requests.
        if code == 401 or re.search(
            r"API_KEY_INVALID|API key (?:not valid|expired)", text, re.IGNORECASE
        ):
            return "invalid_key"
        if code == 429:
            return "rate_limit"
        if code in (403, 404):
            return "model_unavailable"
        if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
            return "timeout"
        if isinstance(code, int):
            return "api_error"
        if isinstance(exc, ValueError):
            return "invalid_response"
        if isinstance(exc, OSError) or type(exc).__module__.startswith("httpx"):
            return "network"
        return "other"

    @staticmethod
    def _is_retryable_error(exc: Exception) -> bool:
        """Retry only transient HTTP and network failures."""
        retryable_status_codes = {408, 429, 500, 502, 503, 504}
        status_code = getattr(exc, "code", None)

        # A daily quota resets hours later, so a retry only wastes time.
        if re.search(r"per\s?day", str(exc), re.I):
            return False

        if status_code is not None:
            try:
                return int(status_code) in retryable_status_codes
            except (TypeError, ValueError):
                return False

        if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
            return True

        exception_name = type(exc).__name__.lower()
        exception_module = type(exc).__module__.lower()

        if exception_module.startswith("httpx"):
            return any(
                term in exception_name
                for term in ("timeout", "connect", "network", "transport")
            )

        return False

    def _with_retries(self, counter: str, call: Callable[[], Any]) -> Any:
        """Run one API request, retrying transient failures within the cap."""
        for attempt in range(self.max_retries + 1):
            self._reserve_api_request()
            setattr(self, counter, getattr(self, counter) + 1)
            try:
                return call()
            except Exception as exc:
                if (
                    not self._is_retryable_error(exc)
                    or attempt >= self.max_retries
                ):
                    raise
                delay = self._retry_delay(exc, attempt)
                if self.notify is not None:
                    self.notify(f"{self._describe_error(exc)[:200]} Retrying in {delay:.0f}s.")
                time.sleep(delay)
        raise RuntimeError("Gemini request failed without an exception.")

    @staticmethod
    def _retry_delay(exc: Exception, attempt: int) -> float:
        """Back off 1, 2, 4, 8 seconds, or as long as a rate limit asks.

        A wait over a minute usually means a daily quota, so it is not worth
        holding the run for; the retry then fails and the error is reported.
        """
        backoff = float(min(2 ** attempt, 8))
        match = re.search(r"retryDelay\W+(\d+(?:\.\d+)?)s", str(exc))
        return max(backoff, min(float(match.group(1)), 60.0)) if match else backoff

    def _generate_with_retries(self, contents: list[Any], config: Any) -> Any:
        return self._with_retries(
            "api_calls",
            lambda: self.client.models.generate_content(
                model=self.model, contents=contents, config=config,
            ),
        )

    def _wait_for_video(self, uploaded_file: Any) -> Any:
        """Wait only when Gemini has not already activated the video."""
        def get_state_name(file_object: Any) -> str:
            state = getattr(file_object, "state", None)
            return str(
                getattr(state, "name", state or "")
            ).upper().split(".")[-1]

        state_name = get_state_name(uploaded_file)

        if state_name == "ACTIVE":
            return uploaded_file

        if state_name == "FAILED":
            raise RuntimeError("Gemini video processing failed.")

        deadline = time.monotonic() + self.video_timeout_seconds

        while time.monotonic() < deadline:
            time.sleep(self.video_poll_interval_seconds)

            name = uploaded_file.name
            uploaded_file = self._with_retries(
                "file_poll_calls", lambda: self.client.files.get(name=name),
            )
            state_name = get_state_name(uploaded_file)

            if state_name == "ACTIVE":
                return uploaded_file

            if state_name == "FAILED":
                raise RuntimeError("Gemini video processing failed.")

        raise TimeoutError("Gemini video processing timed out.")

    def analyze_asset(
        self,
        asset_path: str | Path,
        context: str | None = None,
    ) -> dict[str, Any]:
        """Describe one image or video. No API call occurs unless enabled."""

        def parse(
            response: Any, asset_type: str, duration: float | None,
        ) -> dict[str, Any]:
            return self._parse_response(response, asset_type, duration)

        return self._run(
            asset_path,
            prompt=CREATIVE_ANALYSIS_PROMPT,
            schema=CREATIVE_ANALYSIS_SCHEMA,
            context=context,
            parse=parse,
        )

    def verify_requirement(
        self,
        asset_path: str | Path,
        requirement: str,
        window_ms: tuple[int, int] | None = None,
        context: str | None = None,
    ) -> dict[str, Any]:
        """Ask whether one delivered asset satisfies a signed requirement."""
        window = (
            (window_ms[0] / 1000, window_ms[1] / 1000)
            if window_ms is not None
            else None
        )
        details = [f"Requirement: {requirement}"]
        if window is not None:
            details.append(
                f"Playback window served: {window[0]:.3f}s to {window[1]:.3f}s "
                f"({window[1] - window[0]:.3f}s long)."
            )
        if context:
            details.append(context)

        def parse(
            response: Any, asset_type: str, duration: float | None,
        ) -> dict[str, Any]:
            bounds = window
            if bounds is None and duration is not None:
                bounds = (0.0, duration)
            return self._parse_requirement_response(response, asset_type, bounds)

        return self._run(
            asset_path,
            prompt=CREATIVE_REQUIREMENT_PROMPT,
            schema=CREATIVE_REQUIREMENT_SCHEMA,
            context="\n".join(details),
            parse=parse,
        )

    def _read_saved(self, cache_key: str) -> dict[str, Any] | None:
        if self.cache_dir is None:
            return None
        path = self._saved_path(cache_key)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (
            isinstance(saved, dict)
            and saved.get("cache_key") == cache_key
            and isinstance(saved.get("result"), dict)
            and saved["result"].get("status") == "success"
        ):
            return saved["result"]
        return None

    def _save(self, cache_key: str, result: dict[str, Any]) -> None:
        if self.cache_dir is None:
            return
        path = self._saved_path(cache_key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(
                    {"cache_key": cache_key, "result": result},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            os.replace(temporary, path)
        except OSError as exc:
            # A cache write failure must not lose a paid-for analysis.
            self.last_error = self._describe_error(exc)

    def _saved_path(self, cache_key: str) -> Path:
        assert self.cache_dir is not None
        digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _run(
        self,
        asset_path: str | Path,
        *,
        prompt: str,
        schema: dict[str, Any],
        context: str | None,
        parse: Callable[[Any, str, float | None], dict[str, Any]],
    ) -> dict[str, Any]:
        """Run one validated, cached, structured request about an asset."""

        path = Path(asset_path)

        if not self.available:
            return self._error_result(
                "disabled",
                path,
                "Gemini analysis is disabled or unavailable.",
            )

        if not path.is_file():
            return self._error_result(
                "skipped",
                path,
                "Asset file does not exist.",
            )

        extension = path.suffix.lower()
        mime_type = (
            self.IMAGE_TYPES.get(extension)
            or self.VIDEO_TYPES.get(extension)
        )

        if mime_type is None:
            return self._error_result(
                "skipped",
                path,
                "Unsupported creative asset format.",
            )

        expected_asset_type = (
            "image" if extension in self.IMAGE_TYPES else "video"
        )

        try:
            file_size = path.stat().st_size
        except OSError as exc:
            return self._error_result(
                "error",
                path,
                f"Unable to read asset metadata: {exc}",
            )

        max_file_size = self.max_file_size_mb * 1024 * 1024

        if file_size > max_file_size:
            return self._error_result(
                "skipped",
                path,
                (
                    f"Asset exceeds the configured "
                    f"{self.max_file_size_mb} MB file-size limit."
                ),
            )

        uploaded_file = None

        try:
            content_hash = self._sha256(path)
            prompt_hash = hashlib.sha256(
                json.dumps([prompt, schema, context], sort_keys=True).encode(
                    "utf-8"
                )
            ).hexdigest()

            cache_key = ":".join(
                (
                    self.model,
                    expected_asset_type,
                    mime_type,
                    prompt_hash,
                    content_hash,
                )
            )

            cached_result = self._cache.get(cache_key) or self._read_saved(
                cache_key
            )

            if cached_result is not None:
                self.cached_analyses += 1

                return {
                    **cached_result,
                    "asset": path.name,
                    "cached": True,
                }

            if self.replay_only:
                return self._error_result(
                    "skipped",
                    path,
                    "No saved response for this asset; replay makes no calls.",
                )

            if self.budgeted_api_requests >= self.max_api_calls:
                return self._error_result(
                    "skipped",
                    path,
                    "Gemini API-call limit reached.",
                )

            from google.genai import types

            if expected_asset_type == "image":
                image_part = types.Part.from_bytes(
                    data=path.read_bytes(),
                    mime_type=mime_type,
                )
                contents = [prompt, image_part]

            else:
                uploaded_file = self._with_retries(
                    "upload_calls", lambda: self.client.files.upload(file=str(path)),
                )

                self.last_uploaded_file = uploaded_file.name

                uploaded_file = self._wait_for_video(uploaded_file)
                contents = [prompt, uploaded_file]

            if context:
                contents.append(context)

            duration = (
                mp4_duration_seconds(path)
                if expected_asset_type == "video"
                else None
            )
            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=self.max_output_tokens,
            )

            # One re-ask covers a malformed answer; a second one is an error.
            for attempt in range(2):
                response = self._generate_with_retries(
                    contents=contents,
                    config=config,
                )
                self._record_usage(response)
                try:
                    analysis = parse(response, expected_asset_type, duration)
                    break
                except ValueError:
                    if attempt:
                        raise

            result = {
                "status": "success",
                "asset": path.name,
                "model": self.model,
                # Google can route one model name to another, so keep the
                # version that actually answered.
                "served_model": _text_or_none(response, "model_version"),
                "response_id": _text_or_none(response, "response_id"),
                "asset_sha256": content_hash,
                "analysis": analysis,
                "error": None,
                "cached": False,
            }

            self._cache[cache_key] = result
            self._save(cache_key, result)
            self.successful_analyses += 1

            return result

        except Exception as exc:
            self.errors += 1
            self.last_error = self._describe_error(exc)
            code = getattr(exc, "code", None)

            return {
                **self._error_result("error", path, self.last_error),
                "error_code": code if isinstance(code, int) else None,
                "error_kind": self._error_kind(exc),
            }

        finally:
            if uploaded_file is not None:
                try:
                    # Cleanup is counted but is never blocked by the request cap.
                    self.file_delete_calls += 1
                    self.client.files.delete(name=uploaded_file.name)
                except Exception:
                    self.cleanup_errors += 1
