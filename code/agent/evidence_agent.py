"""Let a model choose which evidence to gather, then check everything it says.

The model sees a request and a set of read-only tools. It decides which to call,
in what order, and when it has enough. Code runs each call, records it, and
validates the findings: every ID must have come from a tool in this session,
every number must appear in a tool result, and every ad must belong to the case.
Whatever fails is dropped and logged.

Findings never reach the allocator. They add creative recommendations, tests,
cited claims, and review questions to a plan whose budget is already final.

Finished investigations are saved, one file per case, so a scored run can be
repeated and audited without calling the model again.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from agent.prompts import (
    CREATIVE_QUESTION_PROMPT,
    CREATIVE_QUESTION_SCHEMA,
    EVIDENCE_AGENT_PROMPT,
    EVIDENCE_TOOLS,
)
from analysis.creative_analyzer import (
    GeminiCreativeAnalyzer,
    _makes_performance_claim,
    _text_or_none,
)
from analysis.creative_clearance import media_files
from analysis.metrics import MetricAnalysis
from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from decision.constraints import assess_placement_constraints

RUNS_DIR = Path(__file__).resolve().parents[1] / "evaluation" / "model_runs"
# Some models call one tool per turn, so this leaves room for two placements.
LAST_TOOL_TURN = 11
MAX_TURNS = 12
MAX_TOOL_CALLS = 30
_LISTS = ("evidence", "funding_views", "creative_recommendations", "tests", "issues")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_COUNTERS = ("api_calls", "upload_calls", "file_poll_calls", "file_delete_calls",
             "input_tokens", "output_tokens", "total_tokens", "errors",
             "cleanup_errors", "responses_without_usage")


class ToolInputError(ValueError):
    """The model asked for something outside this case. It is told why."""


@dataclass(frozen=True)
class Investigation:
    """One finished investigation. ``steps`` lists the calls the model chose."""

    case_id: str
    status: str
    model: str | None
    served_models: tuple[str, ...] = ()
    steps: tuple[Mapping[str, object], ...] = ()
    findings: Mapping[str, object] = field(default_factory=dict)
    rejected: tuple[str, ...] = ()
    usage: Mapping[str, int] = field(default_factory=dict)
    error: str | None = None
    fingerprint: str = ""
    provider: str = "Google Gemini"

    @property
    def used_model(self) -> bool:
        return self.status == "completed"

    def to_dict(self) -> dict[str, object]:
        return json.loads(json.dumps(self.__dict__, default=list, ensure_ascii=False))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Investigation:
        return cls(**{
            **data,
            **{name: tuple(data[name]) for name in ("served_models", "steps", "rejected")},
        })


class CaseTools:
    """Read-only views of one case. Every ID and number shown is remembered."""

    def __init__(
        self,
        request: MarketingRequest,
        evidence: CaseEvidence,
        metrics: MetricAnalysis,
        look: Callable[[Path, str], Mapping[str, object]] | None = None,
    ) -> None:
        self.request, self.evidence, self.metrics, self.look = request, evidence, metrics, look
        self.ids: set[str] = {request.case_id}
        self.numbers: set[str] = set()
        self.constraints = assess_placement_constraints(request, evidence, metrics)
        self.placements = {(p.scope_id, p.ad_variant_id): p for p in metrics.placements}
        self.scopes = {str(s.scope["scope_id"]): s for s in evidence.scopes}
        self.ads = {str(ad["ad_id"]): ad for ad in evidence.campaign_ads}
        self.deliveries = {
            str(d.delivery["delivery_id"]): d
            for group in (*(s.deliveries for s in evidence.scopes), evidence.peer_deliveries,
                          *(c.deliveries for c in evidence.comparisons))
            for d in group
        }
        self.remember({"question": request.question, "constraints": {
            k: v for k, v in request.constraints.items() if not isinstance(v, tuple)}})

    def run(self, name: str, arguments: Mapping[str, object]) -> dict[str, object]:
        spec = next((t for t in EVIDENCE_TOOLS if t["name"] == name), None)
        if spec is None or name == "submit_findings":
            raise ToolInputError(f"There is no tool named {name!r}.")
        wanted = set(spec["schema"]["properties"])
        if set(arguments) != wanted or not all(isinstance(v, str) for v in arguments.values()):
            raise ToolInputError(f"{name} takes these text arguments: {sorted(wanted) or 'none'}.")
        result = getattr(self, f"_{name}")(**arguments)
        self.remember(result)
        return result

    def remember(self, value: object) -> None:
        """Collect the IDs and numbers that findings may use."""
        text = json.dumps(value, default=str, ensure_ascii=False)
        self.ids.update(re.findall(r"\b[a-z]+(?:-[a-z]+)*_[0-9]+\b", text))
        self.numbers.update(_canonical(n) for n in _NUMBER.findall(text))

    # Tools ---------------------------------------------------------------------
    def _list_placements(self) -> dict[str, object]:
        return {
            "as_of": self.request.as_of,
            "scopes": [
                {
                    **{k: v for k, v in s.scope.items() if v is not None and k != "case_id"},
                    "eligible": s.scope.get("eligible") in (1, True),
                    "ads": [{"ad_id": d.ad["ad_id"], "delivery_id": d.delivery["delivery_id"],
                             "delivery_date": d.delivery["delivery_date"]} for d in s.deliveries],
                } for s in self.evidence.scopes
            ],
            "comparison_ids": sorted({c.comparison_id for c in self.metrics.comparisons}),
            "peer_ads": [
                {"ad_id": ad["ad_id"], "brand": ad.get("brand")}
                for ad in self.evidence.campaign_ads if str(ad.get("ad_source")).lower() == "peer"
            ],
            "peer_deliveries": [d.delivery["delivery_id"] for d in self.evidence.peer_deliveries],
        }

    def _get_campaign_brief(self) -> dict[str, object]:
        return {"campaign_id": self.evidence.brief.campaign_id, "brief": self.evidence.brief.text}

    def _get_performance(self, scope_id: str, ad_id: str) -> dict[str, object]:
        item = self._placement(scope_id, ad_id)
        return {
            "objective": self.request.objective,
            "qualifying_outcome": self.request.success_event,
            "spend_usd": item.measured_spend_usd,
            "outcome_count": item.outcome_count,
            "primary": item.primary.to_dict(),
            "secondary": item.secondary.to_dict(),
            "deliveries": [
                {"delivery_id": key, "outcomes": self._reports(self.deliveries[key].outcomes),
                 "secondary": self._reports(self.deliveries[key].secondary_reports)}
                for key in item.delivery_ids
            ],
        }

    def _get_report_history(self, delivery_id: str) -> dict[str, object]:
        item = self.deliveries.get(delivery_id)
        if item is None:
            raise ToolInputError(f"{delivery_id} is not in this case.")
        return {
            "delivery": dict(item.delivery),
            "scope": {k: v for k, v in item.scope.items() if v is not None},
            "outcomes": self._reports(item.outcomes),
            "secondary": self._reports(item.secondary_reports),
        }

    def _get_signed_terms(self, scope_id: str, ad_id: str) -> dict[str, object]:
        scope = self._scope(scope_id)
        cutoff = self.request.as_of.isoformat()
        notes = sorted(
            (dict(n) for n in scope.ad_limits if str(n["ad_id"]) == ad_id),
            key=lambda n: (str(n["effective_on"]), str(n["reported_on"])),
        )
        active = [n for n in notes if max(str(n["effective_on"]), str(n["reported_on"])) <= cutoff]
        for note in notes:
            note["state"] = (
                "in force" if active and note is active[-1]
                else "replaced" if note in active else "not yet in force"
            )
        return {"scope_cap_usd": scope.scope.get("max_spend_usd"), "notes": notes,
                "comment": None if notes else "No placement note exists for this ad and scope."}

    def _get_comparison(self, comparison_id: str) -> dict[str, object]:
        item = next((c for c in self.metrics.comparisons if c.comparison_id == comparison_id), None)
        if item is None:
            raise ToolInputError(f"{comparison_id} is not in this case.")
        return {
            "comparison_id": comparison_id,
            "completed": item.completed,
            "arms": [
                {
                    "arm_id": arm.arm_id,
                    "primary": arm.primary.to_dict(),
                    "secondary": arm.secondary.to_dict(),
                    "design": [
                        {k: row.get(k) for k in ("ad_id", "delivery_id", "assignment_method",
                                                 "changed_element", "held_fixed")}
                        for row in arm.assignments
                    ],
                } for arm in item.arms
            ],
        }

    def _get_ad(self, ad_id: str) -> dict[str, object]:
        ad = self._ad(ad_id)
        return {k: ad.get(k) for k in ("ad_id", "ad_source", "brand", "ad_copy", "cta", "media_paths")}

    def _get_video_segments(self, scope_id: str, ad_id: str) -> dict[str, object]:
        item = self._placement(scope_id, ad_id)
        rows = [dict(s.record) for key in item.delivery_ids for s in self.deliveries[key].video_segments]
        return {"segments": rows, "comment": None if rows else "No segment report exists."}

    def _inspect_creative(self, ad_id: str, question: str) -> dict[str, object]:
        self._ad(ad_id)
        files = media_files(self.evidence, ad_id)
        if not files:
            return {"ad_id": ad_id, "comment": "This ad has no image or video. Use get_ad."}
        if self.look is None:
            return {"ad_id": ad_id, "comment": "Visual inspection is unavailable. Do not describe the asset."}
        seen = []
        for path in files[:4]:
            seen.append({"asset": path.name, **self.look(path, question)})
        return {"ad_id": ad_id, "assets_in_ad": len(files), "inspected": seen}

    def _check_funding(self, scope_id: str, ad_id: str) -> dict[str, object]:
        self._placement(scope_id, ad_id)
        rule = self.constraints[(scope_id, ad_id)]
        return {
            "scope_id": scope_id, "ad_id": ad_id, "fundable": rule.fundable,
            "blocked_by": [r.replace("_", " ") for r in rule.reasons],
            "spend_cap_usd": rule.max_allocation_usd,
        }

    # Lookups ---------------------------------------------------------------------
    def _reports(self, reports) -> list[dict[str, object]]:
        return [
            {**{k: v for k, v in r.record.items() if v is not None and k != "delivery_id"},
             "state": "final" if r.settled_as_of else "open"}
            for r in sorted(reports, key=lambda r: str(r.record.get("reported_on")))
        ]

    def _scope(self, scope_id: str):
        if scope_id not in self.scopes:
            raise ToolInputError(f"{scope_id} is not in this case. Scopes: {sorted(self.scopes)}.")
        return self.scopes[scope_id]

    def _placement(self, scope_id: str, ad_id: str):
        self._scope(scope_id)
        if (scope_id, ad_id) not in self.placements:
            raise ToolInputError(f"{ad_id} did not run in {scope_id}.")
        return self.placements[(scope_id, ad_id)]

    def _ad(self, ad_id: str) -> Mapping[str, object]:
        if ad_id not in self.ads:
            raise ToolInputError(f"{ad_id} is not in this campaign.")
        return self.ads[ad_id]


class EvidenceAgent:
    """Run the model's tool loop for one case at a time."""

    def __init__(
        self,
        analyzer: GeminiCreativeAnalyzer | None = None,
        runs_dir: str | Path | None = None,
    ) -> None:
        self.analyzer = analyzer
        self.runs_dir = Path(runs_dir) if runs_dir else RUNS_DIR

    def saved(self, request: MarketingRequest, evidence: CaseEvidence) -> Investigation | None:
        """Return a finished investigation of exactly this request and evidence."""
        path = self.runs_dir / f"{request.case_id}.json"
        try:
            found = Investigation.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        current = case_fingerprint(request, evidence)
        return found if found.used_model and found.fingerprint == current else None

    def investigate(
        self, request: MarketingRequest, evidence: CaseEvidence, metrics: MetricAnalysis,
    ) -> Investigation:
        """Return saved findings, or let the model gather them now."""
        done = self.saved(request, evidence)
        if done is not None:
            return done
        if self.analyzer is None or not self.analyzer.available:
            return Investigation(request.case_id, "not_run", None,
                                 error="No model was available. Fixed evidence steps were used.")
        before = {name: getattr(self.analyzer, name) for name in _COUNTERS}
        steps: list[dict[str, object]] = []
        served: list[str] = []
        try:
            findings, rejected = self._loop(request, evidence, metrics, steps, served)
            status, error = "completed", None
        except Exception as exc:  # A failed investigation must not cost the plan.
            findings, rejected = {}, []
            status, error = "failed", self.analyzer._describe_error(exc)
            self.analyzer.errors += 1
            self.analyzer.last_error = error
        result = Investigation(
            request.case_id, status, self.analyzer.model, tuple(dict.fromkeys(served)),
            tuple(steps), findings, tuple(rejected),
            {name: getattr(self.analyzer, name) - before[name] for name in _COUNTERS},
            error, case_fingerprint(request, evidence), self.analyzer.provider,
        )
        if result.used_model:
            self._save(result)
        return result

    def _loop(self, request, evidence, metrics, steps, served):
        from google.genai import types

        tools = CaseTools(request, evidence, metrics, self._look)
        config = types.GenerateContentConfig(
            system_instruction=EVIDENCE_AGENT_PROMPT.strip(),
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(
                    name=t["name"], description=t["description"],
                    parameters_json_schema=t["schema"],
                ) for t in EVIDENCE_TOOLS
            ])],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="ANY")
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents: list[Any] = [types.Content(
            role="user", parts=[types.Part.from_text(text=(
                f"{_opening(request)}\n\nYou have {LAST_TOOL_TURN - 1} turns for evidence. "
                "Call every tool you already know you need in the same turn, for all "
                "placements at once."
            ))]
        )]
        retried = False
        calls_made = 0
        for turn in range(1, MAX_TURNS + 1):
            if turn == LAST_TOOL_TURN:
                config = config.model_copy(update={"tool_config": types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(
                        mode="ANY", allowed_function_names=["submit_findings"]))})
            response = self.analyzer._generate_with_retries(contents, config)
            self.analyzer._record_usage(response)
            name = _text_or_none(response, "model_version")
            if name:
                served.append(name)
            calls = list(response.function_calls or ())
            if not calls:
                raise ValueError("The model stopped without submitting findings.")
            # Send the model's own turn back unchanged: it can carry signatures
            # that later turns need.
            contents.append(response.candidates[0].content)
            if self.analyzer.notify is not None:
                self.analyzer.notify(f"step {turn}: {', '.join(c.name for c in calls)}")
            replies = []
            for call in calls:
                arguments = dict(call.args or {})
                if call.name == "submit_findings":
                    findings, rejected = check_findings(arguments, tools)
                    if rejected and not retried and turn < MAX_TURNS:
                        retried = True
                        output: dict[str, object] = {
                            "accepted": False, "problems": rejected[:12],
                            "next": "Fix or remove these items, then submit again.",
                        }
                        steps.append({"turn": turn, "tool": call.name, "ok": False,
                                      "problems": rejected[:12]})
                    else:
                        steps.append({"turn": turn, "tool": call.name, "ok": True})
                        return findings, rejected
                else:
                    calls_made += 1
                    try:
                        if calls_made > MAX_TOOL_CALLS:
                            raise ToolInputError("Tool limit reached. Submit your findings now.")
                        output = {"result": _plain(tools.run(call.name, arguments))}
                        ok = True
                    except ToolInputError as exc:
                        output, ok = {"error": str(exc)}, False
                    steps.append({
                        "turn": turn, "tool": call.name, "arguments": _plain(arguments), "ok": ok,
                        **({} if ok else {"error": output["error"]}),
                        **({"seen": output["result"].get("inspected")}
                           if ok and call.name == "inspect_creative" else {}),
                    })
                replies.append(types.Part(function_response=types.FunctionResponse(
                    id=getattr(call, "id", None), name=call.name, response=output,
                )))
            contents.append(types.Content(role="user", parts=replies))
        raise ValueError(f"No findings after {MAX_TURNS} turns.")

    def _look(self, path: Path, question: str) -> dict[str, object]:
        """Ask the model about the real asset. Never invent a view of it."""

        def parse(response, asset_type: str, duration: float | None) -> dict[str, Any]:
            data = GeminiCreativeAnalyzer._load_json_object(response)
            if not isinstance(data.get("answer"), str) or not isinstance(data.get("settled"), bool):
                raise ValueError("The visual answer is incomplete.")
            for item in data.get("observations") or ():
                stamp = item.get("timestamp") if isinstance(item, dict) else "?"
                if not isinstance(item, dict) or not str(item.get("detail") or "").strip():
                    raise ValueError("An observation has no detail.")
                if asset_type == "image" and stamp is not None:
                    raise ValueError("An image observation has a timestamp.")
                if asset_type == "video" and not (
                    isinstance(stamp, (int, float)) and not isinstance(stamp, bool)
                    and 0 <= stamp <= (duration or stamp) + 0.5
                ):
                    raise ValueError("A video observation has no valid timestamp.")
            return data

        result = self.analyzer._run(
            path, prompt=CREATIVE_QUESTION_PROMPT, schema=CREATIVE_QUESTION_SCHEMA,
            context=f"Question: {question}", parse=parse,
        )
        if result.get("status") != "success":
            return {"unavailable": result.get("error") or "Inspection failed.",
                    "comment": "Do not describe this asset."}
        return dict(result["analysis"])

    def _save(self, result: Investigation) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        path = self.runs_dir / f"{result.case_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            encoding="utf-8", newline="\n",
        )
        os.replace(temporary, path)


