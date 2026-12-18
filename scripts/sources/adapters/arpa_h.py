"""Current ARPA-H notices and submission stages from official program pages."""

from __future__ import annotations

from datetime import datetime
import hashlib
from html import unescape
import re
from urllib.parse import urljoin, urlparse

from ..base import CanonicalOpportunity, SourceAdapter
from ..http import PoliteClient
from ..registry import register


LIST_URL = "https://arpa-h.gov/explore-funding/open-funding-opportunities"
BASE_URL = "https://arpa-h.gov"
AGENCY = "Advanced Research Projects Agency for Health (ARPA-H)"

_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.I | re.S,
)
_TAG_RE = re.compile(r"<[^>]+>")
_NOTICE_RE = re.compile(r"(?:Solicitation\s+)?Notice\s+ID:\s*([A-Z0-9-]+)", re.I)
_SPECIAL_NOTICE_RE = re.compile(r"\bSpecial Notice(?: posting)?\s*\(?\s*(ARPA-H-SN-\d{2}-\d{3})\b", re.I)
_LIST_HEADING_RE = re.compile(r"<h2\b[^>]*>(.*?)</h2\s*>", re.I | re.S)
_LIST_RE = re.compile(r"<ul\b[^>]*>.*?</ul\s*>", re.I | re.S)
_ITEM_RE = re.compile(r"<li\b[^>]*>(.*?)</li\s*>", re.I | re.S)
_LIST_SECTIONS = {
    "accepting submissions": "open",
    "accepting select submissions": "select",
    "mission office isos": "iso",
}
_TRACK_RE = re.compile(r"\bTrack\s+([23])\b", re.I)
_REQUIRES_SUMMARY = re.compile(
    r"\bsummary(?: via the ARPA-H Solutions Site)? is required\b|"
    r"\bmust (?:first )?submit a Solution Summary\b", re.I,
)
_OPENING_RE = re.compile(r"^Accepting (?P<stage>summary|proposal) submissions starting\s+", re.I)
_ISOS_RE = re.compile(r"([A-Z][A-Za-z ]+Office ISO)\s*\((ARPA-H-SOL-\d{2}-\d{3})\)")
_DATE_RE = re.compile(
    r"(?:Proposal Due|Full Proposal Due|Proposal Package.*?Due|"
    r"Solution Summary Requested by|due no later than)\s*:?\s*"
    r"([A-Z][a-z]+\s+\d{1,2},\s+\d{4})",
    re.I,
)

_CLASSES = {
    "/explore-funding/programs/": "program",
    "/explore-funding/initiatives-and-sprints/": "initiative",
    "/explore-funding/sbir": "small_business",
}
_SHARED_UMBRELLA_SLUGS = frozenset({"stream", "ascent-ibo"})


def _plain(fragment):
    return re.sub(
        r"\s+", " ", unescape(_TAG_RE.sub(" ", fragment or ""))
    ).strip()


def _slug(path):
    return urlparse(path).path.rstrip("/").rsplit("/", 1)[-1]


def _date(text):
    found = _DATE_RE.search(text or "")
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def notice_schedule(html, url):
    """Use the common source-field reader; a summary is not a full proposal."""
    from scripts import extract_document_evidence as evidence
    content = html.encode('utf-8')
    containers, _ = evidence.extract_html_sections(content)
    document = {'url': url, 'sha256': hashlib.sha256(content).hexdigest()}
    facts = evidence.notice_schedule.extract_native(evidence, 'source-field', containers, document, None)
    return [_source_deadline(evidence, fact) for fact in facts]


def _source_deadline(evidence, fact):
    return {**evidence.citation_deadline(fact), "evidence_id": None,
            "source": "Official ARPA-H submission field", "source_field": "notice submission section",
            "confidence": "source_listed", "date_status": "known" if fact.get("date") else "unknown"}


def _blocks(containers, section, parent=None):
    return [(container, block) for container in containers for block in container["structure"]
            if section.fullmatch(block["section"]) and
            (parent is None or (len(block["heading_path"]) >= 2
                                and parent.fullmatch(block["heading_path"][-2])))]


