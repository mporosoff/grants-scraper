"""Stored-fact projection preserves identity, citations, clocks and raw cache."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_administrative_close_contract import retained_record
from scripts import extract_document_evidence as evidence
from scripts.build_catalog import build_search_index
from scripts import build_catalog
from scripts.build_changes import _snapshot, render_change_feed
from tools import administrative_submission_revalidation as replay


class AdministrativeSubmissionReplay(unittest.TestCase):
    def inputs(self):
        row = retained_record()
        row['document_evidence_checked_at'] = '2026-10-19T17:05:45Z'
        row['document_search_text'] = evidence.clean_text(' '.join(str(value)
            for fact in row['document_evidence']['facts'] for value in
            (fact['label'], fact['display_value'], fact['citation']['quote'])))
        other = {'opportunity_id': 'unaffected', 'title': 'Unchanged science', 'source': 'Another source',
            'next_submission': {'date': '2026-11-01', 'as_of': '2026-10-19'}}
        catalog = {'generated_at': '2026-10-19T17:02:00Z',
            'document_evidence_generated_at': '2026-10-19T17:12:00Z',
            'opportunities': [row, other], 'record_count': 2,
            'facets': {'topic': 'retained'}, 'diagnostics': {'unchanged': True}}
        catalog['search_index'] = build_search_index(catalog['opportunities'])
        cache = {'generated_at': '2026-10-19T17:12:00Z',
            'records': {'362893': {'checked_at': '2026-10-19T17:05:45Z',
                'facts': deepcopy(row['document_evidence']['facts']), 'source_signature': 'retained'}}}
        return catalog, cache

    def test_pure_refinement_changes_only_qualified_projection_and_derived_lexical_index(self):
        catalog, cache = self.inputs(); original = deepcopy((catalog, cache))
        after, retained, ids = replay.project_catalog(catalog, cache)
        self.assertEqual((catalog, cache), original)
        self.assertEqual(retained, cache)
        self.assertEqual(ids, ['362893'])
        self.assertEqual(after['opportunities'][1], catalog['opportunities'][1])
        row = after['opportunities'][0]
        self.assertIsNone(row['next_submission']['date'])
        self.assertEqual(row['next_submission']['access'], 'closed')
        self.assertEqual(row['close_date'], '2026-12-16')
        self.assertEqual(row['document_evidence_checked_at'], '2026-10-19T17:05:45Z')
        self.assertEqual(after['search_index'], build_search_index(after['opportunities']))
        self.assertNotEqual(row['document_search_text'], catalog['opportunities'][0]['document_search_text'])
        for old, new in zip(catalog['opportunities'][0]['document_evidence']['facts'], row['document_evidence']['facts']):
            self.assertEqual(old['citation'], new['citation'])
            self.assertEqual(old['value'], new['value'])

    def test_second_projection_is_identical_without_migrating_raw_cached_facts(self):
        catalog, cache = self.inputs()
        first, retained, _ = replay.project_catalog(catalog, cache)
        second, again, ids = replay.project_catalog(first, retained)
        self.assertEqual(second, first)
        self.assertEqual(again, cache)
        self.assertEqual(ids, [])

    def test_noncanonical_document_search_text_is_preserved(self):
        catalog, cache = self.inputs()
        catalog['opportunities'][0]['document_search_text'] = 'Retained text from a different historical formatter'
        after, _, _ = replay.project_catalog(catalog, cache)
        self.assertEqual(after['opportunities'][0]['document_search_text'],
            catalog['opportunities'][0]['document_search_text'])

    def test_record_and_fact_firewalls_refuse_unrelated_source_or_citation_changes(self):
        catalog, _ = self.inputs(); before = catalog['opportunities'][0]
        for change in ('source', 'clock', 'date', 'citation', 'source-receipt'):
            after = deepcopy(before)
            if change == 'source': after['source'] = 'Different sponsor'
            elif change == 'clock': after['document_evidence_checked_at'] = '2026-10-20T00:00:00Z'
            elif change == 'date': after['document_evidence']['facts'][0]['date'] = '2026-10-15'
            elif change == 'citation': after['document_evidence']['facts'][0]['citation']['quote'] = 'Changed proof'
            else:
                before = deepcopy(before)
                before['deadlines'][0]['document_source_fields'] = {'kind': {'present': True, 'value': 'application'}}
                after = deepcopy(before)
                after['deadlines'][0]['document_source_fields']['kind']['value'] = 'submission'
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.record_firewall(before, after)

    def test_unreported_mutation_and_non_scientific_text_injection_fail_closed(self):
        catalog, cache = self.inputs()
        def mutate(row):
            row['title'] = 'Unreported change'
            return False
        with patch.object(evidence, 'refine_administrative_close', side_effect=mutate):
            with self.assertRaisesRegex(ValueError, 'unaffected_row'):
                replay.project_catalog(catalog, cache)
        before = catalog['opportunities'][0]; after = deepcopy(before)
        after['document_search_text'] = 'Injected text beyond the retained public fact recipe'
        with self.assertRaisesRegex(ValueError, 'derived_public_fact_text'):
            replay.record_firewall(before, after)

    def test_non_deadline_document_fact_and_source_receipt_are_exact(self):
        catalog, _ = self.inputs(); before = catalog['opportunities'][0]
        before['document_evidence']['facts'].append({'id': 'eligibility', 'type': 'eligibility', 'label': 'Eligibility'})
        after = deepcopy(before); after['document_evidence']['facts'][-1]['label'] = 'Changed eligibility'
        with self.assertRaisesRegex(ValueError, 'unchanged_non_deadline_document_fact'):
            replay.record_firewall(before, after)
        after = deepcopy(before)
        after['deadlines'][0]['document_source_fields'] = {'stage': {'present': True, 'value': 'wrong'}}
        with self.assertRaisesRegex(ValueError, 'reversible_source_fields'):
            replay.record_firewall(before, after)

    def test_annual_cycle_wire_compaction_preserves_the_authoritative_fact_citation(self):
        from tests.test_administrative_submission_cycles import AdministrativeApplicationCycleReplay

        before, cache = AdministrativeApplicationCycleReplay().inputs()
        after, _, changed = replay.project_catalog(before, cache)
        self.assertEqual(changed, ['364271'])
        raw = build_catalog.catalog_javascript_bytes(after)
        published = replay.verify_serialized_catalog(before, after, raw)
        self.assertTrue(all('citation' not in event for event in published['opportunities'][0]['deadlines']))
        self.assertEqual(published['opportunities'][0]['document_evidence'],
                         after['opportunities'][0]['document_evidence'])
        # The rich input still requires its citation; only the native writer
        # may remove a duplicate once the authoritative fact retains it.
        incomplete = deepcopy(after['opportunities'][0])
        incomplete['deadlines'][0].pop('citation')
        with self.assertRaisesRegex(ValueError, 'retained_fact_values_and_citations'):
            replay.record_firewall(before['opportunities'][0], incomplete)
        changed_fact = deepcopy(after)
        changed_fact['opportunities'][0]['document_evidence']['facts'][0]['citation']['quote'] = 'Changed science proof'
        with self.assertRaises(ValueError):
            replay.verify_serialized_catalog(before, changed_fact,
                build_catalog.catalog_javascript_bytes(changed_fact))
        corrupted = deepcopy(published)
        corrupted['opportunities'][0]['document_evidence']['facts'][0]['citation']['quote'] = 'Changed wire proof'
        with self.assertRaisesRegex(ValueError, 'serialized_expected_record_projection'):
            replay.verify_serialized_catalog(before, after,
                ('globalThis.GRANT_CATALOG=' + json.dumps(corrupted) + ';').encode())


class NasaSourceSubmissionReplay(unittest.TestCase):
    def inputs(self, *, identifier=None):
        fixture = json.loads((Path(__file__).parent / 'fixtures/parsing/nasa-required-submissions.json')
            .read_text(encoding='utf-8'))
        cases = [case for case in fixture['cases'] if identifier is None
                 or case['record']['opportunity_id'] == identifier]
        self.assertTrue(cases)
        rows = [deepcopy(case['record']) for case in cases]
        catalog = {'schema_version': 3, 'generated_at': '2026-11-30T21:52:42.546074Z',
            'document_evidence_generated_at': '2026-11-30T21:54:19.446401Z',
            'record_count': len(rows), 'opportunities': rows,
            'facets': {'retained': True}, 'diagnostics': {'retained': True},
            'search_index': build_search_index(rows)}
        cache = {'generated_at': catalog['document_evidence_generated_at'],
            'records': {row['opportunity_id']: {'facts': deepcopy(
                (row.get('document_evidence') or {}).get('facts') or [])} for row in rows}}
        return catalog, cache, cases

    def test_nasa_only_rows_project_without_an_administrative_or_cycle_change(self):
        catalog, cache, cases = self.inputs()
        original = deepcopy((catalog, cache))
        after, retained, changed = replay.project_catalog(catalog, cache)
        self.assertEqual((catalog, cache), original)
        self.assertEqual(retained, cache)
        self.assertEqual(changed, [case['record']['opportunity_id'] for case in cases])
        self.assertEqual(len(changed), 10)
        for old, new, case in zip(catalog['opportunities'], after['opportunities'], cases, strict=True):
            expected = case['expected']
            self.assertEqual(new['next_submission']['date'], expected['next_date'])
            self.assertEqual(new['next_submission']['access'], expected['access'])
            self.assertEqual(new['deadlines'][:len(old['deadlines'])], old['deadlines'])
            self.assertTrue(new['has_preliminary_stage'])
            self.assertIs(new['preliminary_required'], True)
            self.assertTrue(replay.unchanged_fields(old, new, {'deadlines', 'next_submission'}
                | replay.PRELIMINARY_FIELDS))
        self.assertEqual(after['generated_at'], catalog['generated_at'])
        self.assertEqual(after['document_evidence_generated_at'], catalog['document_evidence_generated_at'])
        self.assertEqual(after['search_index'], build_search_index(after['opportunities']))
        second, again, changed_again = replay.project_catalog(after, retained)
        self.assertEqual(second, after)
        self.assertEqual(again, cache)
        self.assertEqual(changed_again, [])

    def test_generic_records_never_acquire_nasa_membership_or_preliminary_flag_exceptions(self):
        catalog, cache, _ = self.inputs(identifier='363240')
        corrected, _, _ = replay.project_catalog(catalog, cache)
        for field, value in [('source', 'Another source'), ('agency', 'Another agency'),
                             ('title', 'Unrelated research'),
                             ('detail_page', 'https://example.org/not-a-nasa-notice')]:
            with self.subTest(field=field):
                before = deepcopy(catalog['opportunities'][0]); before[field] = value
                after = deepcopy(before)
                after['deadlines'] = deepcopy(corrected['opportunities'][0]['deadlines'])
                with self.assertRaises(ValueError):
                    replay.record_firewall(before, after)
        before = {'opportunity_id': 'other', 'deadlines': [], 'has_preliminary_stage': False}
        after = deepcopy(before); after['has_preliminary_stage'] = True
        with self.assertRaisesRegex(ValueError, 'source_owned_preliminary_flags'):
            replay.record_firewall(before, after)

    def test_exact_nasa_baseline_protects_the_new_gate_and_original_full_submission(self):
        catalog, cache, _ = self.inputs(identifier='363240')
        corrected, _, _ = replay.project_catalog(catalog, cache)
        before, intended = catalog['opportunities'][0], corrected['opportunities'][0]
        for mutation in ('new_date', 'new_kind', 'new_quote', 'required', 'old_full_kind',
                         'preliminary_flag', 'source_quote', 'science'):
            after = deepcopy(intended)
            if mutation == 'new_date': after['deadlines'][-1]['date'] = '2026-08-21'
            elif mutation == 'new_kind': after['deadlines'][-1]['kind'] = 'application'
            elif mutation == 'new_quote': after['deadlines'][-1]['citation']['quote'] = 'Different source proof'
            elif mutation == 'required': after['deadlines'][-1]['required'] = False
            elif mutation == 'old_full_kind': after['deadlines'][0]['kind'] = 'preproposal'
            elif mutation == 'preliminary_flag': after['preliminary_required'] = None
            elif mutation == 'source_quote': after['deadlines'][0]['note'] = 'Changed original source note'
            else: after['description'] += ' Altered scientific scope.'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                replay.record_firewall(before, after)

    def test_compacted_full_event_citation_is_retained_in_the_derived_selection_only(self):
        before, cache, _ = self.inputs(identifier='363240')
        row = before['opportunities'][0]
        document = row['document_evidence']['document']
        fact = {'id': row['deadlines'][0]['document_evidence_id'], 'type': 'deadline',
            'date': row['close_date'], 'deadline_kind': 'application',
            'citation': {'document_url': document['url'], 'sha256': document['sha256'],
                'quote': 'ATMOS25 Proposals Due | Dec 02, 2026 11:59:59 PM Eastern Standard Time',
                'structural_reference': {'field_id': 'table-1:3:1', 'field_label': 'ATMOS25 Proposals Due'}}}
        row['document_evidence']['facts'].append(fact)
        cache['records'][row['opportunity_id']]['facts'].append(deepcopy(fact))
        self.assertEqual(row['deadlines'][0]['document_evidence_id'], fact['id'])
        self.assertNotIn('citation', row['deadlines'][0])
        after, retained, _ = replay.project_catalog(before, cache)
        projected = after['opportunities'][0]
        self.assertEqual(projected['next_submission']['event']['citation'], fact['citation'])
        self.assertNotIn('citation', projected['deadlines'][0])
        self.assertEqual(projected['document_evidence'], row['document_evidence'])
        self.assertEqual(retained, cache)
        for mutation in ('date', 'duplicate_id'):
            corrupted = deepcopy(projected)
            if mutation == 'date': corrupted['document_evidence']['facts'][-1]['date'] = '2026-12-03'
            else: corrupted['document_evidence']['facts'].append(deepcopy(fact))
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, 'bound_selection_citation'):
                replay.retained_next_submission(corrupted, '2026-11-30')

    def test_serialized_firewall_refuses_scientific_text_gate_citation_and_metadata_drift(self):
        before, cache, _ = self.inputs(identifier='363240')
        before['opportunities'][0]['description'] += ' Official science — unchanged.'
        after, _, _ = replay.project_catalog(before, cache)
        raw = build_catalog.catalog_javascript_bytes(after)
        replay.verify_serialized_catalog(before, after, raw)
        for mutation in ('source_text', 'gate_quote', 'source_clock', 'selection'):
            published = json.loads(raw.decode().split('=', 1)[1].strip().removesuffix(';'))
            if mutation == 'source_text':
                published['opportunities'][0]['description'] = published['opportunities'][0]['description'].replace(
                    'Official science — unchanged.', 'Official science - changed.')
            elif mutation == 'gate_quote':
                published['opportunities'][0]['deadlines'][-1]['citation']['quote'] = 'Altered proof'
            elif mutation == 'source_clock': published['generated_at'] = '2026-12-01T00:00:00Z'
            else: published['opportunities'][0]['next_submission']['access'] = 'open'
            corrupted = ('globalThis.GRANT_CATALOG=' + json.dumps(published) + ';').encode()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                replay.verify_serialized_catalog(before, after, corrupted)

    def test_serialized_unaffected_rows_and_generic_deadline_membership_stay_strict(self):
        before, cache, _ = self.inputs(identifier='363240')
        other = {'opportunity_id': 'other', 'title': 'Retained scientific record', 'description': 'Exact science',
            'deadlines': [{'kind': 'application', 'date': '2027-01-01'}]}
        before['opportunities'].append(other); before['record_count'] += 1
        after, _, _ = replay.project_catalog(before, cache)
        raw = build_catalog.catalog_javascript_bytes(after)
        published = json.loads(raw.decode().split('=', 1)[1].strip().removesuffix(';'))
        published['opportunities'][1]['description'] = 'Changed science'
        with self.assertRaisesRegex(ValueError, 'serialized_unaffected_row'):
            replay.verify_serialized_catalog(before, after,
                ('globalThis.GRANT_CATALOG=' + json.dumps(published) + ';').encode())
        injected = deepcopy(other); injected['deadlines'].append({'kind': 'preproposal', 'date': '2026-12-15'})
        with self.assertRaisesRegex(ValueError, 'retained_fact_membership'):
            replay.record_firewall(other, injected)

    def test_serialized_projection_updates_current_snapshots_but_retains_history_cache_and_inputs(self):
        before, cache, _ = self.inputs(identifier='363240')
        source = before['generated_at']; row = before['opportunities'][0]
        event = {'id': 'current', 'type': 'new', 'label': 'New opportunity', 'changed_at': source,
            'opportunity_id': row['opportunity_id'], 'detail': 'Retained detail', 'record': _snapshot(row)}
        historical = deepcopy(event); historical.update(id='historical', changed_at='2026-11-29T18:00:00Z')
        closed = deepcopy(event); closed.update(id='closed', type='closed_or_removed')
        feed = {'schema_version': 1, 'generated_at': source, 'retention_days': 90,
            'events': [event, historical, closed]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_catalog.write_catalog(before, root / 'data/opportunities.js')
            raw_cache = (json.dumps(cache) + '\n').encode()
            (root / 'data/document_evidence.json').write_bytes(raw_cache)
            (root / 'feeds').mkdir()
            for name, raw in render_change_feed(feed).items():
                (root / 'feeds' / name).write_bytes(raw)
            original = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}
            with patch('tools.verify_notice_publication.verify', return_value={'publication_ready': True}), \
                    patch('scripts.subtopic_records.read_cache', return_value={}), \
                    patch('requests.sessions.Session.request', side_effect=AssertionError('No network')):
                outputs, report = replay.projection(root, '2026-11-30T23:00:00Z', 'a' * 64)
            after = json.loads(outputs['data/opportunities.js'].decode().split('=', 1)[1].strip().removesuffix(';'))
            changes = json.loads(outputs['feeds/changes.json'])
            self.assertEqual(report['affected_catalog_ids'], ['363240'])
            self.assertEqual(report['refreshed_change_event_ids'], ['current'])
            self.assertEqual(changes['events'][0]['record']['next_submission'],
                _snapshot(after['opportunities'][0])['next_submission'])
            self.assertEqual(changes['events'][1:], feed['events'][1:])
            self.assertEqual(outputs['data/document_evidence.json'], raw_cache)
            self.assertEqual(after['generated_at'], source)
            self.assertEqual(after['document_evidence_generated_at'], before['document_evidence_generated_at'])
            self.assertEqual(original, {p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob('*') if p.is_file()})


if __name__ == '__main__':
    unittest.main()
