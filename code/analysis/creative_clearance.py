"""The creative approval gate. A placement that needs approval gets no budget
without it.

Two separate questions, answered in this order:

1. **Is there a signed approval?** The client's signed note in ``ad_limits`` is
   the only source of authority. It must name this scope and ad, be reported
   and effective by the cutoff, and be the latest revision. No model, person,
   or file in this project can create an approval that the note does not give.
2. **Does the served creative match the signed terms?** This is a question of
   fact about exact copy, CTA, asset bytes, and played window. Recorded
   inspections (``creative_evidence.json``) and live model verdicts answer it.
   A named person in ``human_clearances.json`` can confirm or overrule them.

Missing, conflicting, or contradicting evidence blocks funding. Missing and
conflicting evidence also asks for human review. ``decision/constraints.py``
applies the result as a hard rule that no proposal can bypass.

A named approved creative (``Placement approval requires ...``) is a catalog
lookup, not an AI judgment: exactly one delivered ad must match the name on
copy and media name.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from data.evidence_retriever import CaseEvidence, ScopeEvidence
from data.request_loader import MarketingRequest


EVIDENCE_PATH = Path(__file__).with_name("creative_evidence.json")
HUMAN_PATH = Path(__file__).with_name("human_clearances.json")

_HANDOFF = re.compile(
    r"^Signed trafficking handoff\b[^.]*\.\s*(?P<requirement>.+?)"
    r"\s*The approved package uses\b",
    re.IGNORECASE | re.DOTALL,
)
_UNSIGNED = re.compile(
    r"^(?:preliminary|provisional|earlier provisional|next (?:booking )?proposal"
    r"|the (?:unsigned|preliminary|provisional|working draft|first quote|earlier"
    r"|initial|mock-up))\b",
    re.IGNORECASE,
)
# Any current note that sets terms for what viewers see is a creative condition,
# whatever its wording. Routine clearances and quotes name none of these.
_SETS_CREATIVE_TERMS = re.compile(
    r"\b(?:artwork|must (?:show|be visible|contain)|(?:must|should) (?:visibly )?show"
    r"|on-screen|the (?:image|video|still|clip|caption) (?:must|needs)"
    r"|show (?:a|an|the|both|only)\b)",
    re.IGNORECASE,
)
_SIGNOFF_PEER = re.compile(
    r"^Cross-check this unit against the same placement sign-off\.\s*",
    re.IGNORECASE,
)
_APPROVAL = re.compile(
    r"\bPlacement approval requires the shipped creative to use\s+"
    r"(?P<name>[^.]+)\.",
    re.IGNORECASE,
)
_RENDER_RULE = re.compile(
    r"[^.]*\bonly cleared render\b[^.]*(?:\.\d[^.]*)*\.", re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and the to of or with in on for use uses copy creative wording visual "
    "message video still".split()
)

STATUS_MET = "met"
STATUS_NOT_MET = "not_met"
STATUS_AWAITING = "awaiting_human_clearance"


class ClearanceError(ValueError):
    """Raised when reviewed clearance data is malformed."""


@dataclass(frozen=True)
class CreativeRequirement:
    kind: str
    text: str
    source_id: str


@dataclass(frozen=True)
class CreativeClearance:
    requirement: CreativeRequirement
    ad_variant_id: str
    scope_id: str
    status: str
    method: str
    detail: str
    reference: str | None = None
    ai_supports: bool | None = None
    effective_on: str | None = None
    reported_on: str | None = None

    @property
    def needs_human_review(self) -> bool:
        return self.status == STATUS_AWAITING


def creative_requirement(
    request: MarketingRequest,
    scope: ScopeEvidence,
    ad_id: str,
) -> CreativeRequirement | None:
    """Return the creative requirement in force for one placement."""
    current = {
        str(record.get("ad_id", "")): record
        for record in _current_limits(scope.ad_limits, request.as_of)
    }
    record = current.get(ad_id)
    if record is not None:
        reason = str(record.get("reason") or "").strip()
        source_id = str(record.get("limit_id") or "")
        handoff = _HANDOFF.search(reason)
        if handoff is not None:
            return CreativeRequirement(
                "handoff", _squash(handoff.group("requirement")), source_id,
            )
        # A sign-off is recorded once in full and again on each rival unit.
        if any(
            _SIGNOFF_PEER.search(str(item.get("reason") or ""))
            for item in current.values()
        ):
            return CreativeRequirement(
                "signoff", _squash(_SIGNOFF_PEER.sub("", reason)), source_id,
            )
        if _SETS_CREATIVE_TERMS.search(reason) and not _RENDER_RULE.search(reason):
            return CreativeRequirement("signed_terms", _squash(reason), source_id)
        # A draft in force while signed creative terms wait for a later date:
        # the slot has creative terms, and they are not approved yet.
        if _UNSIGNED.search(reason) and any(
            str(item.get("ad_id", "")) == ad_id
            and _SETS_CREATIVE_TERMS.search(str(item.get("reason") or ""))
            for item in scope.ad_limits
        ):
            return CreativeRequirement("signed_terms", _squash(reason), source_id)

    approval = _APPROVAL.search(request.question)
    if approval is not None:
        return CreativeRequirement(
            "approval", _squash(approval.group("name")), request.case_id,
        )
    return None


def render_rule(
    request: MarketingRequest,
    scope: ScopeEvidence,
    ad_id: str,
) -> tuple[str, str] | None:
    """Return ``(sentence, limit_id)`` when a signed limit fixes the render."""
    for record in _current_limits(scope.ad_limits, request.as_of):
        if str(record.get("ad_id", "")) != ad_id:
            continue
        match = _RENDER_RULE.search(str(record.get("reason") or ""))
        if match is not None:
            return _squash(match.group(0)), str(record.get("limit_id") or "")
    return None


def assess_creative_clearance(
    request: MarketingRequest,
    evidence: CaseEvidence,
    scope_id: str,
    ad_id: str,
) -> CreativeClearance | None:
    """Assess one placement, or return None when nothing is required."""
    scope = next(
        (item for item in evidence.scopes
         if str(item.scope.get("scope_id", "")) == scope_id),
        None,
    )
    if scope is None:
        return None
    requirement = creative_requirement(request, scope, ad_id)
    if requirement is None:
        return None

    note = next(
        (item for item in scope.ad_limits
         if str(item.get("limit_id")) == requirement.source_id), {},
    )

    def result(
        status: str, method: str, detail: str, reference: str | None = None,
        ai_supports: bool | None = None,
    ) -> CreativeClearance:
        return CreativeClearance(
            requirement, ad_id, scope_id, status, method, detail, reference,
            ai_supports,
            effective_on=note.get("effective_on"),
            reported_on=note.get("reported_on"),
        )

    if _UNSIGNED.search(str(note.get("reason") or "")):
        return result(
            STATUS_AWAITING, "unsigned",
            "The note in force is provisional, so there is no signed approval.",
        )
    if _conflicting_notes(scope.ad_limits, ad_id, request.as_of):
        return result(
            STATUS_AWAITING, "conflict",
            "Two signed notes with the same dates give different terms.",
        )

    if requirement.kind == "approval":
        approved = _approved_ad(requirement.text, evidence)
        if approved is None:
            return result(
                STATUS_AWAITING, "catalog",
                f"No single catalog ad matches the approved creative "
                f"{requirement.text!r}.",
            )
        matched = approved == ad_id
        return result(
            STATUS_MET if matched else STATUS_NOT_MET,
            "catalog",
            f"The approved creative is {requirement.text!r}; catalog copy and "
            f"media name match {approved}.",
            _first_copy_line(evidence, ad_id) if matched else None,
        )

    fingerprint = package_fingerprint(evidence, scope, ad_id)
    key = (fingerprint, requirement_key(requirement.text))
    supports, detail = _ai_evidence(evidence, scope_id, ad_id, requirement, key)
    decision = _human_clearances().get(key)
    if decision is not None:
        approved = decision["decision"] == "approved"
        return result(
            STATUS_MET if approved else STATUS_NOT_MET,
            "human",
            f"{detail} {'Cleared' if approved else 'Rejected'} by "
            f"{decision['verified_by']} on {decision['verified_on']}.",
            ai_supports=supports,
        )
    if supports is None:
        return result(STATUS_AWAITING, "ai_evidence", detail)
    return result(
        STATUS_MET if supports else STATUS_NOT_MET, "signed_note", detail,
        ai_supports=supports,
    )


def _ai_evidence(
    evidence: CaseEvidence,
    scope_id: str,
    ad_id: str,
    requirement: CreativeRequirement,
    key: tuple[str, str],
) -> tuple[bool | None, str]:
    """Summarize what AI observed. ``None`` means it is unknown or disputed."""
    findings: list[bool | None] = []
    details = []
    recorded = _recorded_evidence().get(key)
    if recorded is not None:
        findings.append(bool(recorded["supports_requirement"]))
        details.append(str(recorded["detail"]))
    for verdict in evidence.creative_verdicts:
        if (
            verdict.get("scope_id") == scope_id
            and verdict.get("ad_variant_id") == ad_id
            and verdict.get("requirement") == requirement.text
            and verdict.get("fingerprint") == key[0]
        ):
            if recorded is not None and not verdict.get("verdicts"):
                continue  # The models gave no answer, so nothing conflicts.
            findings.append(
                {"corroborated": True, "rejected": False}.get(
                    str(verdict.get("status"))
                )
            )
            details.append(_verdict_detail(verdict))
    if not findings:
        return None, "No one has inspected the served creative for this requirement."
    agreed = findings[0] if len(set(findings)) == 1 else None
    return agreed, " ".join(details)


def played_window(
    scope: ScopeEvidence, ad_id: str,
) -> tuple[int, int] | None:
    """Return the served playback bounds recorded for one placement."""
    bounds = [
        (segment.record.get("segment_start_ms"), segment.record.get("segment_end_ms"))
        for delivery in scope.deliveries
        if str(delivery.ad.get("ad_id", "")) == ad_id
        for segment in delivery.video_segments
    ]
    valid = [
        (start, end) for start, end in bounds
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end
    ]
    if not valid:
        return None
    return min(item[0] for item in valid), max(item[1] for item in valid)


def package_fingerprint(
    evidence: CaseEvidence, scope: ScopeEvidence, ad_id: str,
) -> str:
    """Hash everything a viewer is served, so any change voids a review."""
    ad = _ad(evidence, ad_id)
    media = [
        _file_sha256(path) for path in media_files(evidence, ad_id)
    ]
    window = played_window(scope, ad_id)
    package = [
        str(ad.get("ad_copy") or ""),
        str(ad.get("cta") or ""),
        media,
        list(window) if window else None,
    ]
    return hashlib.sha256(
        json.dumps(package, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def media_files(evidence: CaseEvidence, ad_id: str) -> tuple[Path, ...]:
    """Return the ad's catalog assets that exist inside the dataset."""
    root = Path(evidence.brief.path).resolve().parent.parent
    files = []
    for media_path in _ad(evidence, ad_id).get("media_paths") or ():
        candidate = (root / str(media_path)).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            files.append(candidate)
    return tuple(files)


