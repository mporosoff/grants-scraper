"""Build a rolling, machine-readable catalog change feed.

The daily workflow compares the catalog that was checked out at the start of
the run with the newly generated catalog. Events are retained for 90 days so a
weekly digest does not miss changes that occurred between mailings.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha1
from pathlib import Path
import json
from xml.sax.saxutils import escape, quoteattr

from scripts.build_feeds import (
    APP_URL,
    FEEDS_BASE,
    best_url,
    load_catalog,
    rfc3339,
)
from scripts.currentness import parse_date, record_is_current
from scripts.build_catalog import compact_catalog_payload, record_identity
from scripts.submission_schedule import events as submission_events, next_submission

SCHEMA_VERSION = 1
RETENTION_DAYS = 90
CLOSING_SOON_DAYS = 30
EVENT_LABELS = {
    "new": "New opportunity",
    "deadline_changed": "Deadline changed",
    'source_correction': 'Source interpretation corrected',
    "amended": "Opportunity amended",
    "status_changed": "Status changed",
    "closing_soon": "Closing soon",
    "closed_or_removed": "Closed or removed",
}


def source_submission_fields(record):
    """Compare source-owned values without reversible document enrichment."""
    fields = {key: record.get(key) for key in (
        'close_date', 'close_date_kind', 'deadline_time', 'deadline_timezone',
        'description', 'synopsis', 'source_summary')}
    owned = []
    keys = ('kind', 'date', 'time', 'timezone', 'required', 'rolling', 'application_class',
            'cycle', 'track', 'window_start', 'date_qualifier', 'prerequisite', 'invitation_required')
    for event in submission_events(record):
        if event.get('evidence_id'):
            continue
        event = dict(event)
        for key, original in (event.get('document_source_fields') or {}).items():
            if original['present']:
                event[key] = original['value']
            else:
                event.pop(key, None)
        owned.append({key: event[key] for key in keys if event.get(key) is not None})
    fields['events'] = sorted(owned, key=lambda event: json.dumps(event, sort_keys=True))
    return fields


def record_id(record: dict) -> str:
    return str(
        record.get("opportunity_id")
        or record.get("opportunity_number")
        or best_url(record)
    )


def _records(catalog: dict) -> dict[str, dict]:
    return {
        record_id(record): record
        for record in (catalog.get("opportunities") or [])
        if record_id(record)
    }


def _event_id(kind: str, record: dict, changed_at: str, detail: str = "") -> str:
    seed = "|".join((kind, record_id(record), changed_at[:10], detail))
    return sha1(seed.encode("utf-8")).hexdigest()[:20]


def _snapshot(record: dict) -> dict:
    fields = (
        "opportunity_id",
        "opportunity_number",
        "title",
        "agency",
        "source",
        "source_type",
        "status",
        "posted_date",
        "close_date",
        'deadlines', 'submission_requirements', 'next_submission', 'source_aliases',
        "last_updated",
        "version",
        "topic_areas",
        "disciplines",
        "applicant_types",
        "funding_instruments",
        "award_floor",
        "award_ceiling",
        "detail_page",
        "funding_opportunity_url",
        "primary_document_url",
    )
    return {field: record.get(field) for field in fields}


def independently_refreshed(record, source):
    """A healthy partition may verify removal while an unrelated partition fails."""
    if source.get("snapshot_complete") is False:
        return False  # A successful bounded observation cannot prove absence.
    partitions = (source.get("diagnostics") or {}).get("partitions") or []
    if partitions:
        matches = [part for part in partitions if isinstance(part, dict) and isinstance(part.get("id_prefix"), str) and part["id_prefix"]
                   and str(record.get("opportunity_id") or "").startswith(part["id_prefix"])]
        return bool(matches) and all(part.get("status") == "refreshed" and part.get("healthy") is True for part in matches)
    return source.get("status") == "refreshed" and source.get("healthy") is True


def diff_catalogs(
    previous: dict,
    current: dict,
    *,
    as_of: date | None = None,
    closing_days: int = CLOSING_SOON_DAYS,
) -> list[dict]:
    """Return actionable events between two catalog snapshots."""
    as_of = as_of or datetime.now(timezone.utc).date()
    changed_at = str(current.get("generated_at") or datetime.now(timezone.utc).isoformat())
    before = _records(previous)
    after = _records(current)
    aliases = {str(alias['opportunity_id']): record for record in after.values()
               for alias in record.get('source_aliases') or [] if alias.get('opportunity_id')}
    events: list[dict] = []

    def add(kind, record, detail="", **extra):
        events.append(
            {
                "id": _event_id(kind, record, changed_at, detail),
                "type": kind,
                "label": EVENT_LABELS[kind],
                "changed_at": changed_at,
                "opportunity_id": record_id(record),
                "detail": detail,
                "record": _snapshot(record),
                **extra,
            }
        )

    for ident, record in after.items():
        if not record_is_current(record, as_of)[0]:
            continue
        old = before.get(ident) or next((before[str(alias['opportunity_id'])] for alias in record.get('source_aliases') or []
                                       if str(alias.get('opportunity_id')) in before), None)
        if old is None:
            if record.get('source_observation') != 'reverified_existing_call':
                add("new", record, "First appeared in the public catalog")
        else:
            old_status = old.get("status")
            new_status = record.get("status")
            if old_status != new_status:
                add(
                    "status_changed",
                    record,
                    f"{old_status or 'not listed'} → {new_status or 'not listed'}",
                    old_status=old_status,
                    new_status=new_status,
                )
            old_deadline = next_submission(old, as_of)['date']
            new_deadline = next_submission(record, as_of)['date']
            old_document = ((old.get('document_evidence') or {}).get('document') or {})
            new_document = ((record.get('document_evidence') or {}).get('document') or {})
            source_changed = (any(old.get(key) != record.get(key) for key in ('last_updated', 'version', 'api_revision'))
                              or bool(old_document.get('sha256') and new_document.get('sha256')
                                      and old_document['sha256'] != new_document['sha256']))
            if old_deadline != new_deadline:
                correction = (not source_changed and bool(old_document.get('sha256'))
                    and old_document['sha256'] == new_document.get('sha256')
                    and source_submission_fields(old) == source_submission_fields(record))
                add(
                    'source_correction' if correction else "deadline_changed",
                    record,
                    f"{old_deadline or 'not listed'} → {new_deadline or 'not listed'}",
                    old_deadline=old_deadline,
                    new_deadline=new_deadline,
                )
            if (
                old.get("last_updated") != record.get("last_updated")
                or old.get("version") != record.get("version")
                or (
                    ((old.get("document_evidence") or {}).get("document") or {}).get("sha256")
                    and ((record.get("document_evidence") or {}).get("document") or {}).get("sha256")
                    and ((old.get("document_evidence") or {}).get("document") or {}).get("sha256")
                    != ((record.get("document_evidence") or {}).get("document") or {}).get("sha256")
                )
            ):
                add("amended", record, "Official source record changed")

        submission = next_submission(record, as_of)
        deadline = parse_date(submission['date']) if submission['access'] == 'open' else None
        if deadline and as_of <= deadline <= as_of + timedelta(days=closing_days):
            previous_day = as_of - timedelta(days=1)
            old_submission = next_submission(old or {}, previous_day)
            old_deadline = parse_date(old_submission['date']) if old_submission['access'] == 'open' else None
            already_close = bool(
                old_deadline
                and previous_day
                <= old_deadline
                <= previous_day + timedelta(days=closing_days)
            )
            if not already_close:
                add(
                    "closing_soon",
                    record,
                    f"Deadline {deadline.isoformat()}",
                    deadline=deadline.isoformat(),
                )

    for ident, record in before.items():
        current_record = after.get(ident) or aliases.get(ident)
        lifecycle = (((current.get('diagnostics') or {}).get('additional_sources') or {}).get('lifecycle') or [])
        unresolved = [row for source in lifecycle for row in source.get('unresolved_records') or []]
        uncertain = any(ident in row.get('opportunity_ids', [])
                        or record_identity(record) in row.get('canonical_identities', []) for row in unresolved)
        if uncertain:
            continue  # Amended terms or unread source facts do not prove closure.
        if record_is_current(current_record or record, as_of)[1] in {'source_review_expired', 'invalid_source_review_date'}:
            continue
        # The source lifecycle filters terminal calls out of the live catalog.
        # Keep its explicit observation distinct from an uninformative absence.
        if not current_record and record.get("source") not in {None, "Grants.gov"}:
            source_state = (current.get("diagnostics") or {}).get("additional_sources") or {}
            for source in source_state.get("lifecycle") or []:
                if source.get("source") != record.get("source") or not (
                        source.get("healthy") or source.get('source_completeness') in {'complete', 'degraded'}):
                    continue
                for observed in source.get("observed_terminal_records") or []:
                    if (observed.get("opportunity_id") == ident
                            or observed.get("canonical_identity") == record_identity(record)):
                        current_record = {**record, **{k: observed[k] for k in (
                            "source", "status", "close_date", "deadlines", "last_updated", "version")
                            if k in observed}}
                        break
                if current_record:
                    break
        if current_record and record_is_current(current_record, as_of)[0]:
            continue
        # A source that deliberately withholds unsafe cached records during an
        # outage has not verified withdrawal. An independently known deadline
        # can still close; a missing current record alone cannot.
        if not current_record and record.get("source") not in {None, "Grants.gov"} and record_is_current(record, as_of)[0]:
            source_state = (current.get("diagnostics") or {}).get("additional_sources") or {}
            lifecycle = source_state.get("lifecycle") or []
            matching = [s for s in lifecycle if s.get("source") == record.get("source")
                        or str(record.get("opportunity_id") or "").startswith(str(s.get("slug")) + ":")]
            if not matching or not all(independently_refreshed(record, s) for s in matching):
                continue
            if any(record.get("opportunity_id") in s.get("withheld_ids", []) for s in matching):
                continue
            adapters = source_state.get("adapters") or []
            if any(a.get("source") == record.get("source") and not a.get("ok")
                   and not independently_refreshed(record, a) for a in adapters):
                continue
        if record_is_current(record, as_of - timedelta(days=1))[0]:
            add(
                "closed_or_removed",
                current_record or record,
                (
                    f"Official status is {current_record.get('status')}"
                    if current_record
                    else "No longer in the current catalog"
                ),
            )

    return events


def merge_history(
    prior_events: list[dict],
    new_events: list[dict],
    *,
    as_of: date | None = None,
    retention_days: int = RETENTION_DAYS,
) -> list[dict]:
    as_of = as_of or datetime.now(timezone.utc).date()
    cutoff = as_of - timedelta(days=retention_days)
    merged = {event.get("id"): event for event in prior_events if event.get("id")}
    merged.update({event["id"]: event for event in new_events})
    kept = []
    for event in merged.values():
        changed = parse_date(event.get("changed_at"))
        if changed and changed >= cutoff:
            kept.append(event)
    return sorted(
        kept,
        key=lambda event: (event.get("changed_at") or "", event.get("id") or ""),
        reverse=True,
    )


def build_atom(events: list[dict], updated: datetime) -> str:
    self_url = f"{FEEDS_BASE}/changes.xml"
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        "  <title>Funding Finder | opportunity changes</title>",
        f"  <link href={quoteattr(self_url)} rel=\"self\"/>",
        f"  <link href={quoteattr(APP_URL)}/>",
        f"  <id>{escape(self_url)}</id>",
        f"  <updated>{rfc3339(updated)}</updated>",
        "  <generator>Funding Finder</generator>",
    ]
    for event in events[:200]:
        record = event.get("record") or {}
        title = record.get("title") or "Untitled opportunity"
        url = best_url(record)
        lines.extend(
            [
                "  <entry>",
                f"    <title>{escape(event.get('label') or 'Opportunity update')}: {escape(title)}</title>",
                f"    <link href={quoteattr(url)}/>",
                f"    <id>urn:funding-finder:change:{escape(event['id'])}</id>",
                f"    <updated>{escape(str(event.get('changed_at')))}</updated>",
                f"    <category term={quoteattr(str(event.get('type') or 'changed'))}/>",
                f"    <summary>{escape(event.get('detail') or '')}</summary>",
                "  </entry>",
            ]
        )
    lines.append("</feed>")
    return "\n".join(lines) + "\n"


def refresh_current_generation_snapshots(
    feed: dict,
    catalog: dict,
    *,
    affected_ids,
) -> dict:
    """Refresh selected unpublished snapshots without inventing change events.

    A derived candidate keeps the original generation clock. Only events from
    that exact generation may receive its corrected record; historical events
    and all event identities, details, and timestamps remain intact.
    """
    stamp = catalog.get("generated_at")
    if not isinstance(stamp, str) or not stamp:
        raise ValueError("change_snapshot_generation_required")
    if isinstance(affected_ids, (str, bytes)):
        raise ValueError("change_snapshot_ids_required")
    selected = {str(value) for value in affected_ids}
    records = _records(compact_catalog_payload(catalog))
    if selected - records.keys():
        raise ValueError("change_snapshot_record_missing")
    refreshed = deepcopy(feed)
    for event in refreshed["events"]:
        identifier = str(event.get("opportunity_id"))
        if identifier in selected and event.get("changed_at") == stamp:
            event["record"] = deepcopy(_snapshot(records[identifier]))
    return refreshed


def render_change_feed(feed: dict) -> dict[str, bytes]:
    """Render a retained feed using its own clock and the normal Atom writer."""
    updated = datetime.fromisoformat(feed["generated_at"].replace("Z", "+00:00"))
    if updated.tzinfo is None:
        raise ValueError("change_feed_timezone_required")
    values = {
        "changes.json": json.dumps(feed, ensure_ascii=False, indent=2) + "\n",
        # JSON retains canonical records and evidence quotes; normalize only
        # the punctuation displayed by the Atom feed.
        "changes.xml": build_atom(feed["events"], updated).replace("\u2014", "-").replace("\u2013", "-"),
    }
    return {
        name: value.encode("utf-8")
        for name, value in values.items()
    }


def write_change_feed(
    previous: dict,
    current: dict,
    out_dir: Path,
    *,
    as_of: date | None = None,
) -> dict:
    as_of = as_of or datetime.now(timezone.utc).date()
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "changes.json"
    prior = []
    if json_path.exists():
        try:
            prior = json.loads(json_path.read_text(encoding="utf-8")).get("events") or []
        except (OSError, json.JSONDecodeError):
            prior = []
    new_events = diff_catalogs(previous, current, as_of=as_of)
    events = merge_history(prior, new_events, as_of=as_of)
    generated = datetime.now(timezone.utc)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": rfc3339(generated),
        "retention_days": RETENTION_DAYS,
        "events": events,
    }
    for name, raw in render_change_feed(payload).items():
        (out_dir / name).write_bytes(raw)
    return {
        "new_event_count": len(new_events),
        "retained_event_count": len(events),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the rolling catalog change feed.")
    parser.add_argument("--previous", required=True)
    parser.add_argument("--current", default="data/opportunities.js")
    parser.add_argument("--out", default="feeds")
    parser.add_argument("--as-of", type=date.fromisoformat)
    args = parser.parse_args(argv)
    summary = write_change_feed(
        load_catalog(Path(args.previous)),
        load_catalog(Path(args.current)),
        Path(args.out),
        as_of=args.as_of,
    )
    print(
        f"Wrote {summary['new_event_count']} new events; "
        f"{summary['retained_event_count']} retained."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
