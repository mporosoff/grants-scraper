"""One official-source adapter for DARPA DO/QBI and IARPA research calls.

DARPA's public table JSON is the discovery inventory, not its truncated RSS
feed. Individual PA topics are verified on their linked program pages. IARPA's
open R&D table is the inventory; program status and proposal dates confirm
actionability. Neither program directories nor SAM.gov search are inventories.
"""

from collections import Counter
from datetime import date
import hashlib
from html import unescape
import json
import re
from urllib.parse import urljoin, urlparse

from scripts.solicitation_identity import normalized_number
from ..base import CanonicalOpportunity, SourceAdapter, to_iso_date
from ..http import PoliteClient
from ..registry import register


DARPA_LIST = "https://www.darpa.mil/json/opportunity.json"
IARPA_LIST = "https://www.iarpa.gov/engage-with-us/open-r-d-opportunities"
DARPA = "Defense Advanced Research Projects Agency (DARPA)"
IARPA = "Intelligence Advanced Research Projects Activity (IARPA)"
_CHILD = re.compile(r"darpapa(\d{2})(\d{2})(\d{2})")
_PARENT = re.compile(r"darpapa\d{4}")
_SPECIAL_NOTICE = re.compile(r"darpasn\d{4}")
_DARPA_SCOPE = re.compile(r"Disruption Opportunit(?:y|ies)|Quantum Benchmarking Initiative|\bQBIT?\b", re.I)
_NUMBER = re.compile(r"[A-Z][A-Z0-9]*(?:[-\s]+[A-Z0-9]+)*\d", re.I)
_LINK = re.compile(r'<a\b[^>]*href=[\"\']([^\"\']+)[\"\'][^>]*>(.*?)</a>', re.I | re.S)
_NON_CALL = re.compile(
    r"\b(?:request for information|RFI|sources sought|special notice|"
    r"proposers?[’']? day|industry day|information session|registration|"
    r"draft|forecast|presolicitation|pre-solicitation|future program)\b", re.I
)
_NOT_ACCEPTING = re.compile(
    r"\b(?:cancelled|canceled|withdrawn|not accepting|not (?:yet |currently )?open|no longer open|"
    r"not (?:a formal )?(?:request|solicitation)|"
    r"proposals are not (?:being )?(?:requested|accepted))\b|"
    r"\b(?:call|solicitation|opportunity|submissions?|proposals?|submission window)\s+"
    r"(?:(?:is|are|has been|have been)\s+)?(?:now\s+)?closed\b|"
    r"\bstatus\s*[:\-\u2013\u2014]\s*closed\b|"
    r"^\s*closed(?:\s*[:\u2014\u2013]|\s+-\s+|\s*$)|\(\s*closed\s*\)", re.I
)


def plain(html):
    html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html or "", flags=re.I | re.S)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def not_accepting(html):
    # Preserve standalone HTML status markers that disappear into prose when
    # flattened, without mistaking technical terms such as closed-loop for one.
    return bool(_NOT_ACCEPTING.search(plain(html))
                or re.search(r">\s*closed[.!]?\s*<", html or "", re.I))


def darpa_in_scope(row):
    text = " ".join(plain(row.get(field)) for field in (
        "title", "field_body_with_summary", "field_body_with_summary_1"
    ))
    return bool(_DARPA_SCOPE.search(text))


def darpa_excluded(row):
    text = " ".join(row.get(field) or "" for field in (
        "title", "field_body_with_summary", "field_body_with_summary_1"
    ))
    return not darpa_in_scope(row) or _NON_CALL.search(plain(row["title"])) or not_accepting(text)


def official_url(value, base, host, prefix=None):
    url = urljoin(base, unescape(value or ""))
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname not in {host, "www." + host}
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        return None
    if prefix and not parsed.path.startswith(prefix):
        return None
    return url


def notice_url(value):
    url = official_url(value, "https://sam.gov", "sam.gov")
    if url and re.fullmatch(r"/(?:workspace/contract/)?opp/[a-f0-9]{32}/view/?", urlparse(url).path, re.I):
        return url
    return None


