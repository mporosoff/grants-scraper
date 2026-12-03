"""Exact live bytes must pass the same catalog loader used before publication."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import release_candidate as c
from tools import verify_release_live as live


class CatalogStartupLiveTests(unittest.TestCase):
    def setUp(self):
        self.assets = {name: ('public exact bytes: ' + name).encode() for name in live.CATALOG_STARTUP_PATHS}
        self.hashes = {name: c.digest(raw) for name, raw in self.assets.items()}
        self.manifest = {'candidate_id': 'exact-candidate', 'files': self.hashes}
        self.proof = {'schema_version': 1, 'verified': True, 'input_hashes': self.hashes,
                      'loader': {'state': 'ready', 'executions': 1, 'initializations': 1}}

    def test_node_receives_exact_downloaded_public_bytes_in_isolation(self):
        def execute(command, **kwargs):
            self.assertEqual(command[:2], ['node', str(c.ROOT / 'tools/verify_catalog_startup.mjs')])
            self.assertEqual(command[2], '--root')
            self.assertEqual(kwargs, {'capture_output': True, 'text': True, 'timeout': 90})
            target = Path(command[3])
            self.assertEqual({name: (target / name).read_bytes() for name in self.assets}, self.assets)
            return subprocess.CompletedProcess(command, 0, json.dumps(self.proof), '')
        with patch.object(live.subprocess, 'run', side_effect=execute):
            self.assertEqual(live.catalog_startup_check(self.assets, self.manifest), self.proof)

    def test_missing_mismatched_or_unproven_inputs_never_pass(self):
        for assets in ({}, dict(self.assets, **{'data/opportunities.js': b'other release'})):
            with self.subTest(inputs=list(assets)), patch.object(live.subprocess, 'run') as execute:
                with self.assertRaisesRegex(ValueError, 'inputs do not match'):
                    live.catalog_startup_check(assets, self.manifest)
                execute.assert_not_called()
        for change in ({'verified': False}, {'input_hashes': {}}, {'loader': {'state': 'failed'}}, {'schema_version': 2}):
            proof = dict(self.proof, **change)
            with self.subTest(change=change), patch.object(live.subprocess, 'run', return_value=
                    subprocess.CompletedProcess([], 0, json.dumps(proof), '')):
                with self.assertRaisesRegex(ValueError, 'proof does not cover'):
                    live.catalog_startup_check(self.assets, self.manifest)

    def test_actual_loader_rejection_fails_the_live_receipt_despite_all_hashes_and_health_passing(self):
        publication = {'publication_sha': 'a' * 40}
        def fetch(url):
            name = url.removeprefix(live.SITE).split('?')[0]
            if name == 'release/candidate.json':
                return c.encoded(self.manifest)
            if name == 'release/publication.json':
                return c.encoded(publication)
            if name == 'pages-release-sha.txt':
                return (publication['publication_sha'] + '\n').encode()
            return self.assets[name]
        with tempfile.TemporaryDirectory() as directory:
            c.write_json(Path(directory) / 'publication.json', publication)
            c.write_json(Path(directory) / 'validation.json', {})
            with patch.object(live.c, 'load', return_value=self.manifest), \
                    patch.object(live, 'validate_publication'), patch.object(live, 'fetch', side_effect=fetch), \
                    patch.object(live, 'worker_check', return_value={'service': 'available'}), \
                    patch.object(live, 'worker_provenance', return_value={'verified': True}) as provenance, \
                    patch.object(live.subprocess, 'run', return_value=subprocess.CompletedProcess(
                        [], 1, '', 'The funding catalog timestamp is not canonical UTC.')):
                with self.assertRaisesRegex(ValueError, 'Live verification failed'):
                    live.verify('exact-bundle', directory, attempts=1)
                report = c.read_json(Path(directory) / 'live-verification.json')
                self.assertFalse(report['verified'])
                self.assertEqual(report['differences'], [])
                self.assertIn('catalog startup failed', report['handshake_error'])
                self.assertFalse(report['catalog_startup']['verified'])
                self.assertEqual(report['catalog_startup']['input_hashes'], self.hashes)
                self.assertEqual(report['next_retry_stage'], 'verify')
                provenance.assert_not_called()


if __name__ == '__main__':
    unittest.main()
