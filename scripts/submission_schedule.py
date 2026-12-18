"""Deterministic submission selection shared by catalog/feed/change consumers.

The browser/Worker implementation in assets/submission-schedule.js is checked
against these same fixtures. Selection does not alter source close_date or
infer applicant eligibility. It explains explicitly owned prerequisites.
"""
from copy import deepcopy
from datetime import date
import re
from urllib.parse import urlparse

VERSION = 2
PRELIMINARY = {'letter_of_intent', 'concept_paper', 'white_paper', 'preapplication', 'preproposal', 'abstract'}
FULL = {'application', 'estimated_application', 'full_application', 'proposal'}
KINDS = PRELIMINARY | FULL | {'submission', 'internal'}


def valid_date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _same_application_document(requested, served):
    if requested == served and isinstance(requested, str) and requested:
        return True
    if not isinstance(requested, str) or not isinstance(served, str):
        return False
    if any('?' in value or '#' in value for value in (requested, served)):
        return False
    try:
        urls = [urlparse(value) for value in (requested, served)]
        if any(url.scheme != 'https' or url.username or url.password or url.port not in (None, 443)
               or url.hostname not in {'grants.gov', 'www.grants.gov', 'apply07.grants.gov'}
               or url.query or url.fragment for url in urls):
            return False
    except ValueError:
        return False
    return bool(re.fullmatch(r'/grantsws/rest/opportunity/att/download/[1-9][0-9]*', urls[0].path)
                and urls[0].path == urls[1].path)


def application_cycle_end(record):
    """Return the final application date proved by one owned fiscal-year field."""
    from scripts.notice_schedule import APPLICATION_CYCLES_VERSION, application_cycle_fields

    evidence = record.get('document_evidence') or {}
    document = evidence.get('document') or {}
    url, digest = document.get('url'), document.get('sha256')
    if (record.get('document_evidence_status') != 'current'
            or document.get('source_kind') != 'primary_notice'
            or not url or not _same_application_document(record.get('primary_document_url'), url)
            or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)):
        return None
    deadlines = record.get('deadlines') or []
    source = [event for event in deadlines if isinstance(event, dict)
              and event.get('kind') == 'application' and not event.get('evidence_id')
              and event.get('confidence') == 'official_structured'
              and event.get('source_field') == 'CloseDate'
              and event.get('date') == record.get('close_date')]
    if len(source) != 1:
        return None

    def owned(citation):
        return (isinstance(citation, dict) and citation.get('document_url') == url
                and citation.get('sha256') == digest and type(citation.get('page')) is int
                and citation['page'] > 0)

    groups = {}
    for fact in evidence.get('facts') or []:
        if (not isinstance(fact, dict) or fact.get('type') != 'deadline'
                or not isinstance(fact.get('id'), str) or not fact['id']
                or fact.get('deadline_kind') != 'application'
                or fact.get('parser_version') != APPLICATION_CYCLES_VERSION
                or fact.get('field_authority') != 'official_notice_field'
                or fact.get('application_class') not in ('new', 'unspecified') or fact.get('track')
                or fact.get('estimated') or fact.get('date_qualifier')
                or not owned(fact.get('citation')) or not owned(fact.get('cycle_citation'))):
            continue
        citation, cycle_citation = fact['citation'], fact['cycle_citation']
        reference = citation.get('structural_reference') or {}
        cycle_reference = cycle_citation.get('structural_reference') or {}
        quote = cycle_citation.get('quote')
        if (not isinstance(quote, str) or len(quote) > 500
                or citation['page'] != cycle_citation['page']
                or reference.get('field_label') != 'APPLICATION DEADLINE'
                or not reference.get('field_id')
                or reference.get('field_id') != cycle_reference.get('field_id')
                or cycle_reference.get('field_label') != 'APPLICATION DEADLINE'):
            continue
        key = (reference['field_id'], citation['page'], quote)
        groups.setdefault(key, []).append(fact)

    proved = set()
    for (_, _, quote), facts in groups.items():
        fields = application_cycle_fields(quote)
        if len(fields) != 1 or quote[:fields[0]['start']].strip() or quote[fields[0]['end']:].strip():
            continue
        pairs = [(row['cycle'], row['date']) for row in fields[0]['rows']]
        if (pairs[0][1] != record.get('close_date') or len(facts) != len(pairs)
                or len({fact['id'] for fact in facts}) != len(facts)
                or {(fact.get('cycle'), fact.get('date')) for fact in facts} != set(pairs)):
            continue
        first = next(fact for fact in facts if fact.get('cycle') == pairs[0][0])
        if source[0].get('document_evidence_id') != first.get('id'):
            continue
        if not all(any(event.get('evidence_id') == fact.get('id')
                       and event.get('kind') == 'application' and event.get('date') == fact.get('date')
                       and event.get('cycle') == fact.get('cycle')
                       and not event.get('estimated') and not event.get('date_qualifier')
                       for event in deadlines if isinstance(event, dict))
                   for fact in facts if fact is not first):
            continue
        proved.add(tuple(pairs))
    return next(iter(proved))[-1][1] if len(proved) == 1 else None


