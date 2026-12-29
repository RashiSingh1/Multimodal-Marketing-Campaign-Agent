"""Local visual checks for explicit, decision-critical production rules."""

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


_VISUAL_REQUIREMENT = re.compile(
    r"\b(address|location)\b.*\b(asset|image|creative)\b|"
    r"\b(asset|image|creative)\b.*\b(address|location)\b",
    re.IGNORECASE | re.DOTALL,
)
_TOP_CROP = re.compile(r"\btop\s+(?P<percent>\d{1,3})%", re.IGNORECASE)
_FULL_IMAGE = re.compile(
    r"\b(?:must run|run)\s+in full\b|\bno crop\b|"
    r"\bforbids cropping\b|\bforbid(?:s)?\s+(?:any\s+)?crop\b",
    re.IGNORECASE,
)
_INSPECTIONS_PATH = Path(__file__).with_name("recorded_inspections.json")
_LOCALIZED_PLACE_NAMES = {
    "panchvati": ("पंचवटी",),
    "nashik": ("नाशिक",),
}


@dataclass(frozen=True)
class CreativeProductionAssessment:
    ad_variant_id: str
    can_fund: bool
    element: str
    proposed_change: str
    reference: str | None
    reason: str


def requires_visual_location_check(question: str) -> bool:
    """Return whether the request imposes an address/location rule on artwork.

    The rule must be stated within one instruction. A quoted draft idea or a
    question such as "would the parlour name reduce location errors?" mentions
    the same words without requiring anything.
    """
    stated = re.sub("\u2018[^\u2019]*\u2019", " ", question)
    return any(
        _VISUAL_REQUIREMENT.search(sentence)
        for sentence in re.split(r"(?<=[.?!])\s+", stated)
        if not sentence.rstrip().endswith("?")
    )


@lru_cache(maxsize=1)
def _recorded_inspections() -> Mapping[str, Mapping[str, object]]:
    return json.loads(_INSPECTIONS_PATH.read_text(encoding="utf-8"))["assets"]


def inspect_asset_locally(asset_path: str | Path) -> Mapping[str, object] | None:
    """Return a reviewed observation only for an exact, locally annotated asset."""
    path = Path(asset_path)
    if not path.is_file():
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    observation = _recorded_inspections().get(digest)
    if observation is None:
        return None
    return {
        "sha256": digest,
        **observation,
    }


def assess_visual_production_rule(
    request: MarketingRequest,
    evidence: CaseEvidence,
    ad_variant_id: str,
) -> CreativeProductionAssessment | None:
    """Assess explicit address/location requirements before a placement is funded."""
    question = request.question
    if not requires_visual_location_check(question):
        return None

    ad = next(
        (
            item for item in evidence.campaign_ads
            if str(item.get("ad_id", "")) == ad_variant_id
            and str(item.get("campaign_id", "")) == request.campaign_id
        ),
        None,
    )
    if ad is None:
        return _blocked(ad_variant_id, None, "Campaign creative record is unavailable.")

    raw_paths = ad.get("media_paths")
    paths = (
        tuple(str(item).strip() for item in raw_paths if str(item).strip())
        if isinstance(raw_paths, (tuple, list))
        else tuple(
            part.strip()
            for part in str(ad.get("media_path", "")).splitlines()
            if part.strip()
        )
    )
    root = Path(evidence.brief.path).resolve().parent.parent
    observations: list[tuple[str, Mapping[str, object]]] = []
    for media_path in paths:
        candidate = (root / media_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        observation = inspect_asset_locally(candidate)
        if observation is None:
            return _blocked(
                ad_variant_id,
                media_path,
                "The visual address/location requirement cannot be verified "
                "from the available local asset inspection.",
            )
        observations.append((media_path, observation))

    if not observations:
        return _blocked(
            ad_variant_id,
            None,
            "No locally verifiable image is available for the required "
            "address/location check.",
        )

    address = " ".join(
        str(observation.get("visible_address", ""))
        for _, observation in observations
    )
    target_region = _target_region(question, evidence, ad_variant_id)
    address_matches = bool(target_region) and target_region.casefold() in address.casefold()
    copy = str(ad.get("ad_copy", "")).strip()
    cta = str(ad.get("cta", "")).strip()
    copy_matches = _copy_matches_required_location(
        question,
        target_region,
        copy,
    )
    media_path = observations[0][0]

    crop_match = _TOP_CROP.search(question)
    if (
        not address_matches
        and crop_match is not None
        and _FULL_IMAGE.search(question) is None
        and copy_matches
        and cta
        and all(
            int(crop_match.group("percent"))
            == observation.get("top_crop_percent_that_hides_address")
            for _, observation in observations
        )
    ):
        percent = int(crop_match.group("percent"))
        return CreativeProductionAssessment(
            ad_variant_id=ad_variant_id,
            can_fund=True,
            element="storefront image",
            proposed_change=(
                f"Apply the approved top {percent}% placement crop; keep the "
                "confirmed campaign copy and CTA unchanged. The crop removes "
                "the other store's visible address."
            ),
            reference=media_path,
            reason=(
                f"Local visual review found the visible address "
                f"{address!r}, not the target location {target_region!r}; "
                f"the reviewed top {percent}% crop excludes that address."
            ),
        )

    if address_matches:
        return CreativeProductionAssessment(
            ad_variant_id=ad_variant_id,
            can_fund=True,
            element="storefront image",
            proposed_change=(
                "Keep the image unchanged; its visible address matches the "
                "requested location."
            ),
            reference=media_path,
            reason=f"The visible address matches target location {target_region!r}.",
        )

    return _blocked(
        ad_variant_id,
        media_path,
        (
            f"Local visual review found the visible address {address!r}, not "
            f"the target location {target_region!r}; the request does not permit "
            "a verified crop that removes the address while preserving copy and CTA."
        ),
    )


def _target_region(
    question: str,
    evidence: CaseEvidence,
    ad_variant_id: str,
) -> str | None:
    regions = sorted(
        {
            str(scope.scope.get("region", "")).strip()
            for scope in evidence.scopes
            if scope.scope.get("eligible") in (True, 1)
            and any(
                str(delivery.ad.get("ad_id", "")) == ad_variant_id
                for delivery in scope.deliveries
            )
            and scope.scope.get("region")
        }
    )
    for region in regions:
        if region.casefold() not in question.casefold():
            continue
        match = re.search(
            rf"\b([A-Z][A-Za-z'-]+),\s*{re.escape(region)}\b",
            question,
            re.IGNORECASE,
        )
        if match is not None:
            return f"{match.group(1)}, {region}"
        return region
    return None


def _copy_matches_required_location(
    question: str,
    target_region: str | None,
    copy: str,
) -> bool:
    if target_region is None or not copy:
        return False
    required = [part.strip() for part in target_region.split(",")]
    for place in required:
        alternatives = (place, *_LOCALIZED_PLACE_NAMES.get(place.casefold(), ()))
        if not any(value.casefold() in copy.casefold() for value in alternatives):
            return False
    return True


def _blocked(
    ad_variant_id: str,
    reference: str | None,
    reason: str,
) -> CreativeProductionAssessment:
    return CreativeProductionAssessment(
        ad_variant_id=ad_variant_id,
        can_fund=False,
        element="storefront image",
        proposed_change=(
            "Do not fund this creative until the visible address/location and "
            "the approved production rule can both be satisfied."
        ),
        reference=reference,
        reason=reason,
    )


__all__ = [
    "CreativeProductionAssessment",
    "assess_visual_production_rule",
    "inspect_asset_locally",
    "requires_visual_location_check",
]

