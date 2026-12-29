"""Write a brief for a new still image from the client's and a peer's ads.

The scene comes from recorded notes on the stills (analysis/asset_notes.json).
The words and the call to action come from the client's own best ad, so the brief
never invents an offer or a claim. It cannot affect funding.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from data.evidence_retriever import CaseEvidence
from data.request_loader import MarketingRequest
from decision.budget_allocator import BudgetAllocation

_REQUEST = re.compile(r"\bbrief for (?:one|a) new still[- ]image ad\b", re.I)
_NOTES = Path(__file__).resolve().parents[1] / "analysis" / "asset_notes.json"
# The dataset sits beside code/ in the project, and beside main.py in code.zip.
_DATASET = next(
    (
        parent / "dataset" for parent in Path(__file__).resolve().parents[1:3]
        if (parent / "dataset").is_dir()
    ),
    Path("dataset"),
)


@dataclass(frozen=True)
class CreativeBrief:
    text: str
    reason: str
    reference: str
    source_ids: tuple[str, ...]


def new_creative_brief(
    request: MarketingRequest,
    evidence: CaseEvidence,
    allocation: BudgetAllocation,
) -> CreativeBrief | None:
    """Return a brief, or None when the request or the evidence does not allow one."""
    if not _REQUEST.search(request.question) or not allocation.allocations:
        return None
    ads = {str(ad["ad_id"]): ad for ad in evidence.campaign_ads}
    own = ads.get(allocation.allocations[0].ad_variant_id)
    if own is None or not (own_note := _note(own)):
        return None
    peer = next(
        (
            (ad, note) for _, ad in sorted(ads.items())
            if str(ad.get("ad_source")).lower() == "peer"
            and str(ad.get("brand") or "").casefold() in request.question.casefold()
            and (note := _note(ad)) and note.get("borrow")
        ),
        None,
    )
    copy = str(own.get("ad_copy") or "").strip()
    if peer is None or not copy:
        return None
    peer_ad, peer_note = peer
    headline, _, body = copy.partition("? ")
    headline, body = (f"{headline}?", body) if body else (copy, "")
    text = (
        f"Image: {own_note['subject']}. Show {peer_note['borrow']}. Use the client's "
        f"own van, model name, and logo. Headline: \u201c{headline}\u201d "
        + (f"Copy: \u201c{body}\u201d " if body else "")
        + f"Button: {own['cta']}."
    )
    return CreativeBrief(
        text=text,
        reason=(
            f"{peer_ad['brand']}'s still shows {peer_note['subject']}, while "
            f"{own['ad_id']} shows its van parked alone. Seeing the van at work may "
            "help an owner picture their own day and book. Borrow the scene only, "
            "not the peer's offers. This is an idea to test; no result proves it."
        ),
        reference=str(peer_ad["media_path"]),
        source_ids=(str(peer_ad["ad_id"]), str(own["ad_id"])),
    )


def _note(ad: Mapping[str, object]) -> Mapping[str, object] | None:
    return _notes().get(str(ad.get("media_path") or ""))


@lru_cache(maxsize=1)
def _notes() -> dict[str, Mapping[str, object]]:
    """Load the notes whose image file has not changed."""
    try:
        assets = json.loads(_NOTES.read_text(encoding="utf-8"))["assets"]
    except (OSError, ValueError, KeyError):
        return {}
    return {
        path: note for path, note in assets.items()
        if (_DATASET / path).is_file()
        and hashlib.sha256((_DATASET / path).read_bytes()).hexdigest()
        == note.get("sha256")
    }