def events(record):
    declared = (record.get('deadlines') or []) + (record.get('submission_requirements') or [])
    result = [deepcopy(event) for event in declared
              if isinstance(event, dict) and event.get('kind') in KINDS
              and event.get('date_qualifier') != 'administrative']
    if (not any(event.get('kind') in FULL | {'submission'} or event.get('date') == record.get('close_date') for event in result)
        and not any(isinstance(event, dict) and event.get('date_qualifier') == 'administrative'
                    and event.get('date') == record.get('close_date') for event in declared)
        and valid_date(record.get('close_date'))):
        result.append({'kind': 'submission' if record.get('close_date_kind') == 'submission_window_end' else 'application',
                       'date': record['close_date'], 'time': record.get('deadline_time'),
                       'timezone': record.get('deadline_timezone'), 'source': record.get('source')})
    return result


def compatible(left, right):
    return all(not left.get(key) or not right.get(key) or left[key] == right[key]
               or 'unspecified' in (left[key], right[key]) for key in ('application_class', 'cycle', 'track'))


def required_gate(event):
    # A source-listed internal submission deadline is an institutional gate,
    # even when the older listing did not separately encode required=True.
    return event.get('required') is True or (event.get('kind') == 'internal' and event.get('required') is not False)


def next_submission(record, as_of=None, *, application_class='new'):
    today = (as_of or date.today()).isoformat() if not isinstance(as_of, str) else as_of
    if not valid_date(today):
        raise ValueError('Submission selection requires an ISO calendar date')
    all_events = events(record)
    relevant = [event for event in all_events
                if event.get('application_class') in (None, 'unspecified', application_class)]
    future = sorted((event for event in relevant if valid_date(event.get('date')) and event['date'] >= today),
                    key=lambda event: (event['date'], event.get('kind', ''), event.get('cycle') or '', event.get('track') or ''))
    if not future:
        future = sorted((event for event in relevant if event.get('kind') in FULL and event.get('rolling') is True
                         and event.get('date') is None), key=lambda event: (event.get('cycle') or '', event.get('track') or ''))
    if not future and application_class in {'new', 'continuation'}:
        continuation = [event for event in all_events if event.get('application_class') == 'continuation']
        future = sorted((event for event in continuation if event.get('kind') in FULL
                         and valid_date(event.get('date')) and event['date'] >= today),
                        key=lambda event: (event['date'], event['kind'], event.get('cycle') or '', event.get('track') or ''))
        if not future:
            future = [event for event in continuation if event.get('kind') in FULL and event.get('date') is None
                      and event.get('date_status') == 'unknown' and (event.get('obligation') == 'conditional'
                      or event.get('invitation_required') is True or event.get('prerequisite') == 'invitation')]
        if future:
            relevant = continuation
    result = {'version': VERSION, 'as_of': today, 'application_class': application_class,
              'date': None, 'event': None, 'access': 'not_listed', 'prerequisites': []}
    if not future:
        full = [event for event in relevant if event.get('kind') in FULL and valid_date(event.get('date'))]
        latest = max((event['date'] for event in full), default=None)
        recommended = bool(latest) and all(event.get('date_qualifier') in {'recommended', 'anticipated'} for event in full if event['date'] == latest)
        other_classes = [event for event in all_events if valid_date(event.get('date')) and event['date'] >= today]
        result['access'] = (('resubmission_only' if all(event.get('application_class') == 'resubmission' for event in other_classes)
                             else 'verify_stage') if other_classes
                            else 'verify_stage' if recommended
                            else 'closed' if any(valid_date(event.get('date')) for event in relevant)
                            else 'rolling' if record.get('rolling') else 'not_listed')
        return result
    chosen = future[0]
    result.update(date=chosen.get('date'), event=chosen, access='rolling' if chosen.get('rolling') is True and chosen.get('date') is None else 'open')
    if chosen.get('kind') == 'submission' or chosen.get('date_qualifier') == 'anticipated':
        result['access'] = 'verify_stage'
    preliminary = [event for event in relevant if compatible(event, chosen) and event.get('required') is not False
                   and ((chosen.get('kind') in FULL and event.get('kind') in PRELIMINARY)
                        or (chosen.get('kind') != 'internal' and event.get('kind') == 'internal'))]
    if chosen.get('kind') in FULL or preliminary:
        # Without explicit cycle identity, several historical cycles cannot be
        # joined by nearest-date proximity. Keep the full date and qualify access.
        if not chosen.get('cycle') and len({event.get('cycle') for event in preliminary if event.get('cycle')}) > 1:
            result['access'] = 'verify_prerequisite'
        else:
            result['prerequisites'] = preliminary
            uncertain = {'recommended', 'anticipated'}
            if any(required_gate(event) and event.get('date_qualifier') not in uncertain
                   and valid_date(event.get('date')) and event['date'] < today for event in preliminary):
                result['access'] = 'prerequisite_closed'
            elif any(required_gate(event) and (event.get('date_qualifier') in uncertain
                     or (not valid_date(event.get('date')) and event.get('rolling') is not True)) for event in preliminary):
                result['access'] = 'verify_prerequisite'
            elif any(event.get('required') is None and not required_gate(event) for event in preliminary):
                result['access'] = 'verify_prerequisite'
        if (chosen.get('kind') in FULL and result['access'] != 'prerequisite_closed'
            and not any(event.get('kind') in PRELIMINARY for event in all_events)
            and record.get('has_preliminary_stage') is True and record.get('preliminary_required') is not False):
            # A source-declared preliminary stage with no recovered event is
            # unresolved access, not proof that a new applicant can enter now.
            result['access'] = 'verify_prerequisite'
        if chosen.get('kind') in FULL and (chosen.get('invitation_required') is True or chosen.get('prerequisite') == 'invitation'
            or any(event.get('kind') in FULL and event.get('date') is None and compatible(event, chosen)
                   and event.get('invitation_required') is True for event in relevant)):
            result['access'] = 'invitation_required'
    opening = chosen.get('window_start')
    if chosen.get('application_class') == 'continuation':
        result['access'] = 'continuation_only'
    elif (result['access'] == 'open' and chosen.get('estimated') is not True
          and valid_date(opening) and valid_date(chosen.get('date'))
          and today < opening <= chosen['date']):
        result['access'] = 'not_yet_open'
    return result


