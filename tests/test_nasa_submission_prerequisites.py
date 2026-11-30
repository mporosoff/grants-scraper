"""Source-owned NASA gates must govern the next actionable submission."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import unittest

from scripts.sources.adapters.nasa_roses import NasaRosesAdapter, parse_table
from scripts.submission_schedule import project, project_nasa_prerequisite


FIXTURE = Path(__file__).parent / 'fixtures/parsing/nasa-required-submissions.json'
CASES = json.loads(FIXTURE.read_text(encoding='utf-8'))


class NasaSubmissionPrerequisiteTests(unittest.TestCase):
    def test_actual_source_clauses_recover_all_seven_required_gates(self):
        allowed = {'deadlines', 'has_preliminary_stage', 'preliminary_required',
                   'preliminary_stage_type', 'next_submission'}
        for case in CASES['cases']:
            with self.subTest(opportunity=case['record']['opportunity_id']):
                source, expected = deepcopy(case['record']), case['expected']
                original = deepcopy(source)
                result = project(source, CASES['as_of'])
                self.assertEqual(source, original)
                self.assertEqual({k: v for k, v in result.items() if k not in allowed},
                                 {k: v for k, v in source.items() if k not in allowed})
                self.assertEqual(result['deadlines'][:-1], source['deadlines'])
                gate = result['deadlines'][-1]
                self.assertEqual((gate['kind'], gate['stage'], gate['date']),
                                 (expected['kind'], expected['kind'], expected['preliminary_date']))
                self.assertIs(gate['required'], True)
                self.assertEqual(gate['obligation'], 'required')
                self.assertTrue(result['has_preliminary_stage'])
                self.assertIs(result['preliminary_required'], True)
                self.assertEqual(result['preliminary_stage_type'], expected['kind'])
                self.assertEqual(result['close_date'], expected['full_date'])
                self.assertEqual(result['next_submission']['date'], expected['next_date'])
                self.assertEqual(result['next_submission']['access'], expected['access'])
                for field in ('citation', 'requirement_citation'):
                    self.assertIn(gate[field]['quote'], source['description'])
                    self.assertEqual(gate[field]['source_field'], 'description')
                    self.assertEqual(gate[field]['source_url'], source['detail_page'])
                self.assertEqual(project(result, CASES['as_of']), result)

    def test_required_gate_closes_new_applicant_access_after_its_date(self):
        for case in CASES['cases']:
            with self.subTest(opportunity=case['record']['opportunity_id']):
                first = case['expected']['preliminary_date']
                full = case['expected']['full_date']
                on_first = project(case['record'], first)['next_submission']
                self.assertEqual((on_first['date'], on_first['access']), (first, 'open'))
                after = (date.fromisoformat(first) + timedelta(days=1)).isoformat()
                after_first = project(case['record'], after)['next_submission']
                self.assertEqual((after_first['date'], after_first['access']), (full, 'prerequisite_closed'))
                self.assertEqual(after_first['prerequisites'][0]['date'], first)
                after_full = (date.fromisoformat(full) + timedelta(days=1)).isoformat()
                self.assertEqual(project(case['record'], after_full)['next_submission']['access'], 'closed')

    def test_negations_headings_phase_one_and_bare_step_labels_add_no_mandatory_gate(self):
        for case in CASES['negative_controls']:
            with self.subTest(opportunity=case['record']['opportunity_id']):
                record = deepcopy(case['record'])
                self.assertEqual(project_nasa_prerequisite(record), record)

    def test_conflicting_owned_dates_or_stages_require_source_review(self):
        source = next(case['record'] for case in CASES['cases']
                      if case['record']['opportunity_id'] == '364302')
        for fault in ('header_conflict', 'another_pair', 'wrong_close', 'competing_cycle',
                      'optional', 'existing_conflict', 'foreign_owner', 'not_nasa', 'not_roses'):
            with self.subTest(fault=fault):
                record = deepcopy(source)
                if fault == 'header_conflict':
                    record['description'] = record['description'].replace('01/22/2027', '01/21/2027')
                elif fault == 'another_pair':
                    record['description'] += ' Step-1 proposals are due February 1, 2027, and Step-2 proposals are due July 1, 2027.'
                elif fault == 'wrong_close':
                    record['close_date'] = '2027-06-26'
                elif fault == 'competing_cycle':
                    record['deadlines'].append({'kind': 'application', 'date': '2028-06-25', 'cycle': 'FY2028'})
                elif fault == 'optional':
                    record['description'] += ' Step-1 proposals are optional.'
                elif fault == 'existing_conflict':
                    record['deadlines'].append({'kind': 'preproposal', 'date': '2027-01-21', 'required': None})
                elif fault == 'foreign_owner':
                    record['detail_page'] = 'https://example.org/notice'
                elif fault == 'not_nasa':
                    record['agency'] = 'Administration for Children and Families'
                else:
                    record['title'] = 'Home Study and Post-Release Services'
                self.assertEqual(project_nasa_prerequisite(record), record)

    def test_conflicting_mandatory_noi_declarations_are_not_joined(self):
        source = next(case['record'] for case in CASES['cases']
                      if case['record']['opportunity_id'] == '363747')
        record = deepcopy(source)
        record['description'] = record['description'].replace('by October 15, 2026', 'by October 16, 2026', 1)
        self.assertEqual(project_nasa_prerequisite(record), record)

    def listing(self, first, full):
        url = 'https://nspires.nasaprs.com/external/solicitations/summary.do?solId=E3'
        row = parse_table('<table><tr><td>E.3</td><td><a href="' + url
            + '">Space Biology: Research Studies</a></td><td>' + first
            + '</td><td>' + full + '</td></tr></table>')[0]
        adapter = NasaRosesAdapter()
        return adapter.opportunity_for(row, 2025).to_record(
            slug=adapter.slug, source=adapter.display_name, source_type=adapter.source_type)

    def test_native_stage_flags_preserve_explicit_or_unknown_obligation(self):
        for label, required, kind, after_access in [
                ('Step-1', None, 'preproposal', 'verify_prerequisite'),
                ('Mandatory NOI', True, 'letter_of_intent', 'prerequisite_closed'),
                ('Optional NOI', False, 'letter_of_intent', 'open')]:
            with self.subTest(label=label):
                record = self.listing('01/08/2027 (' + label + ')', '03/19/2027 (Step-2)')
                result = project(record, CASES['as_of'])
                self.assertTrue(result['has_preliminary_stage'])
                self.assertIs(result['preliminary_required'], required)
                self.assertEqual(result['preliminary_stage_type'], kind)
                self.assertEqual(result['next_submission']['date'], '2027-01-08')
                self.assertEqual(result['deadlines'], record['deadlines'])
                self.assertEqual(project(result, '2027-01-09')['next_submission']['access'], after_access)
                self.assertEqual(project(result, CASES['as_of']), result)

    def test_unowned_native_citation_does_not_set_source_stage_flags(self):
        record = self.listing('01/08/2027 (Step-1)', '03/19/2027 (Step-2)')
        record['deadlines'][1]['citation']['source_url'] += '-different-notice'
        self.assertFalse(project(record, CASES['as_of'])['has_preliminary_stage'])

    def test_sservi_source_owned_pair_retains_existing_behavior(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/submission-schedule.json').read_text(encoding='utf-8'))
        source = next(case['source_record'] for case in fixture
                      if case['name'].startswith('NASA SSERVI missed'))
        result = project(source, CASES['as_of'])
        self.assertEqual(result['close_date'], '2026-12-04')
        self.assertEqual(result['next_submission']['date'], '2026-12-04')
        self.assertEqual(result['next_submission']['access'], 'prerequisite_closed')
        self.assertEqual(result['next_submission']['prerequisites'][0]['date'], '2026-09-29')
        self.assertIs(result['next_submission']['prerequisites'][0]['required'], True)
        self.assertEqual(project(result, CASES['as_of']), result)


if __name__ == '__main__':
    unittest.main()
