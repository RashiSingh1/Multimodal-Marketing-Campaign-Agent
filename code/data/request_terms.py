"""Read decision terms that a request or signed note states in words.

Nothing here decides anything. Each parser returns None or an empty tuple when
the text does not state the term completely.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from math import ceil

_MONTHS = (
    "January February March April May June July August September October "
    "November December"
).split()
_MONTH_DAY = re.compile(rf"\b({'|'.join(_MONTHS)}) (\d{{1,2}})\b")
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7}


@dataclass(frozen=True)
class OptionLeg:
    """One market of a fixed booking option, with its planned counts."""

    ad_id: str
    region: str
    spend_usd: Decimal
    outcomes: int
    limited_events: int
    reviewed: int


@dataclass(frozen=True)
class FixedOption:
    name: str
    legs: tuple[OptionLeg, ...]

    @property
    def spend_usd(self) -> Decimal:
        return sum((leg.spend_usd for leg in self.legs), Decimal(0))

    @property
    def outcomes(self) -> int:
        return sum(leg.outcomes for leg in self.legs)


_SINGLE_OPTION = re.compile(
    r"(?P<name>[A-Z][\w-]*(?: [\w-]+)*): spend \$(?P<usd>[\d.]+) on (?P<ad>ad_\w+) in "
    r"(?P<region>[A-Z][\w –-]*?) for (?P<n>\d+) qualifying \w+ from (?P<base>\d+) \w+ "
    r"with (?P<bad>\d+) expected \w+"
)
_BUNDLE_OPTION = re.compile(
    r"(?P<name>[A-Z][\w-]*(?: [\w-]+)*): spend \$(?P<usd1>[\d.]+) on (?P<region1>[A-Z][\w ]*?) "
    r"(?P<ad1>ad_\w+) for (?P<n1>\d+) qualifying \w+ and \$(?P<usd2>[\d.]+) on "
    r"(?P<region2>[A-Z][\w ]*?) (?P<ad2>ad_\w+) for (?P<n2>\d+)"
)
_BUNDLE_COUNTS = re.compile(
    r"bundle projects (?P<bad1>\d+) \w+ from (?P<base1>\d+) (?P<region1>[A-Z][\w ]*?) "
    r"\w+ and (?P<bad2>\d+) from (?P<base2>\d+) (?P<region2>[A-Z][\w ]*?) \w+\."
)
_MARKET_CAP = re.compile(r"\b(\d+(?:\.\d+)?)% \w+ cap in every funded market", re.I)


def fixed_options(question: str) -> tuple[FixedOption, ...]:
    """Return the request's fixed, indivisible booking options."""
    if "fixed booking options" not in question or "cannot be prorated" not in question:
        return ()
    options = [
        FixedOption(
            m["name"],
            (OptionLeg(m["ad"], m["region"], Decimal(m["usd"]), int(m["n"]),
                       int(m["bad"]), int(m["base"])),),
        )
        for m in _SINGLE_OPTION.finditer(question)
    ]
    counts = _BUNDLE_COUNTS.search(question)
    for m in _BUNDLE_OPTION.finditer(question):
        if counts is None:
            return ()
        reviewed = {
            counts[f"region{i}"]: (int(counts[f"bad{i}"]), int(counts[f"base{i}"]))
            for i in (1, 2)
        }
        if set(reviewed) != {m["region1"], m["region2"]}:
            return ()
        options.append(
            FixedOption(
                m["name"],
                tuple(
                    OptionLeg(m[f"ad{i}"], m[f"region{i}"], Decimal(m[f"usd{i}"]),
                              int(m[f"n{i}"]), *reviewed[m[f"region{i}"]])
                    for i in (1, 2)
                ),
            )
        )
    return tuple(options)


def per_market_limit_pct(question: str) -> Decimal | None:
    match = _MARKET_CAP.search(question)
    return None if match is None else Decimal(match[1])


_ZERO_CHECK = re.compile(
    r"\brequire zero (?P<event>[\w-]+(?: [\w-]+)?) in the separate\b", re.I
)


def zero_event_check(question: str) -> str | None:
    """Return an event that a second, separate review must show zero of."""
    match = _ZERO_CHECK.search(question)
    return None if match is None else match["event"]


def names_event(metric: str, event: str) -> bool:
    """Match a metric name to an event in words, ignoring word endings."""
    metric_words = metric.casefold().split("_")
    wanted = re.findall(r"[a-z]+", event.casefold())
    return all(any(w[:5] == m[:5] for m in metric_words) for w in wanted)


@dataclass(frozen=True)
class AuditBounds:
    """A fixed audit cohort whose last results are still open."""

    cohort: int
    adjudicated: int
    recorded: int

    @property
    def unresolved(self) -> int:
        return self.cohort - self.adjudicated

    @property
    def best_pct(self) -> Decimal:
        return Decimal(100 * self.recorded) / self.cohort

    @property
    def worst_pct(self) -> Decimal:
        return Decimal(100 * (self.recorded + self.unresolved)) / self.cohort