def requirement_key(text: str) -> str:
    return hashlib.sha256(_squash(text).encode("utf-8")).hexdigest()


def _approved_ad(name: str, evidence: CaseEvidence) -> str | None:
    """Match the named approved creative to exactly one delivered ad."""
    wanted_text, _, excluded_text = name.partition(" with no ")
    wanted = _tokens(wanted_text)
    excluded = _tokens(excluded_text)
    scores: dict[str, int] = {}
    for scope in evidence.scopes:
        if scope.scope.get("eligible") not in (True, 1):
            continue
        for delivery in scope.deliveries:
            ad = delivery.ad
            if str(ad.get("ad_source", "")) != "campaign":
                continue
            names = " ".join(
                Path(str(path)).stem for path in ad.get("media_paths") or ()
            )
            # Score both fields: a name carried by copy and media is stronger
            # than a word that happens to appear in one of them.
            fields = (_tokens(str(ad.get("ad_copy") or "")), _tokens(names))
            scores[str(ad.get("ad_id", ""))] = sum(
                sum(_matches(token, have) for token in wanted)
                - sum(_matches(token, have) for token in excluded)
                for have in fields
            )
    if not scores:
        return None
    best = max(scores.values())
    leaders = [ad_id for ad_id, score in scores.items() if score == best]
    return leaders[0] if best > 0 and len(leaders) == 1 else None