def administrative_submission_closed(record, as_of=None):
    """An administrative source close cannot reopen completed submissions."""
    if record.get('rolling'):
        return False
    declared = (record.get('deadlines') or []) + (record.get('submission_requirements') or [])
    if not any(isinstance(event, dict) and event.get('date_qualifier') == 'administrative'
               and valid_date(event.get('date')) and event['date'] == record.get('close_date')
               for event in declared):
        return False
    classes = {'new'} | {event['application_class'] for event in events(record)
                        if isinstance(event.get('application_class'), str)
                        and event['application_class'] not in {'', 'unspecified'}}
    return all(next_submission(record, as_of, application_class=application_class)['access'] == 'closed'
               for application_class in classes)


def _invitation_evidence(record):
    title = record.get('title')
    quote = title[:500] if isinstance(title, str) else ''
    evidence = {'source_field': 'title', 'quote': quote,
        'source_url': record.get('detail_page') or record.get('funding_opportunity_url')
                      or record.get('primary_document_url')}
    if re.search(r'\bInvited\s+to\s+Apply\b', quote, re.I):
        return evidence
    if not re.search(r'\bSingle[ -]Source\b', quote, re.I):
        return None
    # A single-source title alone names restricted eligibility, not an invitation.
    # These source clauses explicitly identify the same single-source notice.
    pattern = re.compile(
        r'\bsingle[ -]source(?:\s+(?:competition|NOFO))?\s+that\s+will\s+invite\s+'
        r'(?:an?\s+)?applications?(?:\(s\))?\s+from\s+(?:(?:an?|the)\s+)?'
        r'eligible\s+organizations?(?:\(s\))?\s+to\s+apply\b|'
        r'\bNotice\s+of\s+Funding\s+Opportunity\s+\(NOFO\)\s+invites\s+a\s+'
        r'Single[ -]Source\s+application\s+for\s+the\s+eligible\s+organization\b', re.I)
    for field in ('description', 'eligibility_text'):
        value = record.get(field)
        match = pattern.search(value[:12000]) if isinstance(value, str) else None
        if match and len(match.group()) <= 500:
            evidence['restriction'] = {'source_field': field, 'quote': match.group()}
            return evidence
    return None


