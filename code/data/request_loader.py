"""CSV request validation and campaign-brief loading."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping


class RequestLoadingError(ValueError):
    """Raised when request or campaign brief input cannot be loaded safely."""


class CampaignBriefNotFoundError(RequestLoadingError):
    """Raised when a campaign ID has no matching brief."""


@dataclass(frozen=True)
class AdContributionTerm:
    ad_id: str
    contribution_per_outcome_usd: Decimal
    effective_on: date


@dataclass(frozen=True)
class SharedSpendCap:
    """One dollar ceiling the request places on several ads together."""

    ad_ids: tuple[str, ...]
    max_spend_usd: Decimal
    effective_on: date


@dataclass(frozen=True)
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date | None
    budget_usd: Decimal
    objective: str
    success_event: str
    outcome_value_usd: Decimal | None
    incentive_cost_usd: Decimal | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: Decimal
    source_fields: Mapping[str, str]
    ad_contribution_terms: tuple[AdContributionTerm, ...] = ()
    minimum_confirmed_outcomes: int | None = None
    shared_spend_cap: SharedSpendCap | None = None

    @property
    def constraints(self) -> dict[str, object]:
        """Return the request-specific decision constraints without normalization loss."""
        return {
            "budget_usd": self.budget_usd,
            "objective": self.objective,
            "success_event": self.success_event,
            "outcome_value_usd": self.outcome_value_usd,
            "incentive_cost_usd": self.incentive_cost_usd,
            "secondary_metric": self.secondary_metric,
            "secondary_operator": self.secondary_operator,
            "secondary_limit_pct": self.secondary_limit_pct,
            "decision_deadline": self.decision_deadline,
            "ad_contribution_terms": self.ad_contribution_terms,
            "minimum_confirmed_outcomes": self.minimum_confirmed_outcomes,
            "shared_spend_cap": self.shared_spend_cap,
        }

    @property
    def uses_full_budget_reservations(self) -> bool:
        return (
            re.search(r"\bfull[- ]budget alternatives\b", self.question, re.IGNORECASE)
            is not None
            and re.search(r"\breservation price\b", self.question, re.IGNORECASE)
            is not None
        )

    @property
    def uses_block_bookings(self) -> bool:
        """The request allows at most one indivisible, fully priced block."""
        return (
            re.search(
                r"\bat most one complete block\b", self.question, re.IGNORECASE
            )
            is not None
        )

    @property
    def uses_single_booking(self) -> bool:
        return self.uses_full_budget_reservations or self.uses_block_bookings


@dataclass(frozen=True)
class CampaignBrief:
    campaign_id: str
    path: Path
    text: str


REQUEST_FIELDS = (
    "case_id",
    "campaign_id",
    "question",
    "as_of",
    "decision_deadline",
    "budget_usd",
    "objective",
    "success_event",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)

REQUIRED_FIELDS = (
    "case_id",
    "campaign_id",
    "question",
    "as_of",
    "budget_usd",
    "objective",
    "success_event",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)

CAMPAIGN_ID_PATTERN = re.compile(r"(?m)^\s*-\s+\*\*Campaign ID\*\*\s+`([^`]+)`\s*$")


def load_marketing_requests(csv_path: str | Path | None = None) -> list[MarketingRequest]:
    """Load and validate requests, parsing date and monetary/percentage fields."""
    path = Path(csv_path) if csv_path is not None else _default_dataset_dir() / "marketing_requests.csv"
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames is None:
                raise RequestLoadingError(f"Request CSV has no header: {path}")
            if len(reader.fieldnames) != len(set(reader.fieldnames)):
                raise RequestLoadingError(f"Request CSV has duplicate column names: {path}")
            missing = sorted(set(REQUEST_FIELDS) - set(reader.fieldnames))
            if missing:
                raise RequestLoadingError(f"Request CSV is missing required columns: {', '.join(missing)}")

            requests: list[MarketingRequest] = []
            seen_case_ids: set[str] = set()
            for row_number, raw_row in enumerate(reader, start=2):
                if None in raw_row:
                    raise RequestLoadingError(f"Unexpected extra CSV values at {path}:{row_number}")
                row = {key: (value or "").strip() for key, value in raw_row.items() if key is not None}
                request = _parse_request(row, path, row_number)
                if request.case_id in seen_case_ids:
                    raise RequestLoadingError(
                        f"Duplicate case_id {request.case_id!r} at {path}:{row_number}"
                    )
                seen_case_ids.add(request.case_id)
                requests.append(request)
            return requests
    except RequestLoadingError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RequestLoadingError(f"Unable to read request CSV {path}: {exc}") from exc


def load_campaign_brief(
    campaign_id: str,
    briefs_dir: str | Path | None = None,
) -> CampaignBrief:
    """Find a brief by its embedded campaign ID, never by filename guesswork."""
    wanted_id = campaign_id.strip()
    if not wanted_id:
        raise RequestLoadingError("campaign_id must not be empty")
    directory = Path(briefs_dir) if briefs_dir is not None else _default_dataset_dir() / "campaign_briefs"
    try:
        brief_files = sorted(directory.glob("*.md"))
        if not brief_files:
            raise RequestLoadingError(f"No campaign briefs found in {directory}")
        matches: list[CampaignBrief] = []
        for path in brief_files:
            text = path.read_text(encoding="utf-8")
            match = CAMPAIGN_ID_PATTERN.search(text)
            if match is None:
                raise RequestLoadingError(f"Campaign brief has no valid Campaign ID field: {path}")
            if match.group(1).strip() == wanted_id:
                matches.append(CampaignBrief(wanted_id, path, text))
    except RequestLoadingError:
        raise
    except (OSError, UnicodeError) as exc:
        raise RequestLoadingError(f"Unable to read campaign briefs in {directory}: {exc}") from exc

    if not matches:
        raise CampaignBriefNotFoundError(f"No campaign brief found for {wanted_id!r} in {directory}")
    if len(matches) > 1:
        locations = ", ".join(str(brief.path) for brief in matches)
        raise RequestLoadingError(f"Multiple briefs declare campaign_id {wanted_id!r}: {locations}")
    return matches[0]


def _parse_request(row: dict[str, str], path: Path, row_number: int) -> MarketingRequest:
    context = f"{path}:{row_number}"
    missing = [field for field in REQUIRED_FIELDS if not row.get(field)]
    if missing:
        raise RequestLoadingError(f"Missing required values at {context}: {', '.join(missing)}")

    as_of = _parse_date(row["as_of"], "as_of", context, required=True)
    assert as_of is not None
    contribution_terms = _parse_ad_contribution_terms(
        row["question"], as_of, context
    )
    minimum_confirmed_outcomes = _parse_minimum_confirmed_outcomes(
        row["question"],
        context,
    )

    shared_spend_cap = _parse_shared_spend_cap(row["question"], as_of, context)

    return MarketingRequest(
        case_id=row["case_id"],
        campaign_id=row["campaign_id"],
        question=row["question"],
        as_of=as_of,
        decision_deadline=_parse_date(row.get("decision_deadline", ""), "decision_deadline", context),
        budget_usd=_parse_decimal(row["budget_usd"], "budget_usd", context, required=True),
        objective=row["objective"],
        success_event=row["success_event"],
        outcome_value_usd=_parse_decimal(row.get("outcome_value_usd", ""), "outcome_value_usd", context),
        incentive_cost_usd=_parse_decimal(row.get("incentive_cost_usd", ""), "incentive_cost_usd", context),
        secondary_metric=row["secondary_metric"],
        secondary_operator=row["secondary_operator"],
        secondary_limit_pct=_parse_decimal(
            row["secondary_limit_pct"], "secondary_limit_pct", context, required=True
        ),
        source_fields=dict(row),
        ad_contribution_terms=contribution_terms,
        minimum_confirmed_outcomes=minimum_confirmed_outcomes,
        shared_spend_cap=shared_spend_cap,
    )


def _parse_shared_spend_cap(
    question: str,
    as_of: date,
    context: str,
) -> SharedSpendCap | None:
    """Parse a cap shared by several ads, using its latest effective revision."""
    covers = re.search(
        r"\bshared cap covers\s+(?P<ads>.+?)\s+together\b", question, re.IGNORECASE
    )
    if covers is None:
        if re.search(r"\bshared cap\b", question, re.IGNORECASE):
            raise RequestLoadingError(f"Shared cap names no ads at {context}")
        return None
    ad_ids = tuple(
        dict.fromkeys(re.findall(r"\bad_[A-Za-z0-9]+\b", covers.group("ads")))
    )
    revisions = [
        (date.fromisoformat(match.group("date")),
         Decimal(match.group("amount").replace(",", "")))
        for match in re.finditer(
            r"\bshared cap published and effective on\s+"
            r"(?P<date>\d{4}-\d{2}-\d{2})\s+(?:is|was)\s+"
            r"\$(?P<amount>[0-9][0-9,]*(?:\.[0-9]{1,2})?)",
            question,
            re.IGNORECASE,
        )
    ]
    active = [item for item in revisions if item[0] <= as_of]
    if len(ad_ids) < 2 or not active:
        raise RequestLoadingError(f"Malformed shared cap at {context}")
    effective_on = max(item[0] for item in active)
    amounts = {amount for when, amount in active if when == effective_on}
    if len(amounts) != 1:
        raise RequestLoadingError(f"Conflicting shared caps at {context}")
    return SharedSpendCap(ad_ids, amounts.pop(), effective_on)


def _parse_minimum_confirmed_outcomes(
    question: str,
    context: str,
) -> int | None:
    pattern = re.compile(
        r"\b(?:at\s+least|minimum(?:\s+of)?|no\s+fewer\s+than)\s+"
        r"(?P<count>\d+)\s+(?:confirmed\s+)?"
        r"(?:qualifying\s+)?outcomes?\b",
        re.IGNORECASE,
    )
    matches = {int(match.group("count")) for match in pattern.finditer(question)}
    if len(matches) > 1:
        raise RequestLoadingError(
            f"Conflicting minimum confirmed-outcome thresholds at {context}"
        )
    if not matches:
        return None
    threshold = next(iter(matches))
    if threshold <= 0:
        raise RequestLoadingError(
            f"Minimum confirmed-outcome threshold must be positive at {context}"
        )
    return threshold


def _parse_ad_contribution_terms(
    question: str,
    as_of: date,
    context: str,
) -> tuple[AdContributionTerm, ...]:
    marker = "signed contribution terms published and effective on"
    if marker not in question.lower():
        return ()

    pattern = re.compile(
        r"signed contribution terms published and effective on "
        r"(?P<date>\d{4}-\d{2}-\d{2}) are "
        r"\$(?P<value1>\d+(?:\.\d{1,2})?) per qualifying unit for "
        r"(?P<ad1>ad_[A-Za-z0-9_-]+) and "
        r"\$(?P<value2>\d+(?:\.\d{1,2})?) for "
        r"(?P<ad2>ad_[A-Za-z0-9_-]+)\.",
        re.IGNORECASE,
    )
    match = pattern.search(question)
    if match is None:
        raise RequestLoadingError(
            f"Malformed signed contribution terms at {context}"
        )

    effective_on = date.fromisoformat(match.group("date"))
    if effective_on > as_of:
        raise RequestLoadingError(
            f"Signed contribution terms are not effective as of request cutoff at {context}"
        )

    if "these amounts already reflect returns and offer credits" not in question.lower():
        raise RequestLoadingError(
            f"Signed contribution terms must confirm returns and offer credits at {context}"
        )

    ad1 = match.group("ad1")
    ad2 = match.group("ad2")
    if ad1 == ad2:
        raise RequestLoadingError(
            f"Duplicate ad IDs in signed contribution terms at {context}"
        )

    value1 = Decimal(match.group("value1"))
    value2 = Decimal(match.group("value2"))
    if not value1.is_finite() or not value2.is_finite() or value1 <= 0 or value2 <= 0:
        raise RequestLoadingError(
            f"Signed contribution values must be positive finite amounts at {context}"
        )

    return (
        AdContributionTerm(ad1, value1, effective_on),
        AdContributionTerm(ad2, value2, effective_on),
    )


def _parse_date(
    value: str,
    field: str,
    context: str,
    required: bool = False,
) -> date | None:
    if not value:
        if required:
            raise RequestLoadingError(f"Missing required date {field!r} at {context}")
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        except ValueError as exc:
            raise RequestLoadingError(
                f"Invalid ISO date in {field!r} at {context}: {value!r}"
            ) from exc


def _parse_decimal(
    value: str,
    field: str,
    context: str,
    required: bool = False,
) -> Decimal | None:
    if not value:
        if required:
            raise RequestLoadingError(f"Missing required numeric field {field!r} at {context}")
        return None
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise RequestLoadingError(
            f"Invalid numeric value in {field!r} at {context}: {value!r}"
        ) from exc
    if not parsed.is_finite():
        raise RequestLoadingError(f"Non-finite value in {field!r} at {context}: {value!r}")
    return parsed


def _default_dataset_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "dataset"