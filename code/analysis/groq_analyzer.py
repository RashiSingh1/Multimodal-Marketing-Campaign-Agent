"""Use a Groq model for the evidence agent, through Groq's chat API.

The evidence agent speaks the google-genai types. ``GroqClient`` translates them
to Groq's OpenAI-style messages and back, so the agent loop, the tools, and the
checks are the same for both providers. Only the standard library is used.

Images need a model that can see them. Groq has no video input, so a video is
reported as not inspected and nothing is said about it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from analysis.creative_analyzer import GeminiCreativeAnalyzer

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
GROQ_URL = "https://api.groq.com/openai/v1"
_SEES_IMAGES = ("qwen/qwen3.8", "meta-models/muse-spark")


class GroqError(Exception):
    """An error answer from Groq, with its HTTP status in ``code``."""

    def __init__(self, code: int, message: str, bad_tool_call: bool = False) -> None:
        super().__init__(f"{code} {message}")
        self.code, self.bad_tool_call = code, bad_tool_call


class GroqClient:
    """The one method of the google-genai client that the evidence agent uses."""

    def __init__(self, api_key: str, timeout: int, base_url: str = GROQ_URL) -> None:
        self._key, self._timeout, self._url = api_key, timeout, base_url.rstrip("/")
        self.models = self
        self.notify: Callable[[str], None] | None = None
        self._temperature = 0.2
        self._ready_at = 0.0

    def generate_content(self, model: str, contents: Any, config: Any) -> Any:
        body: dict[str, Any] = {
            "model": model, "messages": to_messages(contents, config),
            "temperature": self._temperature,
        }
        if model.startswith("qwen/"):
            body |= {"reasoning_effort": "low", "reasoning_format": "hidden"}
        elif model.startswith("openai/gpt-oss"):
            body |= {"reasoning_effort": "low", "include_reasoning": False}
        if config.tools:
            body["tools"] = [
                {"type": "function", "function": {
                    "name": f.name, "description": f.description,
                    "parameters": f.parameters_json_schema}}
                for tool in config.tools for f in tool.function_declarations
            ]
            body["tool_choice"] = "required"
        elif config.response_mime_type == "application/json":
            body["response_format"] = {"type": "json_object"}

        wait = self._ready_at - time.monotonic()
        if wait > 0:
            if self.notify is not None:
                self.notify(f"waiting {wait:.0f}s for Groq's tokens-per-minute limit")
            time.sleep(wait)
        try:
            data, headers = self._post("/chat/completions", body)
        except GroqError as exc:
            # Groq advises another temperature after a malformed tool call.
            self._temperature = 0.5 if exc.bad_tool_call else 0.2
            raise
        self._temperature = 0.2
        used = (data.get("usage") or {}).get("total_tokens") or 0
        left = headers.get("x-ratelimit-remaining-tokens")
        if left is not None and left.isdigit() and int(left) < used * 1.3:
            self._ready_at = time.monotonic() + min(
                seconds(headers.get("x-ratelimit-reset-tokens", "")), 65.0)
        return to_response(data)

    def _post(self, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        request = Request(
            self._url + path, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                     "User-Agent": "orchestrate-campaign-agent/1.0"},
        )
        try:
            with urlopen(request, timeout=self._timeout) as reply:
                return json.loads(reply.read()), reply.headers
        except HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                error = json.loads(text)["error"]
                message = str(error.get("message") or text)
                bad = "failed_generation" in error or error.get("code") == "tool_use_failed"
            except (ValueError, KeyError, TypeError, AttributeError):
                message, bad = text[:300], False
            wait = exc.headers.get("retry-after")
            if wait:
                message += f" retryDelay: {wait}s"
            raise GroqError(exc.code, message, bad) from None


class GroqAnalyzer(GeminiCreativeAnalyzer):
    """Same limits, counters, and checks as the Gemini analyzer, using Groq."""

    provider = "Groq"

    def __init__(self, model: str | None = None, *, cache_dir: str | Path | None = None) -> None:
        # Replay mode keeps the parent from opening a Gemini client.
        super().__init__(
            model or os.getenv("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL,
            cache_dir=cache_dir, replay_only=True,
        )
        self.replay_only, self.enabled = False, True
        self.api_key = os.getenv("GROQ_API_KEY", "").strip()
        self.max_retries = max(self.max_retries, 4)
        if self.api_key:
            self.client = GroqClient(
                self.api_key, self.request_timeout_seconds,
                os.getenv("GROQ_BASE_URL", "").strip() or GROQ_URL,
            )

    def _run(self, asset_path: str | Path, **options: Any) -> dict[str, Any]:
        path = Path(asset_path)
        if path.suffix.lower() in self.VIDEO_TYPES:
            return self._error_result("skipped", path, "Groq cannot watch video.")
        if not self.model.startswith(_SEES_IMAGES):
            return self._error_result("skipped", path, f"{self.model} cannot see images.")
        return super()._run(path, **options)

    @staticmethod
    def _is_retryable_error(exc: Exception) -> bool:
        return getattr(exc, "bad_tool_call", False) or GeminiCreativeAnalyzer._is_retryable_error(exc)


# Translation -----------------------------------------------------------------------
def to_messages(contents: Any, config: Any) -> list[dict[str, Any]]:
    """Turn google-genai contents into chat messages."""
    messages: list[dict[str, Any]] = []
    if config.system_instruction:
        messages.append({"role": "system", "content": str(config.system_instruction)})
    if config.response_json_schema:
        messages.append({"role": "system", "content": "Reply with one JSON object that follows "
                         "this schema:\n" + json.dumps(config.response_json_schema)})
    loose = [item for item in contents if not hasattr(item, "parts")]
    if loose:
        messages.append({"role": "user", "content": [_block(item) for item in loose]})
    for turn in (item for item in contents if hasattr(item, "parts")):
        parts = turn.parts or []
        calls = [p.function_call for p in parts if p.function_call]
        replies = [p.function_response for p in parts if p.function_response]
        if calls:
            messages.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": c.id, "type": "function", "function": {
                    "name": c.name, "arguments": json.dumps(c.args or {}, ensure_ascii=False)}}
                for c in calls]})
        for reply in replies:
            messages.append({"role": "tool", "tool_call_id": reply.id,
                             "content": json.dumps(reply.response, ensure_ascii=False)})
        if not calls and not replies:
            messages.append({"role": "user", "content": "\n".join(p.text or "" for p in parts)})
    return messages


def _block(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"type": "text", "text": item}
    data = base64.b64encode(item.inline_data.data).decode("ascii")
    return {"type": "image_url",
            "image_url": {"url": f"data:{item.inline_data.mime_type};base64,{data}"}}


def to_response(data: dict[str, Any]) -> Any:
    """Return Groq's answer in the shape the evidence agent reads."""
    from google.genai import types

    message = data["choices"][0]["message"]
    calls = []
    for item in message.get("tool_calls") or ():
        try:
            arguments = json.loads(item["function"]["arguments"] or "{}")
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            raise GroqError(400, "The model wrote a tool call that is not valid JSON.", True)
        calls.append(types.FunctionCall(
            id=item["id"], name=item["function"]["name"], args=arguments))
    usage = data.get("usage")
    return SimpleNamespace(
        text=message.get("content"), function_calls=calls,
        model_version=data.get("model"), response_id=data.get("id"),
        candidates=[SimpleNamespace(content=types.Content(
            role="model", parts=[types.Part(function_call=c) for c in calls]))],
        usage_metadata=None if not usage else SimpleNamespace(
            prompt_token_count=usage.get("prompt_tokens"),
            candidates_token_count=usage.get("completion_tokens"),
            thoughts_token_count=0, total_token_count=usage.get("total_tokens")),
    )


def seconds(text: str) -> float:
    """Read Groq's durations, such as ``7.66s``, ``120ms`` or ``2m59.5s``."""
    unit = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    return sum(float(n) * unit[u] for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", text))


__all__ = ["DEFAULT_GROQ_MODEL", "GroqAnalyzer", "GroqClient", "GroqError"]