def confirmed_notice_action(links, sponsor, number, expected_url=None):
    """Every exact action must be valid and agree on one notice identity."""
    links = [notice_url(link) for link in links]
    if not links or any(not link for link in links):
        raise ValueError(f"{sponsor} exact solicitation action missing or unsupported: {number}")
    notice_ids = {urlparse(link).path.rstrip("/").split("/")[-2].lower() for link in links}
    if expected_url:
        notice_ids.add(urlparse(expected_url).path.rstrip("/").split("/")[-2].lower())
    if len(notice_ids) != 1:
        raise ValueError(f"{sponsor} conflicting exact solicitation action: {number}")
    return links[0]


def parsed_date(text):
    # DARPA uses Sept./Nov.; IARPA uses full month names.
    text = re.sub(r"\bSept\.?", "Sep", plain(text), flags=re.I)
    text = re.sub(r"\b([A-Za-z]{3})\.", r"\1", text)
    return to_iso_date(text)


def current(close, opened, as_of):
    if not close:
        raise ValueError("Missing or unparseable research submission deadline")
    if opened and opened > close:
        raise ValueError("Inverted research submission window")
    if (date.fromisoformat(close) - as_of).days > 366 * 6:
        raise ValueError("Implausible research submission deadline")
    return as_of.isoformat() <= close and (not opened or opened <= as_of.isoformat())


def darpa_inventory(rows):
    if not isinstance(rows, list) or not rows or len(rows) > 2000:
        raise ValueError("DARPA opportunity inventory missing or unexpected shape")
    grouped = {}
    conflicts = set()
    required = {"title", "field_opportunity_number", "field_close_date", "field_external_url"}
    for row in rows:
        if not isinstance(row, dict) or not required.issubset(row):
            raise ValueError("DARPA opportunity row schema changed")
        number = plain(row["field_opportunity_number"])
        key = normalized_number(number)
        child = _CHILD.fullmatch(key)
        if not child:
            # QBI workshop Special Notices include summaryless join duplicates.
            # Exclude this observed event form without hiding other unknown calls.
            if _SPECIAL_NOTICE.fullmatch(key) and re.fullmatch(r"QBI workshops?", plain(row["title"]), re.I):
                continue
            if _PARENT.fullmatch(key):
                continue  # Recognized umbrellas are a legitimate non-child population.
            # A nonempty inventory is not sufficient proof of a healthy zero:
            # in-scope research rows with unknown identifiers mean parser drift.
            if not darpa_excluded(row):
                raise ValueError(f"Unrecognized DARPA research solicitation number: {number!r}")
            continue
        number = "DARPA-PA-" + "-".join(child.groups())
        row = {**row, "field_opportunity_number": number}
        prior = grouped.setdefault(key, dict(row))
        for field, value in row.items():
            if field in ("field_body_with_summary", "field_body_with_summary_1"):
                if len(value or "") > len(prior.get(field) or ""):
                    prior[field] = value
            elif prior.get(field) and value and prior[field] != value and field in required:
                conflicts.add(key)
            elif value and not prior.get(field):
                prior[field] = value
    # A child-shaped number alone does not establish Disruption/QBI scope.
    # Filter after joining summaries and before fetching any detail pages, so
    # an unrelated or explicitly closed program cannot fail this adapter.
    selected = [row for row in grouped.values() if not darpa_excluded(row)]
    for row in selected:
        if normalized_number(row["field_opportunity_number"]) in conflicts:
            raise ValueError(f"Conflicting DARPA inventory rows for {row['field_opportunity_number']}")
    return selected


def darpa_program_url(row):
    body = row.get("field_body_with_summary") or row.get("field_body_with_summary_1") or ""
    for href, _ in _LINK.findall(body):
        url = official_url(href, DARPA_LIST, "darpa.mil", "/research/programs/")
        if url:
            return url
    return None