def _number(blocks, pattern):
    ids = {match[1].upper() for _, block in blocks for match in pattern.finditer(block["text"])}
    return next(iter(ids)) if len(ids) == 1 else None


def _event(evidence, document, row, value, kind, *, scope=None, cohort="new", estimated=False):
    container, block = row
    start, end = (block["span"][0] + position for position in value.span("value"))
    label = "Required Solution Summary" if kind == "preapplication" else "Full Proposal"
    facts = evidence.notice_schedule.field_events(
        evidence, "source-field", container, document, None, label=label,
        start=start, end=end, field_id=block["block_id"], application_class=cohort)
    text = value["value"].strip().casefold()
    if not facts and kind == "application" and text in {"date varies", "dates to be announced"}:
        facts = [{"deadline_kind": kind, "stage": kind, "date": None,
                  "application_class": cohort,
                  "citation": evidence.citation_for(container, document, start, end, None), "id": None}]
    if len(facts) != 1 or (kind == "preapplication" and not facts[0].get("date")):
        raise ValueError("ARPA-H scope has an ambiguous submission date")
    fact = facts[0]
    fact.update(track=scope, estimated=estimated)
    if kind == "application":
        fact.update(obligation="conditional", prerequisite="preapplication")
    event = _source_deadline(evidence, fact)
    event["note"] = block["text"]
    return event


_SUMMARY = re.compile(r"Solution Summary Due\s*(?::|[-–—])\s*(?P<value>.+)", re.I)
_PROPOSAL = re.compile(r"(?:Full )?Proposal(?: Pitch Package)? Due\s*(?::|[-–—])\s*(?P<value>.+)", re.I)
_SUMMARY_LAST = re.compile(r"(?P<value>.+?)\s*[-–—]\s*Solution Summary Due", re.I)
_PROPOSAL_LAST = re.compile(r"(?P<value>.+?)\s*[-–—]\s*Full Proposal Due", re.I)
_SOLICITATION = re.compile(r"Solicitation Overview", re.I)
_KEY_DATES = re.compile(r"Key Dates\s*:?", re.I)
_SPECTRA_DATES = re.compile(r"Key Dates & Deliverables\s*:?", re.I)
_TA_TOPIC = re.compile(r"^(TA[1-9])\s*[-–—]", re.I)
_TA_DATES = re.compile(r"(?P<areas>TA[1-9](?:\s*&\s*TA[1-9])?)\s*:\s*(?P<value>.+)", re.I)
_PROGRAM_STATUS = re.compile(r"^Solicitation Status:\s*(?:Only\s+)?Accepting\s+(?P<select>Select\s+)?Submissions\b", re.I)


def _two_stages(evidence, document, blocks, patterns, *, scope=None, estimated=False,
                select=False):
    events = []
    for kind, pattern in zip(("preapplication", "application"), patterns):
        matches = [(row, value) for row in blocks if (value := pattern.fullmatch(row[1]["text"]))]
        if len(matches) != 1:
            raise ValueError(f"ARPA-H scope has an ambiguous {kind} field")
        row, value = matches[0]
        events.append(_event(evidence, document, row, value, kind, scope=scope,
                             cohort="continuation" if select else "new", estimated=estimated))
    return events


