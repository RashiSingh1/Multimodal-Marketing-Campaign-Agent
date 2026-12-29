"""Say what each cited record shows: its counts, dates, status, and terms.

One sentence set per record, built only from that record's own fields.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from decimal import Decimal

from data.evidence_retriever import CaseEvidence, DeliveryEvidence
from data.request_loader import MarketingRequest


def record_notes(request: MarketingRequest, evidence: CaseEvidence) -> dict[str, str]:
    """Return ``{source_id: note}`` for every record in the case."""
    notes: dict[str, str] = {}
    for scope in evidence.scopes:
        row = scope.scope
        audience = ", ".join(
            str(row[name]) for name in ("region", "audience", "channel", "device", "os")
            if row.get(name)
        )
        cap = row.get("max_spend_usd")
        notes[str(row["scope_id"])] = (
            f"{'Eligible' if row.get('eligible') in (1, True) else 'Not eligible'}: "
            f"{audience}. " + (f"Scope spend cap {_usd(cap)}." if cap is not None else "No scope spend cap.")
        )
        for limit in scope.ad_limits:
            notes[str(limit["limit_id"])] = _limit(limit, request)
    for delivery in _deliveries(evidence):
        notes.update(_delivery(delivery, request))
    for ad in evidence.campaign_ads:
        copy = " ".join(str(ad.get("ad_copy") or "").split())
        media = [str(path) for path in ad.get("media_paths") or ()]
        shown = f"{media[0]} and {len(media) - 1} more images" if len(media) > 1 else "".join(media)
        notes[str(ad["ad_id"])] = (
            f"{'Peer' if str(ad.get('ad_source')).lower() == 'peer' else 'Client'} ad, "
            f"{ad.get('brand')}. Copy: \u201c{copy}\u201d Button: {ad.get('cta') or 'none'}. "
            f"Asset: {shown or 'text only'}."
        )
    return notes


def _deliveries(evidence: CaseEvidence) -> Iterator[DeliveryEvidence]:
    for scope in evidence.scopes:
        yield from scope.deliveries
    yield from evidence.peer_deliveries
    for comparison in evidence.comparisons:
        yield from comparison.deliveries


def _delivery(item: DeliveryEvidence, request: MarketingRequest) -> dict[str, str]:
    row = item.delivery
    ad_id, region = item.ad.get("ad_id"), item.scope.get("region") or item.scope.get("country")
    spend = Decimal(str(row["spend_usd"]))
    who = f"{ad_id} in {region}"
    notes = {
        str(row["delivery_id"]): (
            f"{who}, delivered {row['delivery_date']}: {_usd(spend)} spent, "
            f"{row.get('impressions') or 0:,} impressions, {row.get('clicks') or 0:,} clicks."
        )
    }
    for report in item.outcomes:
        record, count = report.record, report.record.get("count")
        event = str(record["event"]).replace("_", " ")
        if count is None:
            text = f"{who}: {event} count is still open."
        elif record.get("stage") == "outcome":
            text = f"{who}: {count:,} {event}, the qualifying outcome, from {_usd(spend)}"
            text += f" ({_usd(spend / count)} each)." if count else "."
        else:
            text = f"{who}: {count:,} {event}, an earlier step and not the qualifying outcome."
        newer = record["event"] == request.success_event and any(
            other.record["event"] == record["event"]
            and str(other.record["reported_on"]) > str(record["reported_on"])
            for other in item.outcomes
        )
        notes[str(record["report_id"])] = (
            text + _dates(record) + (" A later report replaces it." if newer else "")
        )
    for report in item.secondary_reports:
        record = report.record
        metric, top, base = str(record["metric"]).replace("_", " "), record.get("numerator"), record.get("denominator")
        if top is None or not base:
            text = f"{who}: {metric} is not final" + (f" for {base:,} reviewed." if base else ".")
        else:
            rate = Decimal(100 * top) / base
            text = f"{who}: {metric} {top:,} of {base:,} ({_plain(rate)}%), {record.get('window_days', 'unstated')}-day window"
            if record["metric"] == request.secondary_metric:
                limit = request.secondary_limit_pct
                met = rate <= limit if request.secondary_operator == "<=" else rate >= limit
                text += f", {'meets' if met else 'fails'} the {request.secondary_operator} {_plain(limit)}% limit"
            text += "."
        notes[str(record["report_id"])] = text + _dates(record)
    for segment in item.video_segments:
        record = segment.record
        start, end = record["segment_start_ms"] / 1000, record["segment_end_ms"] / 1000
        clicks = record.get("cta_clicks")
        notes[str(record["segment_report_id"])] = (
            f"{who}, {start:g}s to {end:g}s: {record['playbacks_at_start']:,} playbacks at the start, "
            f"{record['playbacks_at_end']:,} at the end"
            + (f", {clicks:,} button clicks" if clicks is not None else "")
            + f". Published {record['reported_on']}. Engagement only, not outcomes."
        )
    return notes


def _dates(record: Mapping[str, object]) -> str:
    due = record.get("settles_on")
    return f" Published {record['reported_on']}; " + (
        f"expected to settle {due}." if due else "settled, nothing outstanding."
    )


def _limit(record: Mapping[str, object], request: MarketingRequest) -> str:
    """Give a signed note's validity, cap, and exact terms."""
    active = max(str(record["effective_on"]), str(record["reported_on"])) <= request.as_of.isoformat()
    cap, units = record.get("max_spend_usd"), record.get("remaining_capacity")
    terms = " ".join(str(record["reason"]).split())
    return (
        f"Placement note for {record['ad_id']}, reported {record['reported_on']}, effective "
        f"{record['effective_on']}, {'in force' if active else 'not in force'} on {request.as_of.isoformat()}. "
        + (f"Cap {_usd(cap)}. " if cap is not None else "")
        + (f"Capacity left: {units}. " if units is not None else "")
        + f"Terms: \u201c{terms}\u201d"
    )


def _usd(value: object) -> str:
    amount = Decimal(str(value))
    return f"${amount:,.0f}" if amount == amount.to_integral() else f"${amount:,.2f}"


def _plain(value: Decimal) -> str:
    text = f"{value:.2f}"
    return text.rstrip("0").rstrip(".")