def darpa_opportunity_block(html, number):
    # Scope dates and action links to the exact child, never its PA umbrella
    # or a neighboring special notice. Only standalone numbers start blocks.
    blocks = []
    for match in re.finditer(r"<p\b[^>]*>(.*?)</p>", html, re.I | re.S):
        key = normalized_number(plain(match.group(1)))
        if _CHILD.fullmatch(key) or _PARENT.fullmatch(key) or _SPECIAL_NOTICE.fullmatch(key):
            blocks.append(match)
    selected = [(index, match) for index, match in enumerate(blocks)
                if normalized_number(plain(match.group(1))) == normalized_number(number)]
    if len(selected) != 1:
        raise ValueError(f"DARPA program page must have one exact solicitation block for {number}")
    index, match = selected[0]
    end = blocks[index + 1].start() if index + 1 < len(blocks) else len(html)
    return html[match.end():end].split("</div>", 1)[0]


def labelled_date(block, label):
    text = plain(block)
    labels = re.findall(rf"\b{label}:", text, re.I)
    found = re.findall(rf"\b{label}:\s*([A-Za-z.]+ \d{{1,2}}, \d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})", text, re.I)
    dates = {parsed_date(value) for value in found}
    if labels and (len(labels) != len(found) or None in dates or len(dates) != 1):
        field = "submission deadline" if label == "Deadline" else "publication date"
        raise ValueError(f"DARPA {field} missing, unparseable or conflicting")
    return next(iter(dates)) if dates else None


def darpa_deadlines(block, number, url, html):
    """Accept the owned scalar deadline or the explicit Abstract/Proposal pair."""
    fields = [plain(item) for item in re.findall(r'<li\b[^>]*>(.*?)</li>', block, re.I | re.S)
              if re.match(r'^Deadline:', plain(item), re.I)]
    if not any(re.search(r'\b(?:Abstract|Proposal):', value, re.I) for value in fields):
        return labelled_date(block, 'Deadline'), []
    value = fields[0] if len(fields) == 1 else ''
    date_value = r'(?:[A-Za-z.]+ \d{1,2}, \d{4}|\d{4}-\d{2}-\d{2})'
    pair = re.fullmatch(r'Deadline:\s*(?P<abstract_label>Abstract):\s*(?P<abstract>' + date_value
                        + r')\s+(?P<proposal_label>Proposal):\s*(?P<proposal>' + date_value + r')', value, re.I)
    if len(re.findall(r'\bDeadline:', plain(block), re.I)) != 1 or not pair:
        raise ValueError('DARPA submission deadline missing, unparseable or conflicting')
    dates = {stage: parsed_date(pair[stage]) for stage in ('abstract', 'proposal')}
    if not all(dates.values()):
        raise ValueError('DARPA submission deadline missing, unparseable or conflicting')
    if dates['abstract'] > dates['proposal']:
        raise ValueError('Inverted research submission window')
    events = []
    for stage, kind in (('abstract', 'abstract'), ('proposal', 'application')):
        label = pair[stage + '_label']
        quote = value[pair.start(stage + '_label'):pair.end(stage)]
        events.append({
            'kind': kind, 'stage': kind, 'date': dates[stage], 'required': None, 'obligation': 'unknown',
            'note': f'{label} submission deadline for {number} on the official DARPA program page: {url}',
            'source_url': url, 'source_field': 'exact solicitation on official program page',
            'confidence': 'source_listed', 'date_status': 'known',
            'citation': {'document_url': url, 'citation_url': url,
                         'sha256': hashlib.sha256(html.encode('utf-8')).hexdigest(),
                         'section': number, 'quote': quote,
                         'structural_reference': {'field_label': label, 'solicitation_number': number}},
        })
    return dates['proposal'], events


def darpa_description(html, fallback):
    fragments = re.findall(r'<div\b[^>]*class="[^"]*field--name-(?:field-text|field-body-with-summary)\b[^"]*"[^>]*>(.*?)</div>', html, re.S)
    descriptions = []
    for fragment in fragments:
        if re.search(r"<h[1-6][^>]*>\s*(?:Opportunities|Opportunity|Office|Resources)\b", fragment, re.I):
            continue
        descriptions.append(plain(fragment))
    return " ".join(descriptions)[:11000] or fallback