def project_invitation_access(record):
    """Project explicit notice-wide invitation evidence onto full submissions.

    Invitations mentioned by an ordinary open or staged call establish no global
    restriction. A single-source classification also requires its explicit clause.
    """
    result = deepcopy(record)
    evidence = _invitation_evidence(record)
    if evidence is None:
        return result
    declared = (result.get('deadlines') or []) + (result.get('submission_requirements') or [])
    # Preserve collection ownership and let the existing selector materialize
    # its close-date fallback before adding the access qualification.
    for event in events(result):
        if event not in declared:
            result['deadlines'] = (result.get('deadlines') or []) + [event]
    for field in ('deadlines', 'submission_requirements'):
        for event in result.get(field) or []:
            if isinstance(event, dict) and event.get('kind') in FULL:
                event.update(invitation_required=True, prerequisite='invitation',
                             invitation_evidence=deepcopy(evidence))
    return result


def project_two_step_prerequisite(record):
    """Retain one explicitly required, dated Step-1 before a matching Step-2.

    This source-owned pair does not infer numbered stages from document headings
    or apply an unrelated preliminary date to a full submission.
    """
    result = deepcopy(record)
    text = record.get('description')
    if not isinstance(text, str):
        return result
    text = text[:12000]
    obligations = list(re.finditer(r'\bonly proposers that submit a Step[ -]1 proposal '
        r'will be eligible to submit a Step[ -]2 proposal\b', text, re.I))
    if len(obligations) != 1:
        return result
    from scripts.extract_document_evidence import DATE_RE, parse_document_date
    pairs = list(re.finditer(r'\bStep[ -]1 proposals are due (?P<first>' + DATE_RE.pattern
        + r'),? and Step[ -]2 proposals are due (?P<second>' + DATE_RE.pattern + r')', text, re.I))
    labels = re.findall(r'\bStep[ -][12] proposals? (?:are|is) due\b', text, re.I)
    if len(pairs) != 1 or len(labels) != 2:
        return result
    pair = pairs[0]
    first, second = parse_document_date(pair['first']), parse_document_date(pair['second'])
    if not first or not second or first >= second or second != record.get('close_date'):
        return result
    full = [event for event in events(result) if event.get('kind') in FULL]
    if len(full) != 1 or full[0].get('date') != second:
        return result
    source_url = record.get('detail_page') or record.get('funding_opportunity_url') or record.get('primary_document_url')
    event = {'kind': 'preproposal', 'stage': 'preproposal', 'date': first, 'required': True,
        'source': str(record.get('source') or 'Official source') + ' synopsis',
        'source_url': source_url, 'source_field': 'description', 'confidence': 'source_listed',
        'citation': {'source_field': 'description', 'quote': pair.group(), 'source_url': source_url},
        'requirement_citation': {'source_field': 'description', 'quote': obligations[0].group(), 'source_url': source_url}}
    event.update({key: full[0][key] for key in ('application_class', 'cycle', 'track') if key in full[0]})
    preliminary = [item for item in events(result) if item.get('kind') in PRELIMINARY]
    if any(item != event for item in preliminary):
        return result  # Conflicting or differently owned stages need source review.
    if not preliminary:
        result['deadlines'] = (result.get('deadlines') or []) + [event]
    result.update(has_preliminary_stage=True, preliminary_required=True, preliminary_stage_type='preproposal')
    return result


