"""Bounded offline tests for the official ARPA-H current-opportunity adapter."""

import json
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.currentness import record_is_current  # noqa: E402
from scripts.sources.adapters.arpa_h import (  # noqa: E402
    ArpaHAdapter,
    LIST_URL,
    parse_listing,
)
from scripts.sources.base import SourceAdapter  # noqa: E402
from scripts.submission_schedule import next_submission  # noqa: E402


FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "arpa_h"
    / "open_opportunities.html"
)


def adapter():
    instance = ArpaHAdapter.__new__(ArpaHAdapter)
    SourceAdapter.__init__(instance)
    instance._client = None
    return instance


def payload():
    listing = FIXTURE.read_text(encoding="utf-8")
    pages = {
        "/explore-funding/programs/fastpass": (
            "Solicitation Notice ID: ARPA-H-SOL-26-160 "
            "Full Proposal Due: November 10, 2026"
        ),
        "/explore-funding/programs/rest": (
            "Notice ID: ARPA-H-SOL-26-159 "
            "Solution Summary Requested by: August 12, 2026"
        ),
        "/explore-funding/programs/stream": (
            "Notice ID: ARPA-H-SOL-24-105 Proposal Due: September 14, 2026"
        ),
        "/explore-funding/initiatives-and-sprints/tigar": (
            "Notice ID: ARPA-H-SOL-26-144 Full Proposal Due: September 17, 2026"
        ),
        "/explore-funding/initiatives-and-sprints/ascent-ibo": (
            "Notice ID: ARPA-H-SOL-24-106 "
            "Solution Summary Requested by: October 15, 2026"
        ),
        "/explore-funding/sbir/2026-sbir-sttr-topics": (
            "Notice ID: 7599226SN106 Proposal Package Due: September 11, 2026"
        ),
    }
    return {"listing_html": listing, "detail_pages": pages}


def current_payload():
    fixture = FIXTURE.with_name("current_opportunities.json")
    pages = json.loads(fixture.read_text(encoding="utf-8"))
    return {
        "listing_html": "\n".join(pages["listing_html"]),
        "detail_pages": {
            path: "\n".join(lines) for path, lines in pages["detail_pages"].items()
        },
    }


class ListingTests(unittest.TestCase):
    def test_the_frozen_public_population_has_ten_rows(self):
        rows = parse_listing(payload()["listing_html"])
        self.assertEqual(len(rows), 10)
        self.assertEqual(
            {row["opportunity_class"] for row in rows},
            {"program", "initiative", "small_business", "mission_office_iso"},
        )
        self.assertEqual(
            sum(row["opportunity_class"] == "mission_office_iso" for row in rows),
            4,
        )

    def test_duplicate_links_do_not_duplicate_opportunities(self):
        listing = payload()["listing_html"]
        duplicate = listing.replace(
            "</body>",
            '<a href="/explore-funding/programs/fastpass">FASTPASS</a></body>',
        )
        self.assertEqual(len(parse_listing(duplicate)), 10)


class ParseTests(unittest.TestCase):
    def test_detail_pages_supply_notice_ids_and_dates(self):
        records = list(adapter().parse(payload()))
        by_id = {record.external_id: record for record in records}
        self.assertEqual(by_id["fastpass"].opportunity_number, "ARPA-H-SOL-26-160")
        self.assertEqual(by_id["fastpass"].close_date, "2026-11-10")
        self.assertEqual(by_id["tigar"].close_date, "2026-09-17")
        self.assertEqual(by_id["2026-sbir-sttr-topics"].opportunity_number,
                         "7599226SN106")

    def test_shared_umbrella_numbers_are_not_claimed_as_child_ids(self):
        by_id = {record.external_id: record for record in adapter().parse(payload())}
        self.assertIsNone(by_id["stream"].opportunity_number)
        self.assertIsNone(by_id["ascent-ibo"].opportunity_number)

    def test_canary_rejects_a_silent_population_collapse(self):
        thin = payload()
        thin["listing_html"] = (
            '<a href="/explore-funding/programs/fastpass">FASTPASS</a>'
        )
        thin["detail_pages"] = {
            "/explore-funding/programs/fastpass": "Notice ID: ARPA-H-SOL-26-160"
        }
        with self.assertRaisesRegex(ValueError, "canary failed"):
            adapter().parse(thin)

    def test_adapter_is_enabled_after_live_and_offline_canaries(self):
        self.assertTrue(ArpaHAdapter.enabled)


class CurrentListingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pages = current_payload()
        responses = {LIST_URL: pages["listing_html"]}
        responses.update({
            "https://arpa-h.gov" + path: content
            for path, content in pages["detail_pages"].items()
        })
        cls.client = Mock()
        cls.client.get_text.side_effect = responses.__getitem__
        opportunities = ArpaHAdapter(cls.client).collect()
        cls.records = {record["opportunity_id"]: record for record in opportunities}
        cls.record_count = len(opportunities)

    def test_official_current_sections_exclude_rfis_and_fetch_shared_page_once(self):
        self.assertEqual(self.record_count, 9)
        self.assertEqual(set(self.records), {
            "arpa-h:ascent", "arpa-h:ascent-ibo", "arpa-h:spectra",
            "arpa-h:ehi", "arpa-h:surpass", "arpa-h:ARPA-H-SOL-24-103",
            "arpa-h:ARPA-H-SOL-24-104", "arpa-h:ARPA-H-SOL-24-105",
            "arpa-h:ARPA-H-SOL-24-106",
        })
        self.assertEqual(self.client.get_text.call_count, 5)
        self.assertEqual(self.client.get_text.call_args_list.count(
            call("https://arpa-h.gov/explore-funding/programs/ascent")
        ), 1)

    def test_ascent_keeps_each_notice_and_schedule_with_its_own_track(self):
        track_3 = self.records["arpa-h:ascent"]
        track_2 = self.records["arpa-h:ascent-ibo"]
        self.assertEqual(track_3["detail_page"], track_2["detail_page"])
        self.assertEqual(track_3["opportunity_number"], "ARPA-H-SN-27-166")
        self.assertEqual(track_2["opportunity_number"], "ARPA-H-SN-26-158")
        self.assertEqual(track_3["close_date"], "2027-02-18")
        track_3_events = {event["kind"]: event for event in track_3["deadlines"]}
        self.assertEqual(len(track_3["deadlines"]), 2)
        summary = track_3_events["preapplication"]
        proposal = track_3_events["application"]
        self.assertEqual((summary["date"], summary["time"], summary["timezone"]),
                         ("2027-01-21", "3:00PM", "ET"))
        self.assertTrue(summary["required"])
        self.assertEqual((proposal["date"], proposal["time"], proposal["timezone"]),
                         ("2027-02-18", "3:00PM", "ET"))
        first_step = next_submission(track_3, "2026-12-18")
        self.assertEqual((first_step["date"], first_step["access"]), ("2027-01-21", "open"))
        after_summary = next_submission(track_3, "2027-01-22")
        self.assertEqual((after_summary["date"], after_summary["access"]),
                         ("2027-02-18", "prerequisite_closed"))
        track_2_events = {event["kind"]: event for event in track_2["deadlines"]}
        self.assertEqual(len(track_2["deadlines"]), 2)
        self.assertEqual(track_2_events["preapplication"]["date"], "2026-10-15")
        self.assertEqual(track_2_events["application"]["date_status"], "unknown")
        self.assertIsNone(track_2_events["application"]["date"])
        self.assertIsNone(track_2["close_date"])
        self.assertTrue(record_is_current(track_2, date(2026, 12, 18))[0])
        assigned_proposal = next_submission(track_2, "2026-12-18")
        self.assertEqual((assigned_proposal["date"], assigned_proposal["access"]),
                         (None, "continuation_only"))

    def test_spectra_keeps_technical_areas_and_exposes_the_new_applicant_window(self):
        record = self.records["arpa-h:spectra"]
        self.assertEqual(record["opportunity_number"], "ARPA-H-SOL-26-163")
        self.assertIsNone(record["close_date"])
        stages = {(event["track"], event["kind"]): event for event in record["deadlines"]}
        self.assertEqual(len(stages), 8)
        self.assertEqual(len(record["deadlines"]), 8)
        for track, day in (("TA1", "2026-12-02"), ("TA2", "2026-12-02"),
                           ("TA3", "2027-01-19"), ("TA4", "2026-10-21")):
            with self.subTest(track=track):
                summary = stages[(track, "preapplication")]
                self.assertEqual((summary["date"], summary["time"], summary["timezone"]),
                                 (day, "3:00PM", "ET"))
                self.assertTrue(summary["required"])
        self.assertEqual(stages[("TA3", "preapplication")]["window_start"], "2027-01-04")
        ta4 = stages[("TA4", "application")]
        self.assertEqual((ta4["date"], ta4["time"], ta4["timezone"], ta4["window_start"]),
                         ("2027-01-06", "3:00PM", "ET", "2026-11-23"))
        self.assertEqual(ta4["application_class"], "continuation")
        for track in ("TA1", "TA2", "TA3"):
            with self.subTest(track=track):
                proposal = stages[(track, "application")]
                self.assertEqual(proposal["date_status"], "unknown")
                self.assertIsNone(proposal["date"])
        upcoming = next_submission(record, "2026-12-18")
        self.assertEqual((upcoming["date"], upcoming["access"]), ("2027-01-19", "not_yet_open"))
        next_step = next_submission(record, "2027-01-04")
        self.assertEqual((next_step["date"], next_step["access"]), ("2027-01-19", "open"))
        self.assertEqual(next_step["event"]["track"], "TA3")

    def test_spectra_remains_current_after_the_summary_when_proposals_are_undated(self):
        record = self.records["arpa-h:spectra"]
        self.assertEqual(record_is_current(record, date(2027, 1, 20)), (True, "undated_verify_status"))
        next_step = next_submission(record, "2027-01-20")
        self.assertEqual((next_step["date"], next_step["access"]), (None, "continuation_only"))

    def test_select_only_programs_keep_qualified_proposal_windows(self):
        for slug, number, summary_date, proposal_date, clock, estimated in (
            ("surpass", "ARPA-H-SOL-26-164", "2026-11-30", "2027-02-01", (None, None), False),
            ("ehi", "ARPA-H-SOL-26-150", "2026-10-30", "2027-02-10", ("2:00PM", "ET"), True),
        ):
            with self.subTest(slug=slug):
                record = self.records[f"arpa-h:{slug}"]
                self.assertEqual(record["opportunity_number"], number)
                self.assertEqual(record["close_date"], proposal_date)
                self.assertEqual(len(record["deadlines"]), 2)
                stages = {event["kind"]: event for event in record["deadlines"]}
                summary = stages["preapplication"]
                proposal = stages["application"]
                self.assertEqual((summary["date"], proposal["date"]), (summary_date, proposal_date))
                self.assertEqual((summary["time"], summary["timezone"]), clock)
                self.assertEqual((proposal["time"], proposal["timezone"]), clock)
                self.assertTrue(summary["required"])
                self.assertEqual(proposal["application_class"], "continuation")
                self.assertIsNot(proposal.get("invitation_required"), True)
                self.assertEqual(proposal["estimated"], estimated)
                self.assertTrue(record_is_current(record, date(2026, 12, 18))[0])
                selected = next_submission(record, "2026-12-18")
                self.assertEqual((selected["date"], selected["access"]),
                                 (proposal_date, "continuation_only"))

    def test_mission_office_isos_keep_exact_notice_identity_and_rolling_access(self):
        for suffix, title in (
            ("103", "Resilient Systems Office ISO"),
            ("104", "Health Science Futures Office ISO"),
            ("105", "Scalable Solutions Office ISO"),
            ("106", "Proactive Health Office ISO"),
        ):
            number = f"ARPA-H-SOL-24-{suffix}"
            with self.subTest(number=number):
                record = self.records[f"arpa-h:{number}"]
                self.assertEqual(record["opportunity_number"], number)
                self.assertEqual(record["title"], title)
                self.assertTrue(record["rolling"])
                self.assertIsNone(record["close_date"])
                self.assertEqual(record["detail_page"], LIST_URL)
                self.assertEqual(record_is_current(record, date(2026, 12, 18)), (True, "rolling"))


