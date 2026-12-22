"""Independent ZIP transport contracts, entirely offline and credential-free."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import release_checkpoint_archive as archive


REPOSITORY = 'owner/project'
RUN, ATTEMPT, BACKUP = '101', 2, '901'
SHA, CANDIDATE = 'a' * 40, 'c' * 64


def packed(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as handle:
        for name, value in files.items():
            info = zipfile.ZipInfo(name)
            # Preserve deliberately unsafe names even on Windows, where the
            # ZipInfo constructor normally normalizes backslashes.
            info.filename = info.orig_filename = name
            info.compress_type = zipfile.ZIP_DEFLATED
            handle.writestr(info, value)
    return stream.getvalue()


def run_metadata(identifier=RUN, *, backup=False):
    return {'id': int(identifier), 'run_attempt': ATTEMPT, 'workflow_id': 42,
            'head_branch': 'main', 'head_sha': SHA, 'status': 'completed',
            'conclusion': 'success' if backup else 'failure',
            'path': archive.BACKUP_WORKFLOW if backup else archive.SOURCE_WORKFLOW,
            'event': 'workflow_run' if backup else 'schedule',
            'repository': {'id': 10, 'full_name': REPOSITORY},
            'head_repository': {'id': 10, 'full_name': REPOSITORY}}


def artifact(identifier, name, raw, run=RUN):
    attempt = int(name.rsplit('-', 1)[-1]) if name.rsplit('-', 1)[-1].isdigit() else 0
    moment = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(seconds=int(run) * 10 + attempt)
    return {'id': identifier, 'name': name, 'expired': False, 'size_in_bytes': len(raw),
            'created_at': moment.isoformat().replace('+00:00', 'Z'),
            'digest': 'sha256:' + hashlib.sha256(raw).hexdigest(),
            'workflow_run': {'id': int(run), 'head_branch': 'main', 'head_sha': SHA,
                             'repository_id': 10, 'head_repository_id': 10}}


class CheckpointArchiveContracts(unittest.TestCase):
    def setUp(self):
        self.sleep = self.enterContext(patch.object(archive, 'sleep'))
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.raw = {11: packed({'ledger.json': b'{"charges":44}'}),
                    12: packed({'validation.json': b'{"status":"failed"}'})}
        self.rows = [artifact(11, f'generation-spend-state-{RUN}-{ATTEMPT}', self.raw[11]),
                     artifact(12, f'validation-{CANDIDATE}-{ATTEMPT}', self.raw[12])]
        self.values = {f'actions/runs/{RUN}': run_metadata(),
                       f'actions/runs/{RUN}/attempts/{ATTEMPT}': run_metadata(),
                       f'actions/runs/{RUN}/artifacts?per_page=100&page=1': {'artifacts': self.rows, 'total_count': 2},
                       **{f'actions/artifacts/{identifier}/zip': raw for identifier, raw in self.raw.items()}}
        self.calls = []

    def read(self, path):
        self.calls.append(path)
        value = self.values[path]
        if callable(value):
            value = value()
        return value if isinstance(value, bytes) else json.dumps(value).encode()

    def capture(self):
        return archive.capture(REPOSITORY, RUN, ATTEMPT, self.root / 'snapshot', api=self.read)

    def add_artifact(self, identifier, name, raw):
        self.raw[identifier] = raw
        self.rows.append(artifact(identifier, name, raw))
        self.values[f'actions/artifacts/{identifier}/zip'] = raw
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['total_count'] = len(self.rows)

    def backup(self, mutate=None, *, name=None):
        manifest = self.capture()
        files = {path.relative_to(self.root / 'snapshot').as_posix(): path.read_bytes()
                 for path in (self.root / 'snapshot').rglob('*') if path.is_file()}
        if mutate:
            mutate(manifest, files)
            files['manifest.json'] = json.dumps(manifest).encode()
        raw = packed(files)
        outer = artifact(1001, name or manifest['artifact_name'], raw, BACKUP)
        self.values.update({f'actions/runs/{BACKUP}': run_metadata(BACKUP, backup=True),
                            'actions/artifacts/1001': outer, 'actions/artifacts/1001/zip': raw,
                            'actions/artifacts?per_page=100&page=1': {'artifacts': [outer], 'total_count': 1}})
        return outer

    def test_capture_retains_every_exact_zip_and_outputs_candidate_selector(self):
        output = self.root / 'github-output'
        with patch.dict('os.environ', {'GITHUB_OUTPUT': str(output)}):
            manifest = self.capture()
        expected = f'originalrun-{RUN}-attempt-{ATTEMPT}-candidate-{CANDIDATE}'
        self.assertEqual(manifest['artifact_name'], expected)
        self.assertEqual(output.read_text(), 'artifact_name=' + expected + '\n')
        self.assertEqual(manifest['source']['run_attempt'], ATTEMPT)
        for row in manifest['artifacts']:
            self.assertEqual((self.root / 'snapshot' / row['path']).read_bytes(), self.raw[row['metadata']['id']])
        self.assertEqual(set(path.relative_to(self.root / 'snapshot').as_posix()
                             for path in (self.root / 'snapshot').rglob('*') if path.is_file()),
                         {'manifest.json', 'artifacts/11.zip', 'artifacts/12.zip'})

    def test_pre_candidate_archive_has_no_candidate_suffix(self):
        self.rows.pop()
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['total_count'] = 1
        self.assertEqual(self.capture()['artifact_name'], f'originalrun-{RUN}-attempt-{ATTEMPT}')

    def test_generic_artifacts_with_the_same_name_keep_distinct_ids_and_exact_zips(self):
        self.add_artifact(31, 'github-pages', packed({'artifact.tar': b'first Pages package'}))
        self.add_artifact(32, 'github-pages', packed({'artifact.tar': b'retried Pages package'}))
        self.backup()
        records = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        pages = [row for row in records if row['name'] == 'github-pages']
        self.assertEqual([row['id'] for row in pages], [31, 32])
        for row in pages:
            self.assertEqual(archive.read_preserved_artifact(REPOSITORY, RUN, row, api=self.read), self.raw[row['id']])

    def test_duplicate_original_ids_still_fail_capture_and_reader(self):
        duplicate = dict(self.rows[0], name='different-name')
        self.rows.append(duplicate)
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['total_count'] = 3
        with self.assertRaisesRegex(ValueError, 'Conflicting checkpoint artifact identities'):
            self.capture()
        # A separate authenticated bundle must also reject repeated IDs even
        # when two manifest items claim the same fixed raw-ZIP path.
        self.rows.pop()
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['total_count'] = 2
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            previous = self.root; self.root = Path(directory)
            def duplicate_id(manifest, _):
                manifest['artifacts'][1]['metadata']['id'] = 11
                manifest['artifacts'][1]['path'] = 'artifacts/11.zip'
            outer = self.backup(duplicate_id)
            with self.assertRaisesRegex(ValueError, 'Conflicting checkpoint payload identities'):
                archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)
            self.root = previous

    def test_semantic_fetch_still_holds_an_ambiguous_requested_name(self):
        from tools import fetch_release_artifact as transport
        self.add_artifact(31, 'github-pages', packed({'artifact.tar': b'first'}))
        self.add_artifact(32, 'github-pages', packed({'artifact.tar': b'second'}))
        self.backup()
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1'] = {'artifacts': [], 'total_count': 0}
        def command(args, **_):
            prefix = 'repos/' + REPOSITORY + '/'
            self.assertEqual(args[:2], ['gh', 'api'])
            self.assertTrue(args[2].startswith(prefix))
            return self.read(args[2][len(prefix):])
        with patch.object(transport.subprocess, 'check_output', side_effect=command), \
                self.assertRaisesRegex(ValueError, 'Conflicting artifact identities'):
            transport.fetch(REPOSITORY, RUN, 'github-pages', self.root / 'ambiguous')
        self.assertFalse((self.root / 'ambiguous').exists())

    def test_task_selector_covers_partial_and_prior_attempt_checkpoint_families(self):
        prefix = 'offline-ai-task-with-hyphens'
        expected = f'originalrun-{RUN}-attempt-{ATTEMPT}-task-' + hashlib.sha256(prefix.encode()).hexdigest()
        for names in ([prefix + '-reservation-101-2'], [prefix + '-state-101-2'],
                      [prefix + '-reservation-101-1', prefix + '-state-101-2']):
            with self.subTest(names=names):
                self.assertEqual(archive.artifact_name(RUN, ATTEMPT, [{'name': name} for name in names]), expected)
        for names in ([prefix + '-state-101-2', 'offline-ai-other-reservation-101-1'],
                      [prefix + '-reservation-malformed']):
            with self.subTest(names=names):
                self.assertEqual(archive.artifact_name(RUN, ATTEMPT, [{'name': name} for name in names]),
                                 f'originalrun-{RUN}-attempt-{ATTEMPT}-tasks-mixed')

    def test_task_selector_skips_many_unrelated_archives_without_api_calls(self):
        outer = self.backup()
        other = hashlib.sha256(b'offline-ai-other').hexdigest()
        rows = [dict(outer, id=2000 + index,
                     name=f'originalrun-{500 + index}-attempt-1' + ('-task-' + other if index % 2 else ''))
                for index in range(60)]
        self.calls.clear()
        self.assertEqual(archive.preserved_artifacts(REPOSITORY, task_prefix='offline-ai-wanted',
                         inventory=rows, api=self.read), [])
        self.assertEqual(self.calls, [])

    def test_mixed_and_uncertain_task_inventories_remain_visible_to_every_task_lookup(self):
        self.add_artifact(31, 'offline-ai-first-reservation-101-1', packed({'reservation.json': b'first'}))
        self.add_artifact(32, 'offline-ai-second-state-101-2', packed({'ledger.json': b'second'}))
        outer = self.backup()
        self.assertTrue(outer['name'].endswith('-tasks-mixed'))
        records = archive.preserved_artifacts(REPOSITORY, task_prefix='offline-ai-first', inventory=[outer], api=self.read)
        self.assertEqual({row['id'] for row in records}, {11, 12, 31, 32})

    def test_forged_task_selector_is_recomputed_from_authenticated_inventory(self):
        prefix, forged = 'offline-ai-real', 'offline-ai-forged'
        self.add_artifact(31, prefix + '-reservation-101-1', packed({'reservation.json': b'real'}))
        def forge(manifest, _):
            manifest['artifact_name'] = manifest['artifact_name'].replace(
                hashlib.sha256(prefix.encode()).hexdigest(), hashlib.sha256(forged.encode()).hexdigest())
        outer = self.backup(forge)
        with self.assertRaisesRegex(ValueError, 'selector mismatch'):
            archive.preserved_artifacts(REPOSITORY, task_prefix=forged, inventory=[outer], api=self.read)

    def test_roundtrip_restores_original_metadata_and_exact_raw_zip(self):
        outer = self.backup()
        # Source artifacts have disappeared; only independent transport remains.
        for identifier in self.raw:
            del self.values[f'actions/artifacts/{identifier}/zip']
        self.calls.clear()
        records = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual(len(records), 2)
        for record, original in zip(records, self.rows):
            self.assertEqual({key: value for key, value in record.items() if key != '_checkpoint_archive'}, original)
            self.assertEqual(record['_checkpoint_archive']['backup_digest'], outer['digest'])
            self.assertEqual(archive.read_preserved_artifact(REPOSITORY, RUN, record, api=self.read), self.raw[record['id']])
        self.assertNotIn('actions/artifacts/11/zip', self.calls)

    def test_no_matching_archives_requires_no_backup_api_calls(self):
        self.assertEqual(archive.preserved_artifacts(REPOSITORY, RUN, inventory=self.rows, api=self.read), [])
        self.assertEqual(self.calls, [])

    def test_candidate_selector_filters_unrelated_large_archives_before_download(self):
        outer = self.backup()
        self.calls.clear()
        self.assertEqual(archive.preserved_artifacts(REPOSITORY, None, candidate='d' * 64,
                         inventory=[outer], api=self.read), [])
        self.assertEqual(self.calls, [])
        records = archive.preserved_artifacts(REPOSITORY, None, candidate=CANDIDATE,
                    inventory=[outer], api=self.read)
        self.assertEqual([row['id'] for row in records], [11, 12])

    def test_expired_backup_is_unavailable_without_using_its_zip(self):
        outer = self.backup()
        outer['expired'] = True
        self.calls.clear()
        self.assertEqual(archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read), [])
        self.assertEqual(self.calls, [])

    def test_capture_rejects_changed_attempt_and_inventory(self):
        for kind in ('attempt', 'inventory'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir=self.root) as directory:
                calls = 0
                def changing(path):
                    nonlocal calls
                    if kind == 'attempt' and path == f'actions/runs/{RUN}':
                        calls += 1
                        if calls == 2:
                            value = run_metadata(); value['run_attempt'] += 1
                            return json.dumps(value).encode()
                    if kind == 'inventory' and path == f'actions/runs/{RUN}/artifacts?per_page=100&page=1':
                        calls += 1
                        if calls == 2:
                            return b'{"artifacts":[],"total_count":0}'
                    return self.read(path)
                with self.assertRaises(ValueError):
                    archive.capture(REPOSITORY, RUN, ATTEMPT, Path(directory) / 'capture', api=changing)
                self.assertFalse((Path(directory) / 'capture/manifest.json').exists())

    def test_capture_rejects_more_than_one_candidate_identity(self):
        self.rows.append(artifact(13, 'candidate-' + 'd' * 64, self.raw[11]))
        self.values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['total_count'] = 3
        with self.assertRaisesRegex(ValueError, 'Multiple candidate'):
            self.capture()

    def test_capture_rejects_tampered_or_unsafe_original_zip(self):
        for raw in (b'not a ZIP', packed({'../escape': b'bad'}), packed({'bad\\name': b'bad'})):
            with self.subTest(raw=raw[:10]), tempfile.TemporaryDirectory(dir=self.root) as directory:
                self.values['actions/artifacts/11/zip'] = raw
                self.rows[0]['digest'] = 'sha256:' + hashlib.sha256(raw).hexdigest()
                with self.assertRaises(ValueError):
                    archive.capture(REPOSITORY, RUN, ATTEMPT, Path(directory) / 'capture', api=self.read)

    def test_capture_rejects_zip_digest_mismatch(self):
        self.values['actions/artifacts/11/zip'] = packed({'ledger.json': b'forged'})
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.capture()

    def test_capture_inspects_original_zip_directory_without_reading_payloads(self):
        with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('Original payload extracted')):
            self.assertEqual(len(self.capture()['artifacts']), 2)

    def test_source_and_artifact_must_belong_to_the_same_protected_run(self):
        for kind in ('source', 'artifact'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir=self.root) as directory:
                values = deepcopy(self.values)
                if kind == 'source':
                    values[f'actions/runs/{RUN}/attempts/{ATTEMPT}']['head_repository']['full_name'] = 'attacker/project'
                else:
                    values[f'actions/runs/{RUN}/artifacts?per_page=100&page=1']['artifacts'][0]['workflow_run']['id'] = 999
                def read(path):
                    value = values[path]
                    return value if isinstance(value, bytes) else json.dumps(value).encode()
                with self.assertRaises(ValueError):
                    archive.capture(REPOSITORY, RUN, ATTEMPT, Path(directory) / 'capture', api=read)

    def test_repository_discovery_reads_all_pages_before_selecting_backups(self):
        outer = self.backup()
        filler = [dict(self.rows[0], id=2000 + index, name=f'unrelated-{index}') for index in range(100)]
        self.values['actions/artifacts?per_page=100&page=1'] = {'artifacts': filler, 'total_count': 101}
        self.values['actions/artifacts?per_page=100&page=2'] = {'artifacts': [outer], 'total_count': 101}
        records = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual([row['id'] for row in records], [11, 12])
        self.assertIn('actions/artifacts?per_page=100&page=2', self.calls)

    def test_incomplete_later_page_restarts_archive_discovery_before_selecting_backup(self):
        outer = self.backup()
        first, second = (f'actions/artifacts?per_page=100&page={page}' for page in (1, 2))
        filler = [dict(self.rows[0], id=2000 + index, name=f'unrelated-{index}') for index in range(100)]
        replies = iter(([], [outer]))
        self.values[first] = {'artifacts': filler, 'total_count': 101}
        self.values[second] = lambda: {'artifacts': next(replies), 'total_count': 101}
        self.calls.clear()
        with self.assertLogs(archive.__name__, level='WARNING'):
            records = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual(self.calls[:4], [first, second, first, second])
        self.assertEqual([row['id'] for row in records], [11, 12])
        self.assertEqual(self.calls.count('actions/artifacts/1001/zip'), 1)

    def test_receipt_selection_does_not_use_an_inventory_with_a_shifted_total(self):
        from tools import fetch_release_artifact as transport
        outer = self.backup()
        first, second = (f'actions/artifacts?per_page=100&page={page}' for page in (1, 2))
        filler = [dict(self.rows[0], id=2000 + index, name=f'unrelated-{index}') for index in range(100)]
        totals = iter((102, 101))
        tails = iter(([dict(self.rows[1], id=99)], [outer]))
        self.values[first] = lambda: {'artifacts': filler, 'total_count': next(totals)}
        self.values[second] = lambda: {'artifacts': next(tails), 'total_count': 101}
        self.calls.clear()
        with self.assertLogs(archive.__name__, level='WARNING'):
            rows = transport.repository_artifacts(REPOSITORY, self.read, candidate=CANDIDATE)
        self.assertEqual(self.calls[:4], [first, second, first, second])
        self.assertNotIn(99, {row['id'] for row in rows})
        self.assertEqual(next(row for row in rows if row['id'] == 12)['_checkpoint_archive']['backup_artifact_id'], 1001)

    def test_short_final_page_across_minutes_restarts_from_scratch_until_counts_converge(self):
        # Run 51124628774 saw 1,358 of 1,360, then 1,359 of 1,361.
        # A later complete listing had 1,359 rows with a new first page.
        elapsed, pages = 0, []
        def wait(seconds):
            nonlocal elapsed
            elapsed += seconds
        def read(path):
            page = int(path.split('page=')[-1])
            pages.append(page)
            total = 1360 if elapsed < 60 else 1361 if elapsed < 240 else 1359
            count = total - 2 if elapsed < 240 else total
            offset = (page - 1) * 100
            rows = [{'id': elapsed * 10000 + index + 1} for index in range(offset, min(offset + 100, count))]
            return json.dumps({'artifacts': rows, 'total_count': total})
        self.sleep.side_effect = wait
        with self.assertLogs(archive.__name__, level='WARNING'):
            rows = archive.repository_inventory(read)
        self.assertEqual(elapsed, 300)
        self.assertEqual(pages, list(range(1, 15)) * 5)
        self.assertEqual([row['id'] for row in rows], list(range(3000001, 3001360)))

    def test_repeated_pages_exhaust_the_bound_without_using_a_partial_archive(self):
        outer = self.backup()
        first, second = (f'actions/artifacts?per_page=100&page={page}' for page in (1, 2))
        filler = [dict(self.rows[0], id=2000 + index, name=f'unrelated-{index}') for index in range(99)]
        self.values[first] = {'artifacts': [outer, *filler], 'total_count': 101}
        self.values[second] = {'artifacts': [filler[0]], 'total_count': 101}
        self.calls.clear()
        with self.assertLogs(archive.__name__, level='WARNING'), \
                self.assertRaisesRegex(ValueError, 'Incomplete checkpoint artifact inventory'):
            archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual(self.calls, [first, second] * archive.REPOSITORY_INVENTORY_ATTEMPTS)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [5, 25, 90, 180])

    def scoped_history(self):
        outer = self.backup()
        stamp = '2026-12-22T17:34:49Z'
        source = self.values[f'actions/runs/{RUN}']
        source.update(created_at=stamp, updated_at=stamp)
        backup = self.values[f'actions/runs/{BACKUP}']
        backup.update(created_at=stamp, updated_at=stamp)
        # One old workflow reran after generation. A creation-date filter
        # would silently revive an earlier receipt in place of this one.
        older = dict(source, id=90, created_at='2026-11-01T00:00:00Z')
        for path, rows in ((archive.SOURCE_WORKFLOW, [source, older]), (archive.BACKUP_WORKFLOW, [backup])):
            route = f'actions/workflows/{Path(path).name}/runs?per_page=100&page=1'
            self.values[route] = {'total_count': len(rows), 'workflow_runs': rows}
        self.values[f'actions/runs/{BACKUP}/artifacts?per_page=100&page=1'] = {'total_count': 1, 'artifacts': [outer]}
        newer = artifact(400, f'validation-{CANDIDATE}-2', b'later', '90')
        self.values['actions/runs/90/artifacts?per_page=100&page=1'] = {'total_count': 1, 'artifacts': [newer]}
        self.values['actions/artifacts?per_page=100&page=1'] = {'total_count': 6, 'artifacts': [{'id': 777}]}
        self.calls.clear()
        return outer

    def test_short_repository_tail_proves_run_via_independent_backup_inventory(self):
        self.scoped_history()
        with self.assertLogs(archive.__name__, level='WARNING'):
            rows = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual([item['id'] for item in rows], [11, 12])
        self.sleep.assert_called_once_with(5)
        self.assertEqual(self.calls.count('actions/artifacts/1001/zip'), 1)
        self.assertEqual(self.calls.count('actions/workflows/preserve-release-checkpoints.yml/runs?per_page=100&page=1'), 2)

    def test_short_tail_receipt_discovery_includes_older_reruns_and_never_splices_pages(self):
        from tools import fetch_release_artifact as transport, release_candidate as c
        self.scoped_history()
        manifest = {'generation_run_id': RUN}
        cid = c.digest(c.encoded(manifest))
        with patch.object(c, 'read_json', return_value=manifest | {'candidate_id': cid}), \
                self.assertLogs(archive.__name__, level='WARNING'):
            rows = transport.repository_artifacts(REPOSITORY, self.read, candidate=cid)
        self.assertEqual({r['id'] for r in rows}, {11, 12, 400, 1001})

    def test_incomplete_or_conflicting_scoped_inventory_cannot_authorize_absence(self):
        outer = self.scoped_history()
        path = f'actions/runs/{BACKUP}/artifacts?per_page=100&page=1'
        for rows in ([], [dict(outer, workflow_run={'id': 2})], [outer, outer]):
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                self.values[path] = {'total_count': max(1, len(rows)), 'artifacts': rows}
                archive.workflow_inventory(REPOSITORY, RUN, self.read)
        self.values[path] = {'total_count': 1, 'artifacts': [outer]}
        route = 'actions/workflows/preserve-release-checkpoints.yml/runs?per_page=100&page=1'
        first = self.values[route]
        second = deepcopy(first)
        second['workflow_runs'][0]['run_attempt'] += 1
        replies = iter((first, second))
        self.values[route] = lambda: next(replies)
        with self.assertRaisesRegex(ValueError, 'history changed'):
            archive.workflow_inventory(REPOSITORY, RUN, self.read)

    def test_conflicting_metadata_for_one_artifact_never_retries_or_downloads(self):
        outer = self.backup()
        first = 'actions/artifacts?per_page=100&page=1'
        self.values[first] = {'artifacts': [outer, dict(outer, digest='sha256:' + 'f' * 64)], 'total_count': 2}
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, 'Conflicting checkpoint artifact identities'):
            archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)
        self.assertEqual(self.calls, [first])
        self.sleep.assert_not_called()

    def test_repeated_independent_archives_coalesce_the_same_original_ids(self):
        outer = self.backup()
        newer = dict(outer, id=1002)
        self.values['actions/artifacts/1002/zip'] = self.values['actions/artifacts/1001/zip']
        records = archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer, newer], api=self.read)
        self.assertEqual([row['id'] for row in records], [11, 12])
        self.assertTrue(all(row['_checkpoint_archive']['backup_artifact_id'] == 1002 for row in records))

    def test_outer_github_digest_cannot_be_replaced_by_only_an_inner_manifest_hash(self):
        outer = self.backup()
        self.values['actions/artifacts/1001/zip'] = packed({'manifest.json': b'{}'})
        with self.assertRaisesRegex(ValueError, 'GitHub digest'):
            archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)

    def test_manifest_rejects_ambiguous_json_and_unexpected_fields(self):
        outer = self.backup()
        original_files = {path.relative_to(self.root / 'snapshot').as_posix(): path.read_bytes()
                          for path in (self.root / 'snapshot').rglob('*') if path.is_file()}
        original_manifest = json.loads(original_files['manifest.json'])
        malformed = [b'{"schema_version":1,"schema_version":1}',
                     b'{"extra":NaN}', b'{"extra":Infinity}', b'{"extra":-Infinity}',
                     b'{"extra":1e999}', b'[]']
        for kind in ('boolean_schema', 'extra_top', 'extra_item', 'missing_item', 'conclusion'):
            manifest = deepcopy(original_manifest)
            if kind == 'boolean_schema': manifest['schema_version'] = True
            elif kind == 'extra_top': manifest['unexpected'] = 'field'
            elif kind == 'extra_item': manifest['artifacts'][0]['unexpected'] = 'field'
            elif kind == 'missing_item': del manifest['artifacts'][0]['zip_bytes']
            else: manifest['source_conclusion'] = 'success'
            malformed.append(json.dumps(manifest).encode())
        for payload in malformed:
            with self.subTest(payload=payload[:70]):
                files = dict(original_files, **{'manifest.json': payload})
                raw = packed(files)
                selected = dict(outer, digest='sha256:' + hashlib.sha256(raw).hexdigest(), size_in_bytes=len(raw))
                self.values['actions/artifacts/1001/zip'] = raw
                with self.assertRaises(ValueError):
                    archive.preserved_artifacts(REPOSITORY, RUN, inventory=[selected], api=self.read)

    def test_source_capture_requires_an_allowed_terminal_conclusion(self):
        for conclusion in (None, 'in_progress', 'unknown', True):
            with self.subTest(conclusion=conclusion), tempfile.TemporaryDirectory(dir=self.root) as directory:
                self.values[f'actions/runs/{RUN}/attempts/{ATTEMPT}']['conclusion'] = conclusion
                with self.assertRaises(ValueError):
                    archive.capture(REPOSITORY, RUN, ATTEMPT, Path(directory) / 'capture', api=self.read)

    def test_cancelled_first_attempt_without_any_jobs_or_artifacts_is_a_noop(self):
        meta = run_metadata(); meta.update(run_attempt=1, conclusion='cancelled')
        self.values.update({f'actions/runs/{RUN}': meta, f'actions/runs/{RUN}/attempts/1': meta,
                            f'actions/runs/{RUN}/artifacts?per_page=100&page=1': {'artifacts': [], 'total_count': 0},
                            f'actions/runs/{RUN}/attempts/1/jobs?per_page=100&page=1': {'jobs': [], 'total_count': 0}})
        output = self.root / 'github-output'
        with patch.dict('os.environ', {'GITHUB_OUTPUT': str(output)}):
            result = archive.capture(REPOSITORY, RUN, 1, self.root / 'capture', api=self.read)
        self.assertEqual(result['artifact_name'], '')
        self.assertEqual(result['artifacts'], [])
        self.assertFalse((self.root / 'capture').exists())
        self.assertEqual(output.read_text(), 'artifact_name=\n')

    def test_empty_artifacts_cannot_hide_jobs_incomplete_jobs_or_a_later_attempt(self):
        for kind in ('job', 'incomplete_jobs', 'missing_count', 'later_attempt', 'not_cancelled'):
            with self.subTest(kind=kind):
                attempt = 2 if kind == 'later_attempt' else 1
                meta = run_metadata(); meta.update(run_attempt=attempt,
                    conclusion='failure' if kind == 'not_cancelled' else 'cancelled')
                jobs = {'jobs': [{'id': 1}] if kind == 'job' else [],
                        'total_count': 1 if kind == 'incomplete_jobs' else (1 if kind == 'job' else 0)}
                if kind == 'missing_count': jobs.pop('total_count')
                self.values.update({f'actions/runs/{RUN}': meta, f'actions/runs/{RUN}/attempts/{attempt}': meta,
                    f'actions/runs/{RUN}/artifacts?per_page=100&page=1': {'artifacts': [], 'total_count': 0},
                    f'actions/runs/{RUN}/attempts/{attempt}/jobs?per_page=100&page=1': jobs})
                with self.assertRaises(ValueError):
                    archive.capture(REPOSITORY, RUN, attempt, self.root / 'capture', api=self.read)

    def test_raw_retrieval_refreshes_backup_and_original_attempt_metadata(self):
        self.backup()
        record = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)[0]
        self.calls.clear()
        self.assertEqual(archive.read_preserved_artifact(REPOSITORY, RUN, record, api=self.read), self.raw[11])
        self.assertIn('actions/artifacts/1001', self.calls)
        self.assertIn(f'actions/runs/{BACKUP}', self.calls)
        self.assertIn(f'actions/runs/{RUN}/attempts/{ATTEMPT}', self.calls)
        self.values[f'actions/runs/{BACKUP}']['conclusion'] = 'failure'
        with self.assertRaises(ValueError):
            archive.read_preserved_artifact(REPOSITORY, RUN, record, api=self.read)

    def test_backup_origin_must_be_successful_same_repository_workflow_run_on_main(self):
        outer = self.backup()
        for field, value in (('event', 'pull_request'), ('head_branch', 'feature'),
                             ('conclusion', 'failure'), ('path', archive.SOURCE_WORKFLOW),
                             ('head_repository', {'id': 20, 'full_name': 'attacker/project'})):
            with self.subTest(field=field):
                meta = run_metadata(BACKUP, backup=True); meta[field] = value
                self.values[f'actions/runs/{BACKUP}'] = meta
                with self.assertRaises(ValueError):
                    archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)

    def test_backup_rejects_manifest_source_and_candidate_selector_forgery(self):
        for kind in ('source', 'candidate'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir=self.root) as directory:
                previous = self.root; self.root = Path(directory)
                def mutate(manifest, _):
                    if kind == 'source': manifest['source']['head_sha'] = 'b' * 40
                    else: manifest['artifacts'][1]['metadata']['name'] = 'validation-' + 'd' * 64 + '-2'
                outer = self.backup(mutate)
                with self.assertRaises(ValueError):
                    archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)
                self.root = previous

    def test_backup_rejects_missing_extra_or_modified_inner_zip(self):
        for kind in ('missing', 'extra', 'modified'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(dir=self.root) as directory:
                previous = self.root; self.root = Path(directory)
                def mutate(_, files):
                    if kind == 'missing': del files['artifacts/11.zip']
                    elif kind == 'extra': files['unexpected.txt'] = b'extra'
                    else: files['artifacts/11.zip'] = packed({'ledger.json': b'changed'})
                outer = self.backup(mutate)
                with self.assertRaises(ValueError):
                    archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)
                self.root = previous

    def test_read_rejects_mutated_original_record_or_backup_locator(self):
        self.backup()
        record = archive.preserved_artifacts(REPOSITORY, RUN, api=self.read)[0]
        for field, value in (('name', 'different-name'), ('digest', 'sha256:' + '0' * 64)):
            altered = deepcopy(record); altered[field] = value
            with self.assertRaisesRegex(ValueError, 'provenance changed'):
                archive.read_preserved_artifact(REPOSITORY, RUN, altered, api=self.read)

    def test_size_limits_are_enforced_before_extracting_inner_payloads(self):
        outer = self.backup()
        with patch.object(archive, 'MAX_ZIP_BYTES', 1):
            with self.assertRaises(ValueError):
                archive.preserved_artifacts(REPOSITORY, RUN, inventory=[outer], api=self.read)

    def test_zip_duplicate_and_symlink_members_are_rejected(self):
        for symlink in (False, True):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w') as handle:
                info = zipfile.ZipInfo('file')
                if symlink: info.external_attr = (stat.S_IFLNK | 0o777) << 16
                handle.writestr(info, b'data')
                if not symlink: handle.writestr('FILE', b'data')
            with self.assertRaises(ValueError):
                archive._members(stream.getvalue())


if __name__ == '__main__':
    unittest.main()
