"""Scheduled run 51124628774 failed, then was cancelled, inside the resolver."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import generation_source_retry as retry, release_attempt_history as history
from tools import release_checkpoint_archive as archive


REPO, RUN = 'owner/project', 51124628774
BASE = f'actions/runs/{RUN}'


def steps(*rows):
    return [dict(name=name, number=i, status='completed', conclusion=result)
            for i, (name, result) in enumerate(rows, 1)]


class InterruptedPlanning(unittest.TestCase):
    def setUp(self):
        def git(root, command, selector):
            self.assertEqual(command, 'show')
            return (Path(root) / selector.split(':')[1]).read_text(encoding='utf8')
        self.enterContext(patch.object(history.candidate, 'git', side_effect=git))
        self.latest = 2
        self.responses = {BASE + '/artifacts?per_page=100&page=1': {'total_count': 0, 'artifacts': []},
                          'actions/artifacts?per_page=100&page=1': {'total_count': 0, 'artifacts': []}}
        repo = {'id': 10, 'full_name': REPO}
        for n, outcome in enumerate(('failure', 'cancelled'), 1):
            path = f'{BASE}/attempts/{n}'
            self.responses[path] = dict(id=RUN, run_attempt=n, event='schedule', head_sha='a' * 40,
                                        head_branch='main', status='completed', conclusion=outcome,
                                        repository=repo, head_repository=repo, path=history.WORKFLOW, workflow_id=12)
            jobs = [dict(id=100*n+i, name=name, status='completed', run_id=RUN, run_attempt=n,
                         head_sha='a' * 40, head_branch='main', steps=[],
                         conclusion='skipped' if n == 1 or name == 'pages' else 'cancelled')
                    for i, name in enumerate(sorted(history.KNOWN_JOBS))]
            self.responses[path + '/jobs?per_page=100&page=1'] = {'total_count': len(jobs), 'jobs': jobs}
            self.job(n, 'plan').update(conclusion=outcome, steps=steps(
                ('Set up job', 'success'), ('Run actions/checkout@v6', 'success'),
                ('Run actions/setup-python@v6', 'success'), ('Run python -m pip install -r requirements.txt', 'success'),
                ('Resolve explicit lifecycle checkpoint', outcome), ('Run actions/upload-artifact@v4', 'skipped'),
                ('Post Run actions/setup-python@v6', 'skipped'), ('Post Run actions/checkout@v6', 'success'),
                ('Complete job', 'success')))
            self.job(n, 'closeout').update(conclusion='failure', steps=steps(
                ('Report the exact lifecycle checkpoint and allowed retry', 'failure')))

    def job(self, n, name):
        rows = self.responses[f'{BASE}/attempts/{n}/jobs?per_page=100&page=1']['jobs']
        return next(row for row in rows if row['name'] == name)

    def read(self, path):
        if path == BASE:
            path = f'{BASE}/attempts/{self.latest}'
        return json.dumps(self.responses[path]).encode()

    def allocate(self, *extra):
        current = json.loads(self.read(BASE)) | dict(status='in_progress', conclusion=None, run_attempt=3)
        rows = [{'name': name, 'id': i} for i, name in enumerate(('release-plan-3', f'sam-preflight-{RUN}-3', *extra), 1)]
        self.responses[BASE + '/artifacts?per_page=100&page=1'] = {'total_count': len(rows), 'artifacts': rows}
        return history.require_preflight_only_before_allocation(REPO, current, 3, rows, api=self.read)

    def test_authenticated_stop_releases_schedule_and_allows_only_first_reservation(self):
        history.require_no_generation(REPO, json.loads(self.read(BASE)), [], api=self.read)
        proof = self.allocate()
        self.assertEqual([row['planning_stop']['kind'] for row in proof['prior_attempts']], ['plan-resolution'] * 2)
        self.assertFalse(proof['prior_provider_dispatch'])
        self.assertFalse(proof['prior_allowance_reserved'])
        for name in ('release-plan-1', f'sam-preflight-{RUN}-2', f'generation-spend-reservation-{RUN}-1'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.allocate(name)

    def test_empty_attempts_need_neither_backup_nor_source_retry(self):
        del self.responses['actions/artifacts?per_page=100&page=1']
        env = {'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_REPOSITORY': REPO}
        with tempfile.TemporaryDirectory() as tmp:
            for self.latest in (2, 1):
                result = archive.capture(REPO, RUN, self.latest, Path(tmp), api=self.read)
                self.assertEqual(result['artifact_name'], '')
            self.assertIsNone(retry.prepare(Path(tmp), env, str(RUN), '1', Path(tmp), read=self.read))
            self.assertFalse(list(Path(tmp).iterdir()))
            self.job(1, 'generate')['steps'] = steps(('Set up job', 'success'))
            with self.assertRaises(ValueError):
                archive.capture(REPO, RUN, 1, Path(tmp), api=self.read)
            with self.assertRaises(ValueError):
                retry.prepare(Path(tmp), env, str(RUN), '1', Path(tmp), read=self.read)

    def test_any_started_job_missing_evidence_or_plan_upload_still_blocks(self):
        original = deepcopy(self.responses)
        for n in (1, 2):
            for change in ('producer', 'unknown', 'preflight', 'upload', 'resolver', 'report'):
                with self.subTest(attempt=n, change=change):
                    self.responses = deepcopy(original)
                    if change == 'producer': self.job(n, 'generate')['steps'] = steps(('Set up job', 'success'))
                    if change == 'unknown': del self.job(n, 'assemble')['steps']
                    if change == 'preflight': self.job(n, 'sam-preflight')['conclusion'] = 'success'
                    if change == 'upload': self.job(n, 'plan')['steps'][5]['conclusion'] = 'success'
                    if change == 'resolver': self.job(n, 'plan')['steps'][4]['conclusion'] = 'success'
                    if change == 'report': self.job(n, 'closeout')['steps'][0]['name'] = 'unexpected work'
                    with self.assertRaises(ValueError):
                        self.allocate()