def _spectra_events(evidence, document, blocks, areas):
    """Read each date from its explicitly named technical area and stage."""
    stage = None
    cohort_by_area = {}
    events = {}
    current = []
    for row in blocks:
        text = row[1]["text"]
        if re.match(r"^1\)\s+Solution Summary Due\b", text, re.I):
            stage, current = "preapplication", []
        elif re.match(r"^2\)\s+Full Proposal Due\b", text, re.I):
            stage, current = "application", []
        elif stage and (value := _TA_DATES.fullmatch(text)):
            current = []
            for area in re.findall(r"TA[1-9]", value["areas"], re.I):
                area = area.upper()
                key = (area, stage)
                if key in events:
                    raise ValueError(f"ARPA-H SPECTRA repeats a {stage} field for {area}")
                current.append(key)
                events[key] = _event(evidence, document, row, value, stage, scope=area)
        elif current and stage == "preapplication" and re.search(r"\bclosed to new submissions\b", text, re.I):
            if any(cohort_by_area.get(area) == "new" for area, _ in current):
                raise ValueError("ARPA-H SPECTRA has conflicting scope availability")
            cohort_by_area.update((area, "continuation") for area, _ in current)
        elif current and (opening := _OPENING_RE.match(text)):
            opening_stage = "preapplication" if opening["stage"].casefold() == "summary" else "application"
            span = list(evidence.DATE_RE.finditer(text, opening.end()))
            start = evidence.parse_document_date(span[0].group()) if len(span) == 1 else None
            if (stage != opening_stage or not start
                    or any(not events[key]["date"] or start > events[key]["date"]
                           or events[key].get("window_start") for key in current)):
                raise ValueError("ARPA-H SPECTRA has an ambiguous window opening")
            for key in current:
                events[key]["window_start"] = start
                if stage == "preapplication":
                    if cohort_by_area.get(key[0]) == "continuation":
                        raise ValueError("ARPA-H SPECTRA has conflicting scope availability")
                    cohort_by_area[key[0]] = "new"
    if (len(areas) < 2 or areas != set(cohort_by_area) or "new" not in cohort_by_area.values()
            or set(events) != {(area, stage) for area in areas for stage in ("preapplication", "application")}
            or not any(_REQUIRES_SUMMARY.search(row[1]["text"]) for row in blocks)):
        raise ValueError("ARPA-H SPECTRA is missing an owned technical area submission stage")
    for (area, _), event in events.items():
        event["application_class"] = cohort_by_area[area]
    return list(events.values())


def _scoped_schedule(row, html):
    """Own the identity and stages of today's structured multi-part notices."""
    from scripts import extract_document_evidence as evidence

    content = html.encode("utf-8")
    containers, _ = evidence.extract_html_sections(content)
    document = {"url": row["url"], "sha256": hashlib.sha256(content).hexdigest()}
    identity = row["external_id"]
    selected = row["group"] == "select"
    if not row["track"]:
        access = {bool(match["select"]) for container in containers for block in container["structure"]
                  if (match := _PROGRAM_STATUS.match(block["text"]))}
        if access != {selected}:
            raise ValueError(f"ARPA-H detail disagrees with the listing for {identity}")

    if row["track"]:
        track = row["track"]
        access = "Closed to new submissions" if selected else "Accepting submissions"
        section = re.compile(rf"Track {track}\s+\([^)]+\):\s+{access}\.?", re.I)
        blocks = _blocks(containers, section, _SOLICITATION)
        number = _number(blocks, _SPECIAL_NOTICE_RE)
        scope = f"Track {track}"
        if not blocks:
            raise ValueError(f"ARPA-H ASCENT detail disagrees with the listing for {scope}")
        if not selected and not any(_REQUIRES_SUMMARY.search(block["text"]) for _, block in blocks):
            raise ValueError(f"ARPA-H ASCENT {scope} lacks a required summary statement")
        events = _two_stages(evidence, document, blocks, (_SUMMARY, _PROPOSAL), scope=scope,
                             select=selected)
    elif identity == "spectra":
        blocks = _blocks(containers, _SPECTRA_DATES, _SOLICITATION)
        overview = _blocks(containers, _SOLICITATION)
        number = _number(overview, _NOTICE_RE)
        areas = {match[1].upper() for _, block in overview if (match := _TA_TOPIC.match(block["text"]))}
        events = _spectra_events(evidence, document, blocks, areas)
    else:
        if identity == "ehi":
            cycle = re.compile(r"EHI Solicitation:\s*\d{4} Cycle", re.I)
            blocks = _blocks(containers, _KEY_DATES, cycle)
            number = _number(_blocks(containers, cycle), _NOTICE_RE)
            patterns = (_SUMMARY_LAST, _PROPOSAL_LAST)
        else:
            overview = _blocks(containers, _SOLICITATION)
            number = _number(overview, _NOTICE_RE)
            starts = [index for index, (_, block) in enumerate(overview) if _KEY_DATES.fullmatch(block["text"])]
            blocks = overview[starts[0] + 1:] if len(starts) == 1 else []
            patterns = (_SUMMARY, _PROPOSAL)
        estimated = any(re.search(r"\bDates are estimates\b", block["text"], re.I) for _, block in blocks)
        if not any(_REQUIRES_SUMMARY.search(block["text"]) for _, block in blocks):
            raise ValueError(f"ARPA-H {identity} is missing the preliminary requirement")
        events = _two_stages(evidence, document, blocks, patterns, estimated=estimated, select=selected)
    if not number:
        raise ValueError(f"ARPA-H detail lacks a unique official notice number for {identity}")
    return number, events