_COHORT = re.compile(
    r"fixed (?P<n>\d+)-\w+ cohort: (?P<done>\d+) have been adjudicated", re.I
)
_RECORDED = re.compile(r"records (?P<bad>\d+) \w+ among the (?P<done>\d+) adjudicated", re.I)


def audit_bounds(question: str) -> AuditBounds | None:
    """Return bounds only when the request authorizes a worst-case decision."""
    cohort, recorded = _COHORT.search(question), _RECORDED.search(question)
    if (
        cohort is None
        or recorded is None
        or cohort["done"] != recorded["done"]
        or "can add at most one" not in question
        or f"denominator stays {cohort['n']}" not in question
        or not re.search(r"worst-case rate to be at or below", question)
    ):
        return None
    bounds = AuditBounds(int(cohort["n"]), int(cohort["done"]), int(recorded["bad"]))
    if not 0 <= bounds.recorded <= bounds.adjudicated <= bounds.cohort:
        return None
    return bounds


@dataclass(frozen=True)
class TestSlot:
    """A signed test slot: price, sample, and dates."""

    name: str
    arm_cost_usd: Decimal
    fee_usd: Decimal
    needed_per_arm: int
    available_per_arm: int
    per_arm_per_day: int
    review_days: int
    starts_on: date

    @property
    def delivery_days(self) -> int:
        return ceil(self.needed_per_arm / self.per_arm_per_day)

    @property
    def result_on(self) -> date:
        return self.starts_on + timedelta(days=self.delivery_days + self.review_days)

    @property
    def total_usd(self) -> Decimal:
        return 2 * self.arm_cost_usd + self.fee_usd

    @property
    def has_sample(self) -> bool:
        return self.available_per_arm >= self.needed_per_arm


def month_day(text: str, year: int) -> date | None:
    """Return the one month-day named in the text, if it names exactly one."""
    found = {(m[1], int(m[2])) for m in _MONTH_DAY.finditer(text)}
    if len(found) != 1:
        return None
    month, day = next(iter(found))
    try:
        return date(year, _MONTHS.index(month) + 1, day)
    except ValueError:
        return None


def _count(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text, re.I)
    return None if match is None else int(match[1])


def signed_test_slots(note: str, year: int) -> tuple[TestSlot, ...]:
    """Read the test slots that a signed placement note prices in full."""
    review = re.search(r"\ballow (\w+) (?:more )?days after delivery", note, re.I)
    if review is None:
        return ()
    review_days = _WORDS.get(review[1].lower()) or (
        int(review[1]) if review[1].isdigit() else None
    )
    iso = re.search(r"\bbegins (\d{4}-\d\d-\d\d)", note)
    start = date.fromisoformat(iso[1]) if iso else month_day(note, year)
    if review_days is None or start is None:
        return ()

    slots = [
        TestSlot(m["name"].lower(), Decimal(m["usd"]) / 2, Decimal(0), int(m["need"]),
                 int(m["have"]), int(m["rate"]), review_days, start)
        for m in re.finditer(
            r"(?P<name>[A-Z]\w+) costs \$(?P<usd>[\d.]+) total, needs (?P<need>\d+)"
            r"(?: assigned users)? per arm, (?P<rest>[^.]*)\.", note
        )
        for m in [_slot_counts(m)]
        if m is not None
    ]
    if slots:
        return tuple(slots)

    price = re.search(r"\$([\d.]+) (?:for each|per) arm", note)
    fee = re.search(r"setup is \$([\d.]+) once", note)
    need = _count(r"(?:each arm must book|slot takes) (\d+)", note)
    have = _count(r"(\d+) available per arm", note)
    rate = _count(r"(\d+) (?:assigned )?per arm (?:per|each) day", note)
    if None in (price, need, have, rate) or not rate or (
        fee is None and "no setup charge" not in note
    ):
        return ()
    return (
        TestSlot("test", Decimal(price[1]), Decimal(fee[1]) if fee else Decimal(0),
                 need, have, rate, review_days, start),
    )


def _slot_counts(match: re.Match[str]) -> dict[str, str] | None:
    rest = match["rest"]
    have = re.search(r"has (\d+) (?:available|approved)", rest)
    rate = re.search(r"delivers? (\d+) per arm per day", rest)
    if have is None or rate is None or rate[1] == "0":
        return None
    return {**match.groupdict(), "have": have[1], "rate": rate[1]}


__all__ = [
    "AuditBounds", "FixedOption", "OptionLeg", "TestSlot", "audit_bounds",
    "fixed_options", "month_day", "per_market_limit_pct", "signed_test_slots",
]
