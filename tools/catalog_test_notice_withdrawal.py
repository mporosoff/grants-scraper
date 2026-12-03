"""Remove one authenticated nonproduction notice without repeating generation."""
from datetime import datetime
import json
from pathlib import Path

from tools import release_candidate as c
from tools.catalog_record_withdrawal import record_hash, withdraw_catalog_records
from tools.catalog_roses_withdrawal import current_feed_outputs

IDENTIFIER = '364331'
NUMBER = '2028ENDTOENDTEST'
LISTING = 'https://www.grants.gov/search-results-detail/364331'
ARTS = 'https://www.arts.gov/grants/grants-for-arts-projects'
PARENT_CLOCK = '2026-12-03T12:44:01.421876Z'
ROW_SHA = '32cbaa6c489881c0e648a7e3350bffb48dd88d8227c3dcebfc53187a230aba43'
EVENT = '88e1a70a171c689541f5'
EVENT_SHA = '6fb375f10657ba261d60a5ef32f739f2e8af6bc31099303edc8ee666704f0b57'
SIDECAR_HASHES = {
    'data/document_evidence.json': 'e4e520a506400c3dd1161e7cc6a03105c158e5dc55a5c9a1c1ba94f5abf12d1a',
    'data/opportunity_enrichment.json': '1c6740fc973766286f7e702ca56d8bd6a7481e44591392a9b98db1d301ed7f90',
    'data/subtopics.js': '49d1e55a921d34d186153fe7ecc857c266417736f0e9f0bffc05eb88c1ee0840',
}


def require(ok, reason):
    if not ok:
        raise ValueError('catalog_test_notice_withdrawal_' + reason)


def project_sidecars(parent):
    evidence = c.read_json(parent / 'data/document_evidence.json')
    detail = c.read_json(parent / 'data/opportunity_enrichment.json')
    links = c.read_json(parent / 'data/link_health.json')
    coverage = c.read_json(parent / 'evaluation/release_coverage.json')
    raw = (parent / 'data/subtopics.js').read_text(encoding='utf-8')
    split = raw.index('{')
    children = json.loads(raw[split:raw.rindex('}') + 1])
    for name, value in [('data/document_evidence.json', evidence),
                        ('data/opportunity_enrichment.json', detail), ('data/subtopics.js', children)]:
        require(record_hash(value['records'].pop(IDENTIFIER)) == SIDECAR_HASHES[name], 'exact_companion_entry')
    require(IDENTIFIER not in evidence.get('subtopic_only', {})
            and all(not str(key).startswith(IDENTIFIER) for key in children['search_index']['record_ids']),
            'no_withdrawn_children')
    selected = {url for url, entry in links['records'].items() if IDENTIFIER in entry.get('record_ids', [])}
    require(selected == {LISTING, ARTS}, 'exact_link_set')
    for url in selected:
        require(links['records'].pop(url)['record_ids'] == [IDENTIFIER], 'exclusive_link_record')
    links['url_count'] = len(links['records'])
    require(coverage['source_states'].pop(IDENTIFIER) == 'current', 'coverage_state')
    for field in ('document_status:current', 'retained_structure_identity'):
        require(coverage['source_counts'][field] > 0, 'coverage_count')
        coverage['source_counts'][field] -= 1
        coverage['source_count_deltas'][field] -= 1
    require(coverage['source_transitions']['new->current'] > 0, 'coverage_transition')
    coverage['source_transitions']['new->current'] -= 1
    coverage['catalog_records'] -= 1
    return {
        'data/document_evidence.json': c.encoded(evidence),
        'data/opportunity_enrichment.json': (json.dumps(detail, ensure_ascii=False, indent=2) + '\n').encode(),
        'data/subtopics.js': (raw[:split] + json.dumps(children, ensure_ascii=False, indent=1) + ';\n').encode(),
        'data/link_health.json': (json.dumps(links, ensure_ascii=False, indent=2) + '\n').encode(),
        'evaluation/release_coverage.json': c.encoded(coverage),
    }


def project_changes(parent):
    from scripts.build_changes import render_change_feed

    before = c.read_json(parent / 'feeds/changes.json')
    found = [event for event in before['events'] if event['opportunity_id'] == IDENTIFIER]
    require(len(found) == 1 and found[0]['id'] == EVENT and record_hash(found[0]) == EVENT_SHA
            and found[0]['type'] == 'new' and found[0]['changed_at'] == PARENT_CLOCK, 'exact_false_new_event')
    # A nonproduction test is not a closed funding call. Remove its one false
    # announcement while keeping every unrelated historical event unchanged.
    after = {**before, 'events': [event for event in before['events'] if event['id'] != EVENT]}
    return render_change_feed(after)


def projection(parent, audit_at):
    from scripts.build_catalog import catalog_javascript_bytes, catalog_metadata_javascript_bytes
    from scripts.enrich_catalog import enrichment_metrics
    from scripts.extract_document_evidence import document_metrics
    from scripts.nonproduction_opportunities import nonproduction_test_reason
    from scripts.sources.merge import load_catalog

    parent = Path(parent)
    before = load_catalog(parent / 'data/opportunities.js')
    audit = datetime.fromisoformat(audit_at)
    require(before['generated_at'] == PARENT_CLOCK and audit.tzinfo is not None
            and audit >= datetime.fromisoformat(PARENT_CLOCK), 'catalog_clock')
    records = {str(row['opportunity_id']): row for row in before['opportunities']}
    row = records.get(IDENTIFIER)
    require(len(records) == len(before['opportunities']) and record_hash(row) == ROW_SHA
            and row['opportunity_number'] == NUMBER and row['source'] == 'Grants.gov'
            and row['agency'] == 'National Endowment for the Arts' and row['status'] == 'posted'
            and row['detail_page'] == LISTING and row['funding_opportunity_url'] == ARTS
            and nonproduction_test_reason(row) == 'test_submission_number', 'exact_nonproduction_record')
    removed = {'opportunity_id': IDENTIFIER, 'reason': 'nonproduction_test',
               'official_evidence_url': LISTING, 'classifier_reason': 'test_submission_number',
               'removed_false_new_event_id': EVENT}
    after = withdraw_catalog_records(before, [removed], audit_at)
    for field, count in enrichment_metrics([row]).items():
        after['diagnostics']['detail_enrichment'][field] -= count
    for field, count in document_metrics([row], {}, 0, 0, []).items():
        if type(count) is int and count:
            after['diagnostics']['document_evidence'][field] -= count
    require(all(item == records[str(item['opportunity_id'])] for item in after['opportunities']),
            'unchanged_retained_records')
    changes = project_changes(parent)
    outputs = project_sidecars(parent)
    outputs.update(current_feed_outputs(after, changes['changes.xml'], audit_at))
    outputs.update({f'feeds/{name}': raw for name, raw in changes.items()})
    outputs.update({'data/opportunities.js': catalog_javascript_bytes(after),
                    'data/catalog-metadata.js': catalog_metadata_javascript_bytes(after)})
    return outputs, {'withdrawn': [removed], 'original_generated_at': PARENT_CLOCK,
                     'retained_record_count': len(after['opportunities']),
                     'source_requests': 0, 'provider_requests': 0}