class CurrentListingRejectionTests(unittest.TestCase):
    def test_unknown_listing_headings_do_not_promote_pages_to_open_opportunities(self):
        pages = current_payload()
        pages["listing_html"] = pages["listing_html"].replace(
            "<h2>Accepting Submissions</h2>", "<h2>Programs and Announcements</h2>",
        )
        with self.assertRaises(ValueError):
            adapter().parse(pages)

    def test_ascent_track_without_its_own_notice_does_not_borrow_a_sibling_notice(self):
        pages = current_payload()
        path = "/explore-funding/programs/ascent"
        pages["detail_pages"][path] = pages["detail_pages"][path].replace(
            'ARPA-H-SN-27-166', 'See program information',
        )
        with self.assertRaises(ValueError):
            adapter().parse(pages)

    def test_current_program_rejects_an_unrelated_detail_page(self):
        pages = current_payload()
        pages["detail_pages"]["/explore-funding/programs/ascent"] = (
            pages["detail_pages"]["/explore-funding/programs/spectra"]
        )
        with self.assertRaises(ValueError):
            adapter().parse(pages)

    def test_spectra_does_not_drop_an_entire_declared_technical_area(self):
        pages = current_payload()
        path = "/explore-funding/programs/spectra"
        pages["detail_pages"][path], removed = re.subn(
            r"<(p|li)>TA4:[^<]*(?:<br>[^<]*)?</\1>", "", pages["detail_pages"][path],
        )
        self.assertEqual(removed, 2)
        self.assertIn("TA4 - Enabling Technologies", pages["detail_pages"][path])
        with self.assertRaisesRegex(ValueError, "missing an owned technical area submission stage"):
            adapter().parse(pages)


if __name__ == "__main__":
    unittest.main()
