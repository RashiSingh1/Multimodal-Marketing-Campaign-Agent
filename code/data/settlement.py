"""Settlement semantics for dated outcome and secondary reports.

``settles_on`` is the date an *open* review is expected to close. It is not a
record of when a finished review closed:

* every supplied report without a published value carries a future-facing
  ``settles_on`` date (for example "Qualification review still open for this
  cohort."), and the later report that closes it has a value and no date;
* every supplied report with a published value has ``settles_on = NULL``.

A report is therefore settled at a cutoff when it was published by the cutoff,
carries its measured value, and has no settlement still outstanding. A missing
date never settles a report whose value is missing, ``reported_on`` is never
copied into ``settles_on``, and a date that has passed does not stand in for a
value that was never published. See ``code/SETTLEMENT_SEMANTICS.md``.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Mapping

_OPERATIONAL_EXPORT = re.compile(
    r"^\s*operational\b.*\bexport\b",
    re.IGNORECASE | re.DOTALL,
)


def has_measured_value(record: Mapping[str, object]) -> bool | None:
    """Return whether the report published the counts its metric needs.

    ``None`` means the record has no value column at all, so only its date can
    be judged.
    """
    if not {"count", "numerator", "denominator"} & set(record):
        return None
    if "numerator" in record or "denominator" in record:
        return (
            record.get("numerator") is not None
            and record.get("denominator") is not None
        )
    return record.get("count") is not None


def is_settled(
    record: Mapping[str, object],
    settles_on: date | None,
    as_of: date,
) -> bool:
    """Return whether an already-published report is final at ``as_of``.

    ``settles_on`` is the parsed column value so each caller keeps its own date
    error handling.
    """
    measured = has_measured_value(record)
    if measured is None:
        return settles_on is not None and settles_on <= as_of
    if not measured:
        return False
    return settles_on is None or settles_on <= as_of


def is_operational_export(record: Mapping[str, object]) -> bool:
    """Return whether a report labels itself an unreconciled dashboard export.

    These rows reuse the qualifying event name but count raw submissions, so a
    newer export must not replace a signed reconciliation.
    """
    definition = record.get("measurement_definition")
    return isinstance(definition, str) and (
        _OPERATIONAL_EXPORT.search(definition) is not None
    )


__all__ = ["has_measured_value", "is_operational_export", "is_settled"]
