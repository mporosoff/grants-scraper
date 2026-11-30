"""Actual GitHub cached upstream wrappers are not new paid producer work."""
from copy import deepcopy
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from tools import release_attempt_history as history, scheduled_catalog as daily
from tools import runtime_assembly_history as runtime


FIXTURE = Path(__file__).parent / 'fixtures/inherited-release-job-evidence.json'
REPOSITORY = 'mporosoff/grants-scraper'


class InheritedReleaseJobs(unittest.TestCase):
    def setUp(self):
        native = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.meta = {row['run_attempt']: row for row in native['metadata']}
        self.jobs = {number: rows for number, rows in enumerate(native['jobs'], 1)}
        self.run = deepcopy(self.meta[2])
        self.names = frozenset(row['name'] for row in self.jobs[1])
        self.artifacts = [
            {'id': index, 'name': name, 'digest': 'sha256:' + 'a' * 64, 'expired': False,
             'workflow_run': {'id': self.run['id'], 'head_sha': self.run['head_sha'], 'head_branch': 'main'}}
            for index, name in enumerate((
                'offline-ai-program-area-parent-reservation-46531478492-1',
                'offline-ai-program-area-parent-state-46531478492-1',
                'candidate-' + 'b' * 64), 1)]
        self.patch_names = patch.object(history, 'workflow_job_names', return_value=self.names)
        self.mock_names = self.patch_names.start(); self.addCleanup(self.patch_names.stop)
        self.patch_inventory = patch.object(history, 'run_artifacts', side_effect=lambda *a, **k: self.artifacts)
        self.patch_inventory.start(); self.addCleanup(self.patch_inventory.stop)

    def api(self, path):
        if match := re.fullmatch(r'actions/runs/46531478492/attempts/([1-3])', path):
            return json.dumps(self.meta[int(match[1])])
        if match := re.fullmatch(r'actions/runs/46531478492/attempts/([1-3])/jobs\?per_page=100&page=1', path):
            rows = self.jobs[int(match[1])]
            return json.dumps({'jobs': rows, 'total_count': len(rows)})
        self.fail('Unexpected API path: ' + path)

    def producer(self, attempt):
        return next(row for row in self.jobs[attempt] if row['name'] == 'program-area-revalidation')

    def retire_downstream(self):
        return history.require_downstream_only(REPOSITORY, self.run, 1, self.artifacts, api=self.api)

    def retire_reconciliation(self):
        producer = {key: str(self.meta[1][source]) for key, source in
                    [('run_id', 'id'), ('run_attempt', 'run_attempt'), ('head_sha', 'head_sha'),
                     ('event', 'event'), ('path', 'path')]}
        with patch.object(daily, 'api', side_effect=lambda repo, path: self.api(path)):
            return daily._require_reconciliation_restore_history(
                REPOSITORY, self.run, [producer], [], self.artifacts, {3})

    def test_real_publish_only_retry_retains_raw_evidence_but_has_no_new_producer(self):
        first, clone = self.producer(1), self.producer(2)
        self.assertNotEqual(first['id'], clone['id'])
        self.assertEqual((first['run_attempt'], clone['run_attempt']), (1, 2))
        self.assertEqual(first['steps'], clone['steps'])
        self.assertLess(clone['completed_at'], clone['created_at'])
        raw = history._jobs(self.run, self.meta[2], api=self.api, full=False)
        executed = history.executed_jobs(REPOSITORY, self.run, self.meta[2], api=self.api)
        self.assertIn('program-area-revalidation', raw)
        self.assertNotIn('program-area-revalidation', executed)
        self.assertIn('publish', executed)
        with patch.object(history, 'executed_jobs', side_effect=lambda repo, run, meta, **kw:
                          history._jobs(run, meta, **kw)):
            with self.assertRaisesRegex(daily.Hold, 'Later generation or correction'):
                self.retire_reconciliation()
        self.assertEqual(self.retire_downstream(), self.meta[1])
        self.retire_reconciliation()
        self.assertEqual(self.producer(2), clone)

    def test_changed_missing_or_current_execution_evidence_still_blocks(self):
        original = deepcopy(self.jobs[2])
        for fault in ('new_execution', 'changed_step', 'missing_steps', 'missing_job_time',
                      'missing_step_time', 'missing_wrapper_time', 'naive_attempt_time'):
            with self.subTest(fault=fault):
                self.jobs[2] = deepcopy(original)
                producer = self.producer(2)
                if fault == 'new_execution':
                    producer.update(started_at='2026-11-30T23:24:20Z', completed_at='2026-11-30T23:25:20Z')
                elif fault == 'changed_step':
                    producer['steps'][0]['name'] = 'Different producer execution'
                elif fault == 'missing_steps':
                    producer['steps'] = []
                elif fault == 'missing_job_time':
                    producer.pop('completed_at')
                elif fault == 'missing_step_time':
                    producer['steps'][0].pop('started_at')
                elif fault == 'missing_wrapper_time':
                    producer.pop('created_at')
                else:
                    self.meta[2]['run_started_at'] = '2026-11-30T23:24:14'
                with self.assertRaisesRegex(ValueError, 'later generation or correction'):
                    self.retire_downstream()
                with self.assertRaisesRegex(daily.Hold, 'Later generation or correction'):
                    self.retire_reconciliation()
                self.meta[2]['run_started_at'] = '2026-11-30T23:24:14Z'

    def test_foreign_original_attempt_or_job_cannot_supply_inheritance(self):
        for target, field, value in [
                ('meta', 'head_sha', 'c' * 40), ('meta', 'id', 46531478493),
                ('job', 'head_sha', 'c' * 40), ('job', 'run_attempt', 2),
                ('job', 'head_branch', 'other')]:
            with self.subTest(target=target, field=field):
                row = self.meta[1] if target == 'meta' else self.producer(1)
                previous = row[field]; row[field] = value
                with self.assertRaises(ValueError):
                    self.retire_downstream()
                row[field] = previous

    def third_attempt(self):
        self.run.update(run_attempt=3, created_at='2026-11-30T23:30:00Z',
                        run_started_at='2026-11-30T23:30:00Z', updated_at='2026-11-30T23:35:00Z')
        self.meta[3] = deepcopy(self.run)
        self.jobs[3] = deepcopy(self.jobs[2])
        for row in self.jobs[3]:
            row.update(id=row['id'] + 100000, run_attempt=3, created_at='2026-11-30T23:30:01Z')

    def test_repeated_cached_wrappers_resolve_to_the_one_original_execution(self):
        self.third_attempt()
        self.assertEqual(self.retire_downstream(), self.meta[1])
        self.retire_reconciliation()

    def test_ambiguous_original_executions_cannot_be_dismissed(self):
        self.third_attempt()
        self.meta[2]['run_started_at'] = self.meta[1]['run_started_at']
        self.producer(2)['created_at'] = self.producer(1)['created_at']
        self.assertIn('program-area-revalidation', history.executed_jobs(
            REPOSITORY, self.run, self.meta[3], api=self.api))
        with self.assertRaisesRegex(ValueError, 'later generation or correction'):
            self.retire_downstream()

    def test_new_accounting_and_competing_candidate_evidence_remain_blocking(self):
        for name in ('generation-spend-state-46531478492-2', 'candidate-' + 'c' * 64):
            with self.subTest(name=name):
                row = dict(self.artifacts[0], id=4, name=name)
                self.artifacts.append(row)
                with self.assertRaisesRegex(ValueError, 'later or unknown allowance|competing candidate'):
                    self.retire_downstream()
                with self.assertRaises(daily.Hold):
                    self.retire_reconciliation()
                self.artifacts.pop()

    def test_zero_generation_proof_remains_strict_over_the_original_attempt(self):
        self.artifacts[:] = []
        with self.assertRaisesRegex(ValueError, 'generation, correction or preflight'):
            history.require_no_generation(REPOSITORY, self.run, self.artifacts, api=self.api)

    def test_runtime_assembly_counts_an_inherited_assemble_only_once(self):
        for number in (1, 2):
            producer = self.producer(number)
            self.jobs[number] = [row for row in self.jobs[number] if row['name'] != 'assemble']
            producer['name'] = 'assemble'
        self.mock_names.return_value = self.names - {'program-area-revalidation'}
        manifest = {'candidate_id': 'b' * 64, 'generation_run_id': '100', 'derived_from_candidate': 'd' * 64}
        self.artifacts[:] = [self.artifacts[-1]]
        with patch.object(runtime, '_native_candidate', return_value=manifest), \
                patch.object(runtime, '_runtime_steps', return_value=True), \
                patch.object(runtime, '_reuse_plan'), \
                patch.object(runtime.candidate, 'git', return_value='jobs: {}'):
            self.assertTrue(runtime.no_generation_allowance('.', REPOSITORY, self.run, self.artifacts, api=self.api))


if __name__ == '__main__':
    unittest.main()
