"""NASA Table 3 keeps an owned first stage without inventing its obligation."""
from datetime import date
import unittest

from scripts.sources.adapters.nasa_roses import NasaRosesAdapter, parse_table
from scripts.submission_schedule import next_submission


class NasaTablePrerequisiteTests(unittest.TestCase):
    def record(self, first, full, *, code="E.3", title="Space Biology: Research Studies"):
        url = "https://nspires.nasaprs.com/external/solicitations/summary.do?solId=E3"
        rows = parse_table(f'<table><tr><td>{code}</td><td><a href="{url}">{title}</a>'
                           f'</td><td>{first}</td><td>{full}</td></tr></table>')
        adapter = NasaRosesAdapter()
        record = adapter.opportunity_for(rows[0], 2025).to_record(
            slug=adapter.slug, source=adapter.display_name, source_type=adapter.source_type)
        return record

    def test_retained_e3_pair_selects_the_earlier_step_without_claiming_it_is_mandatory(self):
        first, full = "01/08/2027 (Step-1)", "03/19/2027 (Step-2)"
        record = self.record(first, full)
        selected = next_submission(record, date(2026, 11, 30))
        self.assertEqual(record["close_date"], "2027-03-19")
        self.assertEqual(record["close_date_note"], first + " | " + full)
        self.assertEqual(selected["date"], "2027-01-08")
        event = selected["event"]
        self.assertEqual(event["kind"], "preproposal")
        self.assertEqual(event["stage"], "preproposal")
        self.assertIsNone(event["required"])
        self.assertEqual(event["obligation"], "unknown")
        self.assertEqual(event["citation"]["quote"], first)
        self.assertEqual(event["citation"]["source_url"], record["detail_page"])
        self.assertNotIn("requirement_citation", event)
        after_first = next_submission(record, date(2027, 1, 9))
        self.assertEqual(after_first["date"], "2027-03-19")
        self.assertEqual(after_first["access"], "verify_prerequisite")

    def test_plain_second_cell_still_owns_a_later_full_submission(self):
        record = self.record("01/08/2027 (Step-1)", "03/19 /2027")
        self.assertEqual(next_submission(record, "2026-11-30")["date"], "2027-01-08")
        self.assertEqual(record["close_date"], "2027-03-19")

    def test_mandatory_noi_is_a_required_gate_with_native_obligation_citation(self):
        first = "01/04/2027 (Mandatory NOI)"
        record = self.record(first, "02/18/2027", code="D.11", title="U.S. Contributions to Ariel")
        selected = next_submission(record, "2027-01-05")
        self.assertEqual(selected["access"], "prerequisite_closed")
        gate = selected["prerequisites"][0]
        self.assertEqual(gate["kind"], "letter_of_intent")
        self.assertIs(gate["required"], True)
        self.assertEqual(gate["obligation"], "required")
        self.assertEqual(gate["requirement_citation"]["quote"], first)

    def test_optional_noi_does_not_close_the_later_full_submission(self):
        record = self.record("01/04/2027 (Optional NOI)", "02/18/2027")
        gate = next(event for event in record["deadlines"] if event["kind"] == "letter_of_intent")
        self.assertIs(gate["required"], False)
        self.assertEqual(gate["obligation"], "optional")
        selected = next_submission(record, "2027-01-05")
        self.assertEqual(selected["access"], "open")
        self.assertEqual(selected["date"], "2027-02-18")

    def test_phase_one_only_d3f_remains_its_full_submission(self):
        record = self.record("N/A", "01/28/2027 (Phase-1 via ARK RPS)",
                             code="D.3F", title="Astrophysics General Observer")
        self.assertEqual([event["kind"] for event in record["deadlines"]], ["application"])
        selected = next_submission(record, "2026-11-30")
        self.assertEqual(selected["date"], "2027-01-28")
        self.assertEqual(selected["access"], "open")

    def test_unowned_or_ambiguous_cells_do_not_create_a_prerequisite(self):
        cases = [
            ("01/08/2027", "03/19/2027"),
            ("01/08/2027 (Phase-1)", "03/19/2027 (Phase-2)"),
            ("01/08/2027 (Step-1)", "03/19/2027 (Mandatory NOI)"),
            ("01/08/2027 (Step-1) or 01/15/2027", "03/19/2027 (Step-2)"),
            ("01/08/2027 (Step-1)", "03/19/2027 or 03/26/2027 (Step-2)"),
            ("03/19/2027 (Step-1)", "01/08/2027 (Step-2)"),
            ("01/08/2027 (Step-1)", "01/08/2027 (Step-2)"),
            ("02/30/2027 (Step-1)", "03/19/2027 (Step-2)"),
            ("01/08/2027 (Step-1)", "02/30/2027 (Step-2)"),
            ("01/08/2027 (Step-1)", "TBD"),
        ]
        for first, full in cases:
            with self.subTest(first=first, full=full):
                record = self.record(first, full)
                self.assertFalse(any(event["kind"] in {"preproposal", "letter_of_intent"}
                                     for event in record["deadlines"]))


if __name__ == "__main__":
    unittest.main()