def _tokens(text: str) -> set[str]:
    return {
        word for word in _WORD.findall(text.casefold().replace("-", " "))
        if word not in _STOPWORDS
    }


def _matches(token: str, have: set[str]) -> bool:
    """Match whole words, allowing inflected forms of longer ones."""
    if token in have:
        return True
    stem = token[:5] if len(token) >= 6 else None
    return stem is not None and any(word.startswith(stem) for word in have)


def _current_limits(
    limits: Sequence[Mapping[str, object]], as_of: date,
) -> list[Mapping[str, object]]:
    newest: dict[str, tuple[tuple[str, str], Mapping[str, object]]] = {}
    for record in limits:
        dates = (
            str(record.get("effective_on") or ""),
            str(record.get("reported_on") or ""),
        )
        if not all(dates) or max(dates) > as_of.isoformat():
            continue
        ad_id = str(record.get("ad_id", ""))
        if ad_id not in newest or dates > newest[ad_id][0]:
            newest[ad_id] = (dates, record)
    return [record for _, record in newest.values()]


def _conflicting_notes(
    limits: Sequence[Mapping[str, object]], ad_id: str, as_of: date,
) -> bool:
    """Return whether the latest dated notes for one ad disagree."""
    current = [
        (str(item.get("effective_on") or ""), str(item.get("reported_on") or ""),
         _squash(str(item.get("reason") or "")))
        for item in limits
        if str(item.get("ad_id", "")) == ad_id
        and max(str(item.get("effective_on") or "9"),
                str(item.get("reported_on") or "9")) <= as_of.isoformat()
    ]
    newest = max((item[:2] for item in current), default=None)
    return len({item[2] for item in current if item[:2] == newest}) > 1