def iarpa_inventory(html):
    table = re.search(r'<table\b[^>]*id=[\"\']rs[\"\'][^>]*>(.*?)</table>', html, re.I | re.S)
    if not table or not re.search(r"R\s*&\s*D\s*#", plain(table.group(1))):
        raise ValueError("IARPA open R&D table schema changed")
    rows = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table.group(1), re.I | re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
        if not cells:
            continue
        if len(cells) != 2:
            raise ValueError("IARPA R&D row schema changed")
        title, number = plain(cells[0]), plain(cells[1])
        if _NON_CALL.search(title) or _NOT_ACCEPTING.search(title):
            continue
        if not title or not _NUMBER.fullmatch(number):
            raise ValueError("IARPA R&D row missing solicitation identity")
        urls = [official_url(href, IARPA_LIST, "iarpa.gov", "/research-programs/")
                for href, _ in _LINK.findall(cells[0])]
        url = next((url for url in urls if url), None)
        if not url:
            raise ValueError(f"IARPA research detail link missing for {number}")
        rows.append({"title": title, "number": number, "url": url})
    if not rows and not re.search(r"There are currently no open R&D Opportunities\.", plain(table.group(1))) and not re.search(r"<td\b", table.group(1), re.I):
        raise ValueError("IARPA empty table lacks an explicit no-open-calls result")
    return rows


def iarpa_fields(html):
    fields = {}
    for label, value in re.findall(
        r'<h3\b[^>]*class="[^"]*baa_content_block-label[^"]*"[^>]*>(.*?)</h3>\s*'
        r'<p\b[^>]*class="[^"]*baa_content_block-content[^"]*"[^>]*>(.*?)</p>', html, re.S | re.I
    ):
        label, value = plain(label).casefold(), plain(value)
        if label in fields and fields[label] != value:
            raise ValueError(f"IARPA conflicting solicitation field: {label}")
        fields[label] = value
    return fields