def listing_sections(html):
    """Find the official currentness groups, or identify the older listing shape."""
    headings = list(_LIST_HEADING_RE.finditer(html))
    sections = {}
    for index, heading in enumerate(headings):
        name = _LIST_SECTIONS.get(_plain(heading[1]).casefold())
        if name:
            if name in sections:
                raise ValueError("ARPA-H public opportunity canary failed: duplicate listing group")
            end = headings[index + 1].start() if index + 1 < len(headings) else len(html)
            sections[name] = html[heading.end():end]
    if headings and set(sections) != set(_LIST_SECTIONS.values()):
        raise ValueError("ARPA-H public opportunity canary failed: missing listing groups")
    return sections


def parse_listing(html):
    """Read current opportunity links only from their authoritative listing groups."""
    html = html or ""
    sections = listing_sections(html)
    rows = []
    seen = set()
    groups = ({group: " ".join(_LIST_RE.findall(sections[group])) for group in ("open", "select")}
              if sections else {None: html})
    for group, fragment in groups.items():
        for match in _ANCHOR_RE.finditer(fragment):
            href = unescape(match["href"])
            url = urljoin(BASE_URL, href)
            parsed = urlparse(url)
            path = parsed.path.rstrip("/")
            if parsed.scheme != "https" or parsed.netloc != "arpa-h.gov":
                continue
            kind = next((value for prefix, value in _CLASSES.items() if path.startswith(prefix)), None)
            title = _plain(match["title"])
            if not kind or not title or title.casefold().startswith("request for information"):
                continue
            identity = _slug(path)
            track = None
            if group and identity == "ascent":
                match = _TRACK_RE.search(title)
                if not match:
                    raise ValueError("ARPA-H ASCENT listing omitted track identity")
                track = match[1]
                if track == "2":
                    identity = "ascent-ibo"
            if identity in seen:
                if group and any(row["external_id"] == identity and row["group"] != group for row in rows):
                    raise ValueError(f"ARPA-H listing has conflicting submission access for {identity}")
                continue
            seen.add(identity)
            rows.append({"external_id": identity, "title": title, "url": url, "path": parsed.path,
                         "opportunity_class": kind, "group": group, "track": track})

    if sections:
        items = [_plain(item) for item in _ITEM_RE.findall(sections["iso"])]
        iso_text = "\n".join(item for item in items if _ISOS_RE.match(item))
    else:
        iso_text = _plain(html)
    for office, number in _ISOS_RE.findall(iso_text):
        identity = number.casefold()
        if identity in seen:
            continue
        seen.add(identity)
        rows.append({
            "external_id": number.upper(),
            "opportunity_number": number.upper(),
            "title": office.strip(),
            "url": LIST_URL,
            "path": None,
            "opportunity_class": "mission_office_iso",
            "description": (
                "ARPA-H Mission Office Innovative Solution Opening; submissions "
                "are accepted on a rolling basis."
            ),
        })
    return rows