def _ad(evidence: CaseEvidence, ad_id: str) -> Mapping[str, object]:
    return next(
        (ad for ad in evidence.campaign_ads if str(ad.get("ad_id", "")) == ad_id),
        {},
    )


def _first_copy_line(evidence: CaseEvidence, ad_id: str) -> str | None:
    copy = str(_ad(evidence, ad_id).get("ad_copy") or "").strip()
    return copy.splitlines()[0].strip() if copy else None


def _verdict_detail(verdict: Mapping[str, object]) -> str:
    parts = []
    for item in verdict.get("verdicts") or ():
        seen = "; ".join(
            str(evidence.get("detail")) for evidence in item.get("evidence") or ()
        )
        parts.append(f"{item.get('model')}: {item.get('requirement_met')} ({seen})")
    if not parts:
        return "No model returned a valid verdict on this requirement."
    return "Model review, " + str(verdict.get("status")) + ". " + " | ".join(parts)


def _squash(text: str) -> str:
    return " ".join(text.split())


@lru_cache(maxsize=256)
def _sha256_cached(path: str, size: int, modified_ns: int) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _file_sha256(path: Path) -> str:
    stat = path.stat()
    return _sha256_cached(str(path), stat.st_size, stat.st_mtime_ns)


def _load(path: Path, field: str) -> list[Mapping[str, object]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise ClearanceError(f"Cannot read {path.name}: {exc}") from exc
    records = document.get(field) if isinstance(document, dict) else None
    if not isinstance(records, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("fingerprint"), str)
        and isinstance(item.get("requirement"), str)
        for item in records
    ):
        raise ClearanceError(f"{path.name} has no valid {field!r} list")
    return records