def _nasa_roses(record):
    return (record.get('source') in {'Grants.gov', 'NASA ROSES'}
        and re.search(r'\bNASA\b', str(record.get('agency') or ''), re.I)
        and re.match(r'ROSES\s*(?:20)?\d{2}\s*:', str(record.get('title') or ''), re.I))


def project_nasa_listing_stage(record):
    """Expose the adapter's cited stage without inventing its obligation."""
    result = deepcopy(record)
    if not _nasa_roses(record) or record.get('source') != 'NASA ROSES':
        return result
    preliminary = [event for event in events(record) if event.get('kind') in PRELIMINARY]
    full = [event for event in events(record) if event.get('kind') in FULL]
    if len(preliminary) != 1 or len(full) != 1:
        return result
    gate = preliminary[0]; citation = gate.get('citation') or {}
    quote = citation.get('quote'); required = gate.get('required')
    if (gate.get('kind') not in {'preproposal', 'letter_of_intent'} or gate.get('stage') != gate['kind']
            or not valid_date(gate.get('date')) or full[0].get('date') != record.get('close_date')
            or not valid_date(record.get('close_date')) or gate['date'] >= record['close_date']
            or gate.get('source') != 'NASA ROSES' or gate.get('source_field') != 'source listing'
            or gate.get('source_url') != record.get('detail_page')
            or citation.get('source_url') != record.get('detail_page')
            or citation.get('source_field') != 'source listing' or not isinstance(quote, str) or not quote
            or quote not in str(record.get('close_date_note') or '')):
        return result
    if required is not None:
        label = 'Mandatory' if required is True else 'Optional' if required is False else None
        if (not label or gate.get('kind') != 'letter_of_intent' or not re.search(r'\(' + label + r' NOI\)', quote, re.I)
                or gate.get('requirement_citation') != citation):
            return result
    result.update(has_preliminary_stage=True, preliminary_required=required, preliminary_stage_type=gate['kind'])
    return result


