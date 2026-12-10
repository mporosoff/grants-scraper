"""Prove feed rollover can be repaired without replacing any retained records."""
from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.build_feeds import build_feeds
from tools import catalog_feed_recovery as recovery
from tools import release_candidate as c
from tools.catalog_publication_evidence import static_feed_findings


def hashes(root):
    return {p.relative_to(root).as_posix(): c.digest(p.read_bytes())
        for p in root.rglob('*') if p.is_file()}


class CatalogFeedRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='feed-recovery-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        base = {'source': 'Grants.gov', 'source_type': 'Federal', 'status': 'posted',
            'post_date': '2026-12-01', 'description': 'Funding for research',
            'funding_opportunity_url': 'https://example.gov/funding'}
        self.catalog = {'generated_at': recovery.SOURCE_CLOCK,
            'document_evidence_generated_at': recovery.EVIDENCE_CLOCK, 'record_count': 2,
            'opportunities': [
                dict(base, opportunity_id='123', title='Expired grant', close_date='2026-12-07',
                     topic_areas=['Expired Topic']),
                dict(base, opportunity_id='456', title='Current grant', close_date='2026-12-31',
                     topic_areas=['Current Topic']),
            ]}
        self.write('data/opportunities.js', ('globalThis.GRANT_CATALOG='
            + json.dumps(self.catalog) + ';\n').encode())
        self.write('data/search-v2-voyage-vectors.f16', b'preserved vector bytes')
        self.write('assets/catalog-loader.js', b'preserved runtime')
        self.write('feeds/changes.json', b'{"events":[]}\n')
        self.write('feeds/changes.xml', b'<feed xmlns="http://www.w3.org/2005/Atom"/>\n')
        build_feeds(self.catalog, self.root / 'feeds', as_of=date(2026, 12, 7))
        self.before = hashes(self.root)
        self.original = {'candidate_id': recovery.PARENT, 'generation_sha': recovery.GENERATION_SHA,
            'files': self.before}
        pins = patch.multiple(recovery, INPUT_HASHES={name: self.before[name] for name in recovery.INPUT_HASHES},
            RECORD_COUNT=2)
        pins.start()
        self.addCleanup(pins.stop)

    def write(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)

    def reports(self):
        day = recovery.VALIDATION_DAY.isoformat()
        rows = static_feed_findings(self.catalog, self.root / 'feeds', recovery.VALIDATION_DAY)
        identity = {'candidate_id': recovery.PARENT, 'candidate_hashes': self.before}
        common = {'candidate_id': recovery.PARENT, 'validation_sha': recovery.GENERATION_SHA,
            'next_retry_stage': 'validate', 'production_mutated': False}
        return {
            'failure.json': c.encoded(common | {'stage': 'validate'}),
            'validation-report.json': c.encoded(common | {'identity': identity,
                'generation_sha': recovery.GENERATION_SHA, 'gates': {
                    name: 'failed' if name == 'notice-projection' else 'passed' for name in c.GATES}}),
            'notice-projection.json': c.encoded({'candidate_id': recovery.PARENT, 'schema_version': 2,
                'validator': 'notice-projection-idempotence', 'validator_version': 'notice-publication-9',
                'validator_sha256': recovery.VALIDATOR_SHA, 'audit_day': day, 'feed_audit_day': day,
                'publication_ready': False, 'source_requests': 0, 'provider_requests': 0,
                'changes': rows, 'changed_records': 1, 'feed_recovery': {'candidate_id': recovery.PARENT,
                    'audit_day': day, 'source_requests': 0, 'provider_requests': 0}}),
        }

    def test_rollover_rebuilds_only_static_membership_from_retained_catalog(self):
        stale = static_feed_findings(self.catalog, self.root / 'feeds', recovery.VALIDATION_DAY)
        self.assertEqual({row['opportunity_id'] for row in stale}, {'123'})
        with patch('socket.socket.connect', side_effect=AssertionError('Network forbidden')):
            first = recovery.projection(self.root, '2026-12-08T15:00:00+00:00')
            later_same_day = recovery.projection(self.root, '2026-12-08T22:00:00Z')
        self.assertEqual(first, later_same_day)
        outputs, proof = first
        self.assertEqual(hashes(self.root), self.before)
        self.assertEqual(set(outputs), recovery.STATIC_ROOT_FILES | {
            'feeds/source-type/federal.xml', 'feeds/topic/current-topic.xml'})
        self.assertNotIn(b'Expired grant', outputs['feeds/all.xml'])
        self.assertIn(b'Current grant', outputs['feeds/all.xml'])
        index = json.loads(outputs['feeds/index.json'])
        self.assertEqual(index['generated_at'], json.loads((self.root / 'feeds/index.json').read_bytes())['generated_at'])
        self.assertIn('Opportunity changes', [feed['title'] for feed in index['feeds']])
        self.assertEqual(proof['original_generated_at'], recovery.SOURCE_CLOCK)
        self.assertEqual((proof['source_requests'], proof['provider_requests']), (0, 0))

    def test_requires_an_exact_parent_and_a_nonfuture_utc_recovery_clock(self):
        for stamp in ('2026-12-07T23:59:00Z', '2026-12-08T15:00:00',
                      '2026-12-08T15:00:00-05:00', '2099-01-01T00:00:00Z'):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, 'audit_clock'):
                recovery.projection(self.root, stamp)
        self.write('feeds/changes.xml', b'<other/>')
        with self.assertRaisesRegex(ValueError, 'Candidate bytes differ: feeds/changes.xml'):
            recovery.projection(self.root, '2026-12-08T15:00:00Z')

    def test_authenticates_the_failed_attempt_and_replays_observed_expiration(self):
        reports = self.reports()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            for name, raw in reports.items():
                z.writestr(name, raw)
        raw_zip = archive.getvalue()
        identifier, name, _ = recovery.VALIDATION_ARTIFACT
        digest = c.digest(raw_zip)
        run = {'id': recovery.VALIDATION_RUN, 'run_attempt': recovery.VALIDATION_ATTEMPT,
            'head_sha': recovery.GENERATION_SHA, 'head_branch': 'main',
            'path': recovery.auth.REFRESH, 'event': 'schedule', 'status': 'completed', 'conclusion': 'failure'}
        metadata = {'id': identifier, 'name': name, 'expired': False, 'digest': 'sha256:' + digest,
            'workflow_run': {'id': run['id'], 'head_sha': run['head_sha']}}
        by_path = {f"actions/runs/{run['id']}/attempts/{run['run_attempt']}": c.encoded(run),
            f'actions/artifacts/{identifier}': c.encoded(metadata),
            f'actions/artifacts/{identifier}/zip': raw_zip}
        with patch.multiple(recovery, VALIDATION_RECORDS=1, VALIDATION_ENTRIES=3,
                VALIDATION_FILES={k: c.digest(v) for k, v in reports.items()},
                VALIDATION_ARTIFACT=(identifier, name, digest)):
            proof = recovery.authenticate_failure(self.original, self.root, api=by_path.__getitem__)
            self.assertEqual(proof['affected_record_ids'], ['123'])
            self.assertEqual(proof['expired_entries'], 3)
            by_path[f'actions/artifacts/{identifier}/zip'] += b'x'
            with self.assertRaisesRegex(Exception, 'raw_artifact_digest'):
                recovery.authenticate_failure(self.original, self.root, api=by_path.__getitem__)

    def test_other_gate_failure_or_unreproducible_report_cannot_authorize_recovery(self):
        for which, key in [('validation-report.json', 'exact_failed_gate'),
                           ('notice-projection.json', 'exact_failure_replay')]:
            reports = self.reports()
            packet = json.loads(reports[which])
            if which == 'validation-report.json':
                packet['gates']['browser'] = 'failed'
            else:
                # Plausible counts and reasons still cannot substitute other
                # affected records for the actual Atom expiration findings.
                for row in packet['changes']:
                    row['opportunity_id'] = '456'
            reports[which] = c.encoded(packet)
            with self.subTest(packet=which), patch.multiple(recovery, VALIDATION_RECORDS=1,
                    VALIDATION_ENTRIES=3, VALIDATION_FILES={k: c.digest(v) for k, v in reports.items()}):
                with self.assertRaisesRegex(ValueError, key):
                    recovery.validate_failure(self.original, self.root, reports)


if __name__ == '__main__':
    unittest.main()
