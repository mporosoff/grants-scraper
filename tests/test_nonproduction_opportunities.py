"""Production admission and retained-candidate publication reject system tests."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import date, datetime, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree.ElementTree import Element, SubElement

from scripts import extract_document_evidence as evidence
from scripts.build_catalog import is_current, normalize_element
from scripts.nonproduction_opportunities import nonproduction_test_reason
from scripts.notice_structure_cache import StructureCache
from tools import verify_notice_publication as publication


FIXTURE = Path(__file__).parent / 'fixtures/parsing/nonproduction-opportunities.json'


class NonproductionOpportunityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.record = self.fixture['nonproduction_record']
        self.day = date.fromisoformat(self.fixture['as_of'])

    def xml_values(self, record, status='posted'):
        values = {xml: [record.get(key) or ''] for xml, key in (
            ('OpportunityID', 'opportunity_id'), ('OpportunityNumber', 'opportunity_number'),
            ('OpportunityTitle', 'title'), ('AgencyName', 'agency'),
            ('AgencyCode', 'agency_code'), ('Description', 'description'))}
        close = record.get('close_date')
        if close:
            values['EstimatedSynopsisCloseDate' if status == 'forecasted' else 'CloseDate'] = [
                date.fromisoformat(close).strftime('%m%d%Y')]
        values['LastUpdatedDate'] = ['12022026']
        return values

    def element(self, values, status):
        tag = 'OpportunityForecastDetail_1_0' if status == 'forecasted' else 'OpportunitySynopsisDetail_1_0'
        element = Element(tag)
        for key, values in values.items():
            for value in values:
                SubElement(element, key).text = value
        return element

    def prepared(self, records):
        now = datetime(2026, 12, 3, tzinfo=timezone.utc)
        catalog = {'generated_at': evidence.iso_utc(now), 'opportunities': deepcopy(records)}
        with tempfile.TemporaryDirectory(prefix='test-notice-') as directory:
            return evidence.enrich_document_evidence(catalog, {'records': {}}, now=now,
                max_documents=0, max_subtopic_documents=0, request_delay=0,
                fetcher=lambda *_: self.fail('Test guard must not fetch source documents'),
                structure_cache=StructureCache(directory))

    def test_actual_grants_record_is_rejected_before_normalization(self):
        self.assertEqual(nonproduction_test_reason(self.record), 'test_submission_number')
        for status in ('posted', 'forecasted'):
            with self.subTest(status=status):
                values = self.xml_values(self.record, status)
                self.assertFalse(is_current(values, status, self.day))
                self.assertIsNone(normalize_element(self.element(values, status), self.day))

    def test_title_and_number_independently_recognize_case_and_whitespace(self):
        number = dict(self.record, opportunity_number=' 2028 eNd To EnD tEsT\n', title='Arts project funding')
        self.assertEqual(nonproduction_test_reason(number), 'test_submission_number')
        title = dict(self.record, opportunity_number='NEA-2028-REAL',
                     title=' TESTING THE GRANT\n SUBMISSION PROCESS FROM START TO FINISH ')
        self.assertEqual(nonproduction_test_reason(title), 'test_submission_title')
        self.assertFalse(is_current(self.xml_values(title), 'posted', self.day))
        self.assertEqual(nonproduction_test_reason(dict(number, opportunity_number='ENDTOENDTEST')),
                         'test_submission_number')

    def test_legacy_test_agency_and_do_not_apply_rules_are_preserved(self):
        agency = {'agency': 'Example IV&V Test Agency', 'title': 'DEMO-123'}
        description = {'description': 'This is a test NOFO. Do not apply.'}
        self.assertEqual(nonproduction_test_reason(agency), 'test_agency')
        self.assertEqual(nonproduction_test_reason(description), 'test_notice_do_not_apply')
        for record in (agency, description):
            self.assertFalse(is_current(self.xml_values(record), 'posted', self.day))
        self.assertIsNone(nonproduction_test_reason({
            'description': 'test NOFO ' + 'x' * 130 + ' do not apply'}))

    def test_actual_scientific_testing_and_demonstration_records_remain_publishable(self):
        controls = self.fixture['scientific_negative_controls']
        self.assertEqual(len(controls), 23)
        for record in controls:
            with self.subTest(identifier=record['opportunity_id']):
                self.assertIsNone(nonproduction_test_reason(record))
        record = next(row for row in controls if row['opportunity_id'] == '364329')
        values = self.xml_values(record)
        self.assertTrue(is_current(values, 'posted', self.day))
        self.assertEqual(normalize_element(self.element(values, 'posted'), self.day)['opportunity_id'],
                         record['opportunity_id'])

    def test_identifier_and_title_bounds_do_not_filter_scientific_fragments(self):
        for record in (
            {'opportunity_number': 'RESEARCH-2028ENDTOENDTEST-METHODS'},
            {'title': 'End-to-end scientific testbed for grant-funded instrumentation'},
            {'title': 'Testing the reliability of grant-funded infrastructure'},
            {'title': 'Demonstration projects and proficiency testing'},
        ):
            with self.subTest(record=record):
                self.assertIsNone(nonproduction_test_reason(record))

    def test_retained_candidate_cannot_publish_an_injected_system_test(self):
        catalog, cache = self.prepared([self.record])
        before = deepcopy((catalog, cache))
        # This is a stable notice projection: the system-test exclusion itself
        # must block it, rather than an unrelated document replay difference.
        with patch.object(publication, 'nonproduction_record_findings', return_value=[]):
            self.assertTrue(publication.verify(catalog, cache)['publication_ready'])
        report = publication.verify(catalog, cache, candidate_id='retained-test-candidate')
        self.assertFalse(report['publication_ready'])
        finding = next(row for row in report['changes'] if row.get('reason') == 'nonproduction_test_opportunity')
        self.assertEqual(finding['opportunity_id'], '364331')
        self.assertEqual(finding['differences'][0]['before'], {'opportunity_number': '2028ENDTOENDTEST'})
        self.assertEqual(finding['differences'][0]['after'],
                         {'publishable': False, 'reason': 'test_submission_number'})
        self.assertEqual((report['source_requests'], report['provider_requests']), (0, 0))
        self.assertEqual((catalog, cache), before)

    def test_both_test_records_get_canonical_diagnostics_and_no_description_leaks(self):
        other = dict(self.record, opportunity_id='test-title', opportunity_number='ORDINARY',
                     description='private-like diagnostic text must not be copied')
        catalog, cache = self.prepared([self.record, other])
        report = publication.verify(catalog, cache)
        self.assertEqual(report['changed_records'], 2)
        findings = [row for row in report['changes'] if row.get('reason') == 'nonproduction_test_opportunity']
        self.assertEqual({row['opportunity_id'] for row in findings}, {'364331', 'test-title'})
        self.assertNotIn(other['description'], json.dumps(findings))
        oversized = dict(self.record, opportunity_number=' 2028' + ' ' * 400 + 'ENDTOENDTEST')
        finding = publication.nonproduction_record_findings({'opportunities': [oversized]})[0]
        self.assertLessEqual(len(finding['differences'][0]['before']['opportunity_number']), 200)

    def test_scientific_control_has_no_publication_test_findings(self):
        control = next(row for row in self.fixture['scientific_negative_controls']
                       if row['opportunity_id'] == '364329')
        catalog, cache = self.prepared([control])
        self.assertTrue(publication.verify(catalog, cache)['publication_ready'])

    def test_withdrawn_test_cannot_remain_as_a_current_new_change_event(self):
        from tools.catalog_publication_evidence import change_snapshot_findings
        event = deepcopy(self.fixture['current_new_event'])
        control = deepcopy(self.fixture['scientific_negative_controls'][0])
        catalog = {'generated_at': self.fixture['source_generated_at'], 'opportunities': [control]}
        self.assertEqual(event['changed_at'], catalog['generated_at'])
        self.assertEqual(event['opportunity_id'], '364331')
        findings = change_snapshot_findings(catalog, {'events': [event]})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]['opportunity_id'], '364331')
        self.assertEqual(findings[0]['reason'], 'current_change_snapshot_differs_from_catalog')
        self.assertEqual(findings[0]['event_type'], 'new')
        self.assertEqual(change_snapshot_findings(catalog, {'events': []}), [])

    def test_feeds_only_serving_gate_cannot_bypass_test_record_exclusion(self):
        catalog, _ = self.prepared([self.record])
        with tempfile.TemporaryDirectory(prefix='test-notice-cli-') as directory:
            output = Path(directory) / 'report.json'
            argv = ['verify_notice_publication', '--feeds-only', '--as-of', self.day.isoformat(),
                    '--candidate-id', 'retained-test-candidate', '--output', str(output)]
            with patch('sys.argv', argv), patch.object(publication, 'read_catalog', return_value=catalog), \
                    patch('tools.catalog_publication_evidence.static_feed_findings', return_value=[]), \
                    redirect_stdout(StringIO()):
                with self.assertRaises(SystemExit):
                    publication.main()
            report = json.loads(output.read_text(encoding='utf-8'))
            self.assertFalse(report['publication_ready'])
            self.assertEqual(report['changes'][0]['opportunity_id'], '364331')
            self.assertEqual(report['changes'][0]['reason'], 'nonproduction_test_opportunity')
            self.assertEqual((report['source_requests'], report['provider_requests']), (0, 0))


if __name__ == '__main__':
    unittest.main()