def project_nasa_prerequisite(record):
    """Project an explicit ROSES gate owned by the current official notice."""
    result = deepcopy(record)
    if not _nasa_roses(record) or not isinstance(record.get('description'), str):
        return result
    text = record['description'][:12000]
    if re.search(r'\b(?:Step[ -]1 proposals?|NOIs?|Notices? of Intent)\s+'
                 r'(?:are\s+|is\s+)?(?:optional|not required|not requested)\b|'
                 r'\bNeither NOIs? nor Step[ -]1 Proposals?\b', text, re.I):
        return result
    from scripts.extract_document_evidence import DATE_RE, parse_document_date
    step_pair = re.compile(r'\bStep[ -]1 proposals are due(?: by)? (?P<first>' + DATE_RE.pattern
        + r'),? and Step[ -]2 proposals are due(?: by)? (?P<second>' + DATE_RE.pattern + r')', re.I)
    noi_label = r'Mandatory (?:NOIs?|Notices? of Intent)(?:\s+\(see Section [\d.]+\))?'
    noi_pair = re.compile(r'\b' + noi_label + r' are due(?: by)? (?P<first>' + DATE_RE.pattern
        + r'),? and (?:full )?proposals are due(?: by)? (?P<second>' + DATE_RE.pattern + r')', re.I)
    headers = list(re.finditer(r'\A\s*PLEASE NOTE: this program has MANDATORY Notices of Intent, '
        r'which are due via NSPIRES by (?P<date>' + DATE_RE.pattern + r')', text, re.I))
    steps, nois = list(step_pair.finditer(text)), list(noi_pair.finditer(text))
    if bool(steps) == bool(nois or headers):
        return result  # Absent or competing stage families are not one owned pair.
    if headers:
        first, second = parse_document_date(headers[0]['date']), record.get('close_date')
        date_quote = headers[0].group()
    else:
        pairs = steps or nois
        dates = {(parse_document_date(pair['first']), parse_document_date(pair['second'])) for pair in pairs}
        if len(dates) != 1:
            return result
        first, second = next(iter(dates))
        date_quote = pairs[0].group()
    if not first or not valid_date(second) or first >= second or second != record.get('close_date'):
        return result
    if steps:
        obligations = list(re.finditer(r'\bStep[ -]2 proposals cannot be submitted if a '
            r'Step[ -]1 proposal was not submitted\b|\bonly proposers (?:that|who) submit a '
            r'Step[ -]1 proposal (?:will be|are) eligible to submit a Step[ -]2 proposal\b', text, re.I))
        declarations = list(re.finditer(r'\bStep[ -](?P<step>[12]) proposals? '
            r'(?:are due(?: by)?|due date is) (?P<date>' + DATE_RE.pattern + r')', text, re.I))
        if (not obligations or {parse_document_date(match['date']) for match in declarations
                               if match['step'] == '1'} != {first}
                or {parse_document_date(match['date']) for match in declarations
                    if match['step'] == '2'} != {second}):
            return result
        requirement = obligations[0].group()
        kind = 'preproposal'
    else:
        declarations = list(re.finditer(r'\b(?:' + noi_label + r' are due(?: by)?|'
            r'MANDATORY Notices of Intent, which are due via NSPIRES by) (?P<date>'
            + DATE_RE.pattern + r')', text, re.I))
        if {parse_document_date(match['date']) for match in declarations} != {first}:
            return result
        requirement = date_quote
        kind = 'letter_of_intent'
    full = [event for event in events(record) if event.get('kind') in FULL]
    source_url = record.get('detail_page') or record.get('funding_opportunity_url') or record.get('primary_document_url')
    preliminary = [event for event in events(record) if event.get('kind') in PRELIMINARY
        and not (kind == 'letter_of_intent' and event.get('kind') == 'preproposal'
            and event.get('date') is None and event.get('required') is None
            and event.get('source') == 'Grants.gov synopsis text'
            and event.get('source_url') == source_url
            and event.get('confidence') == 'machine_extracted_needs_verification'
            and not any(event.get(key) for key in ('evidence_id', 'document_evidence_id',
                'citation', 'requirement_citation', 'stage', 'cycle', 'track', 'application_class')))]
    if (len(full) != 1 or full[0].get('date') != second or record.get('preliminary_required') is False
            or (headers and (record.get('source') != 'Grants.gov'
                or full[0].get('confidence') != 'official_structured'
                or full[0].get('source_field') != 'CloseDate' or full[0].get('source_url') != source_url))
            or len(preliminary) > 1 or (preliminary and
                (preliminary[0].get('kind') != kind or preliminary[0].get('date') != first
                 or preliminary[0].get('required') is False or not compatible(preliminary[0], full[0])))):
        return result
    if urlparse(str(source_url or '')).hostname not in {
            'grants.gov', 'www.grants.gov', 'nspires.nasaprs.com', 'solicitation.nasaprs.com'}:
        return result
    if preliminary:
        event = next(item for field in ('deadlines', 'submission_requirements')
                     for item in (result.get(field) or []) if item == preliminary[0])
    else:
        event = {'kind': kind, 'stage': kind, 'date': first,
            'source': record['source'] + ' synopsis', 'source_url': source_url,
            'source_field': 'description', 'confidence': 'source_listed',
            'citation': {'source_field': 'description', 'quote': date_quote, 'source_url': source_url}}
        event.update({key: full[0][key] for key in ('application_class', 'cycle', 'track') if key in full[0]})
        result['deadlines'] = (result.get('deadlines') or []) + [event]
    prior_requirement = event.get('requirement_citation') or {}
    retain_requirement = (event.get('required') is True and prior_requirement.get('source_field') == 'description'
        and prior_requirement.get('source_url') == source_url and isinstance(prior_requirement.get('quote'), str)
        and bool(prior_requirement['quote']) and prior_requirement['quote'] in text)
    event.update(required=True, obligation='required')
    if not retain_requirement:
        event['requirement_citation'] = {'source_field': 'description', 'quote': requirement, 'source_url': source_url}
    result.update(has_preliminary_stage=True, preliminary_required=True, preliminary_stage_type=kind)
    return result


def project(record, as_of):
    result = project_nasa_prerequisite(project_nasa_listing_stage(
        project_two_step_prerequisite(project_invitation_access(record))))
    result['next_submission'] = next_submission(result, as_of)
    return result