def _index(
    path: Path, records: Sequence[Mapping[str, object]],
) -> dict[tuple[str, str], Mapping[str, object]]:
    result: dict[tuple[str, str], Mapping[str, object]] = {}
    for item in records:
        key = (str(item["fingerprint"]), requirement_key(str(item["requirement"])))
        if key in result:
            raise ClearanceError(f"{path.name} decides one item twice")
        result[key] = item
    return result


@lru_cache(maxsize=1)
def _recorded_evidence() -> dict[tuple[str, str], Mapping[str, object]]:
    records = _load(EVIDENCE_PATH, "evidence")
    for index, item in enumerate(records):
        if not isinstance(item.get("supports_requirement"), bool) or not str(
            item.get("detail") or ""
        ).strip():
            raise ClearanceError(f"{EVIDENCE_PATH.name} entry {index} is malformed")
    return _index(EVIDENCE_PATH, records)


@lru_cache(maxsize=1)
def _human_clearances() -> dict[tuple[str, str], Mapping[str, object]]:
    records = _load(HUMAN_PATH, "clearances")
    for index, item in enumerate(records):
        try:
            date.fromisoformat(str(item.get("verified_on")))
            valid = (
                item.get("decision") in {"approved", "rejected"}
                and bool(str(item.get("verified_by") or "").strip())
            )
        except ValueError:
            valid = False
        if not valid:
            raise ClearanceError(
                f"{HUMAN_PATH.name} entry {index} needs a decision, a person's "
                "name, and a date"
            )
    return _index(HUMAN_PATH, records)


__all__ = [
    "ClearanceError",
    "CreativeClearance",
    "CreativeRequirement",
    "assess_creative_clearance",
    "creative_requirement",
    "media_files",
    "package_fingerprint",
    "played_window",
    "requirement_key",
    "render_rule",
]


def main() -> int:
    """List every signed creative requirement and how it is supported."""
    import argparse

    from agent.tools import CampaignAgentTools
    from data.request_loader import load_marketing_requests

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--requests", type=Path)
    parser.add_argument("--dataset-dir", type=Path)
    parser.add_argument("--awaiting", action="store_true")
    args = parser.parse_args()
    with CampaignAgentTools(dataset_dir=args.dataset_dir) as tools:
        for request in load_marketing_requests(args.requests):
            evidence = tools.get_case_evidence(request)
            for scope in evidence.scopes:
                if scope.scope.get("eligible") not in (True, 1):
                    continue
                scope_id = str(scope.scope.get("scope_id", ""))
                for ad_id in sorted({str(d.ad["ad_id"]) for d in scope.deliveries}):
                    item = assess_creative_clearance(
                        request, evidence, scope_id, ad_id,
                    )
                    if item is None or (
                        args.awaiting and item.status != STATUS_AWAITING
                    ):
                        continue
                    window = played_window(scope, ad_id)
                    print(
                        json.dumps(
                            {
                                "case_id": request.case_id,
                                "ad_variant_id": ad_id,
                                "status": item.status,
                                "method": item.method,
                                "ai_supports": item.ai_supports,
                                "requirement": item.requirement.text,
                                "detail": item.detail,
                                "played_window_ms": window,
                                "media": [
                                    str(p) for p in media_files(evidence, ad_id)
                                ],
                                "fingerprint": package_fingerprint(
                                    evidence, scope, ad_id,
                                ),
                            },
                            ensure_ascii=False,
                        )
                    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