class ArpaHAdapter(SourceAdapter):
    slug = "arpa-h"
    display_name = "ARPA-H"
    source_type = "Federal"
    enabled = True
    min_records = 6
    max_records = 30
    retain_on_failure = True

    def __init__(self, client=None):
        super().__init__()
        self._client = client or PoliteClient()

    def fetch(self):
        listing = self._client.get_text(LIST_URL)
        rows = parse_listing(listing)
        urls = {row["path"]: row["url"] for row in rows if row.get("path")}
        detail_pages = {path: self._client.get_text(url) for path, url in urls.items()}
        return {"listing_html": listing, "detail_pages": detail_pages}

    def parse(self, payload):
        rows = parse_listing(payload.get("listing_html") or "")
        class_counts = {}
        for row in rows:
            kind = row["opportunity_class"]
            class_counts[kind] = class_counts.get(kind, 0) + 1
        failures = []
        if len(rows) < self.min_records or len(rows) > self.max_records:
            failures.append(f"row_count_{len(rows)}")
        offices = {row["title"].casefold() for row in rows if row["opportunity_class"] == "mission_office_iso"}
        if class_counts.get("mission_office_iso") != 4 or len(offices) != 4:
            failures.append("mission_office_iso_count")
        grouped = any(row.get("group") for row in rows)
        required_classes = ("program",) if grouped else ("program", "initiative", "small_business")
        for required in required_classes:
            if not class_counts.get(required):
                failures.append(f"missing_{required}")
        if failures:
            raise ValueError(
                "ARPA-H public opportunity canary failed: " + ", ".join(failures)
            )

        opportunities = []
        pages = payload.get("detail_pages") or {}
        for row in rows:
            html = pages.get(row.get("path"), "")
            detail = _plain(html)
            if row.get("path") and not detail:
                raise ValueError(f"ARPA-H detail page missing for {row['path']}")
            scoped = row.get("group") and (row.get("track")
                or row["external_id"] in {"spectra", "surpass", "ehi"} or row["group"] == "select")
            if scoped:
                number, additional = _scoped_schedule(row, html)
                final = [item for item in additional if item["kind"] == "application"]
                # An individually assigned proposal date does not inherit its
                # already completed preliminary deadline as the lifecycle date.
                candidates = final if row["group"] == "select" else additional
                close_date = max((event["date"] for event in candidates if event.get("date")), default=None)
            else:
                notice = _NOTICE_RE.search(detail)
                number = row.get("opportunity_number")
                if notice and row["external_id"] not in _SHARED_UMBRELLA_SLUGS:
                    number = notice.group(1).upper()
                additional = notice_schedule(html, row["url"]) if row.get("path") else []
                close_date = _date(detail) or max(
                    (item["date"] for item in additional if item.get("date")), default=None)
            description = row.get("description") or (
                f"Current ARPA-H {row['opportunity_class'].replace('_', ' ')}. "
                f"{detail[:1800]}"
            )
            restricted = (row.get("group") == "select")
            if restricted:
                description = ("Accepting submissions from applicants who met earlier deadlines. " + description)
            opportunities.append(CanonicalOpportunity(
                title=row["title"],
                external_id=row["external_id"],
                opportunity_number=number,
                url=row["url"],
                agency=AGENCY,
                description=description,
                close_date=close_date,
                additional_deadlines=additional,
                extra={'close_date_kind': 'submission_window_end'} if additional else {},
                deadline_note=("See the ARPA-H notice for each submission stage."
                               if scoped else "Current date published on the official ARPA-H opportunity page."
                               if close_date else None),
                funding_categories=["Health"],
            ))
        self.diagnostics = {
            "official_current_rows": len(rows),
            "class_counts": dict(sorted(class_counts.items())),
            "with_notice_id": sum(bool(item.opportunity_number) for item in opportunities),
            "with_close_date": sum(bool(item.close_date) for item in opportunities),
        }
        return opportunities


register(ArpaHAdapter())