class DarpaIarpaAdapter(SourceAdapter):
    slug = "darpa-iarpa"
    display_name = "DARPA / IARPA research solicitations"
    source_type = "Federal"
    enabled = True
    min_records = 0  # Verified empty inventories are a healthy result.
    max_records = 200
    retain_on_failure = False  # Withdrawn calls must not survive a failed refresh.

    def __init__(self):
        super().__init__()
        self._client = PoliteClient()

    def fetch(self):
        self.diagnostics = {}
        payload = {"darpa": None, "iarpa": None, "pages": {}, "partition_errors": {}}
        # These are independent official inventories. An outage in one must not
        # discard freshly verified calls from the other or certify withdrawal.
        for partition in ("darpa", "iarpa"):
            try:
                if partition == "darpa":
                    raw = json.loads(self._client.get_text(DARPA_LIST))
                    urls = {darpa_program_url(row) for row in darpa_inventory(raw)} - {None}
                else:
                    raw = self._html(IARPA_LIST)
                    urls = {row["url"] for row in iarpa_inventory(raw)}
                if len(urls) + len(payload["pages"]) > self.max_records:
                    raise ValueError("Research detail inventory exceeds fetch bound")
                pages = {url: self._html(url) for url in sorted(urls)}
                payload[partition] = raw
                payload["pages"].update(pages)
            except Exception as error:  # Same per-source isolation as the registry.
                payload["partition_errors"][partition] = f"{type(error).__name__}: {error}"
        return payload

    def _html(self, url):
        html = self._client.get_text(url)
        # DARPA sometimes labels UTF-8 HTML as ISO-8859-1 in its HTTP header.
        if re.search(r'charset=["\s]*utf-8', html, re.I):
            try:
                return html.encode("latin-1").decode("utf-8")
            except UnicodeError:
                pass
        return html

    def parse(self, payload):
        as_of = self.context.get("as_of") or date.today()
        rows = darpa_inventory(payload["darpa"]) if payload["darpa"] is not None else []
        iarpa_rows = iarpa_inventory(payload["iarpa"]) if payload["iarpa"] is not None else []
        pages = payload["pages"]
        skipped = Counter()
        opportunities = {}
        date_overrides = []

        for row in rows:
            number = plain(row["field_opportunity_number"]).upper()
            summary = plain(row.get("field_body_with_summary") or row.get("field_body_with_summary_1"))
            url = darpa_program_url(row)
            if not url:
                raise ValueError(f"DARPA required official route missing or unsupported: {number}")
            if url not in pages:
                raise ValueError(f"DARPA detail page missing: {url}")
            block = darpa_opportunity_block(pages[url], number)
            if not_accepting(block):
                skipped["darpa_not_accepting"] += 1
                continue
            try:
                close, additional = darpa_deadlines(block, number, url, pages[url])
                opened = labelled_date(block, "Published")
            except ValueError as error:
                raise ValueError(f'{error}: {number} on {url}') from None
            if not opened:
                raise ValueError(f"DARPA publication date missing or unparseable: {number}")
            for event in additional:
                current(event['date'], opened, as_of)  # Validate every stage, including an expired abstract.
            if not current(close, opened, as_of):
                skipped["darpa_outside_submission_window"] += 1
                continue
            # Positive admission proof is relevant only after the exact call's
            # explicit status and verified date window leave it actionable.
            if not re.search(r"inviting submissions|solicit|invites? proposals|"
                             r"\b(?:DSO|DARPA) is issuing (?:a|an) Disruption Opportunity\b", summary, re.I):
                raise ValueError(f"DARPA child research submission evidence missing: {number}")
            if not notice_url(row["field_external_url"]):
                raise ValueError(f"DARPA required official route missing or unsupported: {number}")
            links = [href for href, label in _LINK.findall(block) if re.search(r"solicitation", plain(label), re.I)]
            # Both sources must identify the same notice. The public and
            # workspace SAM routes are equivalent presentations of that ID.
            action = confirmed_notice_action(links, "DARPA", number, row["field_external_url"])
            if close != row["field_close_date"]:
                date_overrides.append({"number": number, "listing_date": row["field_close_date"], "program_date": close, "source_url": url})
            description = darpa_description(pages[url], summary)
            # The official topic terms supply technical context to opaque names.
            topics = plain(row.get("field_research_topics", "")).replace("|", "; ")
            opportunities[("darpa", normalized_number(number))] = CanonicalOpportunity(
                title=plain(row["title"]), external_id="darpa-" + normalized_number(number),
                opportunity_number=number, agency=DARPA, url=action,
                description=f"{summary} {description} Research topics: {topics}",
                posted_date=opened, close_date=close,
                deadline_note=(f"See the cited Abstract and Proposal submission stages for {number}: {url}"
                               if additional else f"Submission deadline for {number} on the official DARPA program page: {url}"),
                additional_deadlines=additional,
            )
            # Use the exact page as deadline provenance while preserving the
            # direct solicitation as the card's action link.
            opportunities[("darpa", normalized_number(number))].extra["deadline_page"] = url
            if additional:
                opportunities[("darpa", normalized_number(number))].extra['close_date_kind'] = 'submission_window_end'

        for row in iarpa_rows:
            html = pages.get(row["url"])
            if html is None:
                raise ValueError(f"IARPA detail page missing: {row['url']}")
            statuses = {plain(value).casefold() for value in re.findall(
                r'<p\b[^>]*class="[^"]*baa_content_status[^"]*"[^>]*>(.*?)</p>', html, re.I | re.S
            )}
            if not statuses:
                raise ValueError(f"IARPA solicitation status markup missing: {row['url']}")
            if len(statuses) != 1:
                raise ValueError(f"IARPA conflicting research solicitation status: {row['number']}")
            status_text = next(iter(statuses))
            if _NON_CALL.search(status_text) or _NOT_ACCEPTING.search(status_text) or re.search(r"\bclosed\b", status_text):
                skipped["iarpa_not_open_research"] += 1
                continue
            if not re.fullmatch(r"(?:broad agency announcement(?:\s*\(baa\))?|research solicitation|baa)\s*[-:\u2013\u2014]?\s*open", status_text):
                raise ValueError(f"IARPA unrecognized research solicitation status: {row['number']}")
            fields = iarpa_fields(html)
            if not fields:
                raise ValueError(f"IARPA solicitation date markup missing: {row['url']}")
            # Closing Date is administrative, not evidence that submissions
            # remain possible. Only a recognized proposal deadline can admit.
            date_text = fields.get("proposal due date")
            close = parsed_date(date_text)
            opened = parsed_date(fields.get("release date"))
            if fields.get("release date") and not opened:
                raise ValueError(f"IARPA release date unparseable: {row['number']}")
            if not current(close, opened, as_of):
                skipped["iarpa_outside_submission_window"] += 1
                continue
            # Link identity must match the listing's solicitation, not an RFI
            # or proposers' day link elsewhere on the same program page.
            links = [href for href, label in _LINK.findall(html)
                     if normalized_number(plain(label)) == normalized_number(row["number"])]
            action = confirmed_notice_action(links, "IARPA", row["number"])
            description = re.search(r'<meta\b[^>]*name="description"[^>]*content="([^"]*)"', html, re.I)
            description = plain(description.group(1)) if description else row["title"]
            key = ("iarpa", normalized_number(row["number"]))
            opportunity = CanonicalOpportunity(
                title=row["title"], external_id="iarpa-" + key[1],
                opportunity_number=row["number"], agency=IARPA, url=action,
                description=description, posted_date=opened, close_date=close,
                deadline_note=f"Research proposal deadline on the official IARPA program page: {row['url']}",
                extra={"deadline_page": row["url"]},
            )
            if key in opportunities and opportunities[key] != opportunity:
                raise ValueError(f"Conflicting IARPA rows for {row['number']}")
            opportunities[key] = opportunity

        self.diagnostics = {
            "darpa_individual_topics": len(rows), "iarpa_open_rows": len(iarpa_rows),
            "sponsor_counts": dict(Counter(key[0] for key in opportunities)),
            "skipped": dict(skipped), "program_date_overrides": date_overrides,
            "iarpa_explicit_empty": not iarpa_rows and "There are currently no open R&D Opportunities." in plain(payload["iarpa"]),
        }
        return list(opportunities.values())

    def collect(self):
        payload = self.fetch()
        opportunities = []
        partitions = []
        combined = {"darpa_individual_topics": 0, "iarpa_open_rows": 0, "sponsor_counts": {},
                    "skipped": {}, "program_date_overrides": [], "iarpa_explicit_empty": False}
        for partition in ("darpa", "iarpa"):
            state = {"id_prefix": f"{self.slug}:{partition}-", "source": partition.upper(),
                     "status": "refreshed", "healthy": True}
            try:
                if payload.get(partition) is None:
                    raise RuntimeError(payload.get("partition_errors", {}).get(partition, "Official inventory unavailable"))
                part = {"darpa": None, "iarpa": None, "pages": payload["pages"], partition: payload[partition]}
                opportunities.extend(self.parse(part))
                diagnostics = self.diagnostics
                for key in ("darpa_individual_topics", "iarpa_open_rows"):
                    combined[key] += diagnostics[key]
                for key in ("sponsor_counts", "skipped"):
                    combined[key] = dict(Counter(combined[key]) + Counter(diagnostics[key]))
                combined["program_date_overrides"].extend(diagnostics["program_date_overrides"])
                combined["iarpa_explicit_empty"] |= diagnostics["iarpa_explicit_empty"]
            except Exception as error:  # A parser failure also stays within its sponsor.
                state.update(status="failed", healthy=False, error=f"{type(error).__name__}: {error}")
            partitions.append(state)
        self.diagnostics = combined | {"partitions": partitions}
        if not all(part["healthy"] for part in partitions):
            self.diagnostics.update(partial_failure=True, failure_class="upstream_partition_failure",
                failure_reason="; ".join(part["error"] for part in partitions if not part["healthy"]))
        if not any(part["healthy"] for part in partitions):
            raise RuntimeError("All official source partitions unavailable")
        records = []
        for opportunity in opportunities:
            record = opportunity.to_record(slug=self.slug, source=self.display_name, source_type=self.source_type)
            if any(event.get('kind') == 'abstract' for event in record['deadlines']):
                record.update(has_preliminary_stage=True, preliminary_stage_type='abstract', preliminary_required=None)
            for deadline in record["deadlines"]:
                deadline["source_url"] = opportunity.extra["deadline_page"]
                deadline["source_field"] = "exact solicitation on official program page"
            records.append(record)
        return records


register(DarpaIarpaAdapter())