# Validation ------------------------------------------------------------------------
def check_findings(raw: Mapping[str, object], tools: CaseTools) -> tuple[dict[str, object], list[str]]:
    """Keep only findings that the session's tool results support."""
    raw = _plain(raw)
    kept: dict[str, object] = {
        "request_reading": str(raw.get("request_reading") or "").strip(),
        "clarifications": [str(q).strip() for q in raw.get("clarifications") or () if str(q).strip()][:5],
    }
    problems: list[str] = []
    for name in _LISTS:
        kept[name] = []
        items = raw.get(name)
        for index, item in enumerate(items if isinstance(items, list) else ()):
            issue = _problem(name, item, tools)
            if issue:
                problems.append(f"{name}[{index}]: {issue}")
            else:
                kept[name].append(item)
    return kept, problems


def _problem(name: str, item: object, tools: CaseTools) -> str | None:
    if not isinstance(item, dict):
        return "is not an object"
    ids = item.get("source_ids")
    if not isinstance(ids, list) or not ids:
        return "has no source_ids"
    unknown = [i for i in ids if i not in tools.ids]
    if unknown:
        return f"cites {unknown[0]!r}, which no tool returned"
    text = " ".join(str(v) for k, v in item.items() if k != "source_ids" and isinstance(v, (str, list)))
    bare = re.sub(r"\b[a-z]+(?:-[a-z]+)*_[0-9]+\b", " ", text)
    invented = [n for n in _NUMBER.findall(bare)
                if _canonical(n) not in tools.numbers and len(_canonical(n)) > 1]
    if invented:
        return f"uses the number {invented[0]}, which no tool returned"
    if name in ("funding_views", "tests"):
        key = str(item.get("scope_id")), str(item.get("ad_id"))
        if key not in tools.placements:
            return f"{key[1]} did not run in {key[0]}"
    if name in ("creative_recommendations", "tests"):
        if str(item.get("ad_id")) not in tools.ads:
            return f"{item.get('ad_id')} is not in this campaign"
        if _makes_performance_claim(*(str(v) for v in item.values())):
            return "claims a performance result the evidence cannot show"
    if name == "creative_recommendations" and not str(item.get("reference") or "").strip():
        return "has no reference to a line, image detail, or timestamp"
    return None


def case_fingerprint(request: MarketingRequest, evidence: CaseEvidence) -> str:
    """Identify the request, its records, and the instructions the model had."""
    ids = sorted(
        str(r.record["report_id"])
        for s in evidence.scopes for d in s.deliveries
        for r in (*d.outcomes, *d.secondary_reports)
    )
    parts = [dict(request.source_fields), ids, EVIDENCE_AGENT_PROMPT, EVIDENCE_TOOLS]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def _opening(request: MarketingRequest) -> str:
    return (
        f"Case: {request.case_id}\nEvidence cutoff: {request.as_of}\n"
        f"Decision deadline: {request.decision_deadline or 'not given'}\n"
        f"Budget: ${request.budget_usd}\nObjective: {request.objective}\n"
        f"Qualifying outcome: {request.success_event}\n"
        f"Limit: {request.secondary_metric} {request.secondary_operator} "
        f"{request.secondary_limit_pct}%\n\nClient request:\n{request.question}"
    )


def _canonical(number: str) -> str:
    text = number.replace(",", "")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _plain(value: Any) -> Any:
    """Convert records to JSON values."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


__all__ = ["CaseTools", "EvidenceAgent", "Investigation", "check_findings"]
