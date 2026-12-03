"""Contracts for withdrawing the actual rejected nonproduction grant notice."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import catalog_source_recovery as recovery
from tools import catalog_test_notice_withdrawal as withdrawal
from tools import release_candidate as candidate
from tools.catalog_record_withdrawal import record_hash


FIXTURE = Path(__file__).parent / 'fixtures/catalog-test-notice-withdrawal.json'


class TestNoticeWithdrawal(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.directory = tempfile.TemporaryDirectory(prefix='test-notice-withdrawal-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.control = self.data['control']['opportunity_id']
        self.catalog = deepcopy(self.data['catalog_metadata'])
        self.catalog['opportunities'] = [self.data['record'], self.data['control']]
        self.catalog['facets'] = {}
        self.catalog['search_index'] = {}
        self.unrelated = {'preserved': ['unrelated scientific evidence']}
        from scripts.build_changes import _snapshot
        self.historical = dict(self.data['event'], id='unrelated-history', opportunity_id=self.control,
                               record=_snapshot(self.data['control']))
        self.write('data/opportunities.js', 'globalThis.GRANT_CATALOG=' + json.dumps(self.catalog) + ';\n')
        self.write_json('data/document_evidence.json', {'generated_at': withdrawal.PARENT_CLOCK,
            'records': {withdrawal.IDENTIFIER: self.data['document_evidence'], self.control: self.unrelated},
            'subtopic_only': {}})
        self.write_json('data/opportunity_enrichment.json', {'generated_at': withdrawal.PARENT_CLOCK,
            'records': {withdrawal.IDENTIFIER: self.data['detail'], self.control: self.unrelated}})
        self.write('data/subtopics.js', 'globalThis.SUBTOPIC_CATALOG=' + json.dumps({
            'records': {withdrawal.IDENTIFIER: self.data['subtopics'], self.control: self.unrelated},
            'search_index': {'record_ids': []}}) + ';\n')
        self.write_json('data/link_health.json', {'generated_at': withdrawal.PARENT_CLOCK,
            'url_count': 3, 'checked_this_run': 150, 'records': self.data['link_records'] | {
                'https://example.org/control': {'record_ids': [self.control]}}})
        self.write_json('evaluation/release_coverage.json', {'generated_at': withdrawal.PARENT_CLOCK,
            'catalog_records': 2, 'source_states': {withdrawal.IDENTIFIER: 'current', self.control: 'pending'},
            'source_counts': {'document_status:current': 1, 'retained_structure_identity': 1},
            'source_count_deltas': {'document_status:current': 1, 'retained_structure_identity': 1},
            'source_transitions': {'new->current': 1}})
        self.write_json('feeds/changes.json', {'schema_version': 1, 'generated_at': withdrawal.PARENT_CLOCK,
            'events': [self.data['event'], self.historical]})
        network = patch('socket.socket.connect', side_effect=AssertionError('Network forbidden'))
        network.start(); self.addCleanup(network.stop)

    def write(self, name, text):
        path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def write_json(self, name, value):
        self.write(name, json.dumps(value))

    def load(self, name):
        return json.loads((self.root / name).read_text(encoding='utf-8'))

    @staticmethod
    def assignment(raw):
        text = raw.decode('utf-8')
        return json.loads(text[text.index('{'):text.rindex('}') + 1])

    def test_actual_target_is_removed_without_recollecting_or_changing_retained_science(self):
        self.assertEqual(record_hash(self.data['record']), withdrawal.ROW_SHA)
        outputs, proof = withdrawal.projection(self.root, '2026-12-03T14:00:00+00:00')
        after = self.assignment(outputs['data/opportunities.js'])
        self.assertEqual(after['opportunities'], [self.data['control']])
        self.assertEqual(after['record_count'], 1)
        self.assertEqual(after['generated_at'], withdrawal.PARENT_CLOCK)
        self.assertEqual(after['document_evidence_generated_at'], self.catalog['document_evidence_generated_at'])
        self.assertEqual((proof['provider_requests'], proof['source_requests']), (0, 0))
        self.assertEqual(proof['retained_record_count'], 1)
        for name in ('data/document_evidence.json', 'data/opportunity_enrichment.json', 'data/subtopics.js'):
            value = self.assignment(outputs[name])
            self.assertEqual(value['records'], {self.control: self.unrelated})
        links = json.loads(outputs['data/link_health.json'])
        self.assertEqual(links['records'], {'https://example.org/control': {'record_ids': [self.control]}})
        self.assertEqual(links['url_count'], 1)
        self.assertEqual(links['checked_this_run'], 150)
        coverage = json.loads(outputs['evaluation/release_coverage.json'])
        self.assertEqual(coverage['catalog_records'], 1)
        self.assertEqual(coverage['source_states'], {self.control: 'pending'})
        self.assertEqual(coverage['source_transitions']['new->current'], 0)
        events = json.loads(outputs['feeds/changes.json'])
        self.assertEqual(events['events'], [self.historical])
        self.assertEqual(events['generated_at'], withdrawal.PARENT_CLOCK)
        self.assertNotIn(withdrawal.IDENTIFIER, outputs['feeds/all.xml'].decode())
        self.assertNotIn(withdrawal.IDENTIFIER, outputs['feeds/changes.xml'].decode())
        self.assertNotIn('data/source_records.json', outputs)
        self.assertNotIn('data/opportunity_teams.js', outputs)

    def test_changed_record_or_classification_cannot_authorize_a_withdrawal(self):
        changed = deepcopy(self.catalog); changed['opportunities'][0]['title'] += ' changed'
        self.write('data/opportunities.js', 'globalThis.GRANT_CATALOG=' + json.dumps(changed) + ';\n')
        with self.assertRaisesRegex(ValueError, 'exact_nonproduction_record'):
            withdrawal.projection(self.root, '2026-12-03T14:00:00+00:00')
        self.write('data/opportunities.js', 'globalThis.GRANT_CATALOG=' + json.dumps(self.catalog) + ';\n')
        with patch('scripts.nonproduction_opportunities.nonproduction_test_reason', return_value=None):
            with self.assertRaisesRegex(ValueError, 'exact_nonproduction_record'):
                withdrawal.projection(self.root, '2026-12-03T14:00:00+00:00')

    def test_changed_companion_shared_link_and_unexpected_history_are_rejected(self):
        evidence = self.load('data/document_evidence.json')
        evidence['records'][withdrawal.IDENTIFIER]['status'] = 'changed'
        self.write_json('data/document_evidence.json', evidence)
        with self.assertRaisesRegex(ValueError, 'exact_companion_entry'):
            withdrawal.project_sidecars(self.root)
        evidence['records'][withdrawal.IDENTIFIER] = self.data['document_evidence']
        self.write_json('data/document_evidence.json', evidence)
        links = self.load('data/link_health.json')
        links['records'][withdrawal.LISTING]['record_ids'].append(self.control)
        self.write_json('data/link_health.json', links)
        with self.assertRaisesRegex(ValueError, 'exclusive_link_record'):
            withdrawal.project_sidecars(self.root)
        changes = self.load('feeds/changes.json')
        changes['events'].append(dict(self.data['event'], id='unexpected-old-announcement'))
        self.write_json('feeds/changes.json', changes)
        with self.assertRaisesRegex(ValueError, 'exact_false_new_event'):
            withdrawal.project_changes(self.root)

    def test_exact_profile_selector_and_changed_source_boundary_stay_narrow(self):
        env = {'GITHUB_REPOSITORY': 'mporosoff/grants-scraper', 'GITHUB_REF': 'refs/heads/main',
            'GITHUB_EVENT_NAME': 'workflow_dispatch',
            'GITHUB_WORKFLOW_REF': 'mporosoff/grants-scraper/.github/workflows/refresh-opportunities.yml@refs/heads/main',
            'CANDIDATE_ID': recovery.TEST_PARENT, 'CANDIDATE_RUN': str(recovery.TEST_RUN)}
        with patch.object(candidate, 'git', return_value='c' * 40):
            plan = recovery.plan(self.root, env)
            self.assertEqual((plan['stage'], plan['openai'], plan['anthropic']),
                             ('catalog-source-recovery', 'false', 'false'))
            with self.assertRaisesRegex(ValueError, 'exact_protected_manual_selector'):
                recovery.plan(self.root, env | {'CANDIDATE_RUN': str(recovery.TEST_RUN + 1)})
        with self.assertRaisesRegex(ValueError, 'rejected_candidate_requires_exact_source_recovery'):
            recovery.reject_quarantined({'candidate_id': recovery.TEST_PARENT})
        original = {'candidate_id': recovery.TEST_PARENT, 'dependency_groups': {'source': {'files': {
            'scripts/build_catalog.py': recovery.TEST_SOURCE_BEFORE}}}}
        current = {'source': {'files': dict(recovery.TEST_SOURCE_AFTER)}}
        allowed = {'source': ['scripts/build_catalog.py', 'scripts/nonproduction_opportunities.py']}
        with patch('tools.release_dependencies.snapshot', return_value=current), \
                patch('tools.release_dependencies.changed_groups', return_value=allowed) as differences:
            recovery.verify_source_scope(self.root, original)
            differences.return_value = {'source': allowed['source'] + ['scripts/enrich_catalog.py']}
            with self.assertRaisesRegex(ValueError, 'bounded_dependency_changes'):
                recovery.verify_source_scope(self.root, original)
            differences.return_value = {'source': ['scripts/build_catalog.py']}
            with self.assertRaisesRegex(ValueError, 'source_repair_required'):
                recovery.verify_source_scope(self.root, original)
            differences.return_value = allowed
            for name in recovery.TEST_SOURCE_AFTER:
                saved = current['source']['files'][name]
                current['source']['files'][name] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'exact_test_filter_source_semantics'):
                    recovery.verify_source_scope(self.root, original)
                current['source']['files'][name] = saved
            current['source']['files']['scripts/build_catalog.py'] = recovery.TEST_SOURCE_BEFORE
            with self.assertRaisesRegex(ValueError, 'exact_test_filter_source_semantics'):
                recovery.verify_source_scope(self.root, original)
            current['source']['files']['scripts/build_catalog.py'] = recovery.TEST_SOURCE_AFTER['scripts/build_catalog.py']
            original['dependency_groups']['source']['files']['scripts/nonproduction_opportunities.py'] = '1' * 64
            with self.assertRaisesRegex(ValueError, 'exact_test_filter_source_semantics'):
                recovery.verify_source_scope(self.root, original)


if __name__ == '__main__':
    unittest.main()
