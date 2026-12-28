"""Offline contracts for official inventories, actionability and site integration."""

from datetime import date
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import quote

from scripts.build_catalog import record_identity
from scripts.build_changes import diff_catalogs
from scripts.build_feeds import build_feeds
from scripts.sources.adapters.darpa_iarpa import (
    DARPA, IARPA, DARPA_LIST, IARPA_LIST, DarpaIarpaAdapter, darpa_inventory, iarpa_inventory,
)
from scripts.sources.merge import merge_records, rebuild_catalog, resolve_live_records
from scripts.sources.registry import REGISTRY, collect


FIXTURES = Path(__file__).parent / "fixtures" / "darpa_iarpa"
AS_OF = date(2026, 9, 5)
QBI = "https://www.darpa.mil/research/programs/quantum-benchmarking-initiative"
IARPA_PROGRAM = "https://www.iarpa.gov/research-programs/example"


def payload():
    return {
        "darpa": json.loads((FIXTURES / "darpa.json").read_text(encoding="utf-8")),
        "iarpa": (FIXTURES / "iarpa_empty.html").read_text(encoding="utf-8"),
        "pages": {url: (FIXTURES / f"{name}.html").read_text(encoding="utf-8") for name, url in [
            ("qbi", QBI), ("shine", "https://www.darpa.mil/research/programs/shine"),
            ("resilient", "https://www.darpa.mil/research/programs/resilient"),
        ]},
    }


def adapter():
    instance = DarpaIarpaAdapter()
    instance.set_context({"as_of": AS_OF})
    return instance


def records(data=None):
    instance = adapter()
    with patch.object(instance, "fetch", return_value=data or payload()):
        return instance.collect()


def with_iarpa():
    """Synthetic open call using the verified IARPA program page structure."""
    data = payload()
    data["iarpa"] = '''<table class="iarpa-table table" id="rs">
      <thead><tr><th>Name</th><th>R&amp;D #</th></tr></thead><tbody>
      <tr><td><a href="/research-programs/example">Example quantum sensing research</a></td>
      <td>IARPA-BAA-26-01</td></tr></tbody></table>'''
    data["pages"][IARPA_PROGRAM] = '''<meta name="description" content="Innovative quantum sensing research.">
      <h2>Solicitation Status</h2>
      <p class="baa_content_block-content baa_content_status">BROAD AGENCY ANNOUNCEMENT (BAA)<br>OPEN</p>
      <a href="https://sam.gov/opp/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/view">IARPA-BAA-26-01</a>
      <h3 class="baa_content_block-label">Proposers' Day Date</h3>
      <p class="baa_content_block-content">September 6, 2026</p>
      <h3 class="baa_content_block-label">Release Date</h3>
      <p class="baa_content_block-content">August 1, 2026</p>
      <h3 class="baa_content_block-label">Proposal Due Date for Initial Round of Selections</h3>
      <p class="baa_content_block-content">September 1, 2026</p>
      <h3 class="baa_content_block-label">Proposal Due Date</h3>
      <p class="baa_content_block-content">October 15, 2026</p>
      <h3 class="baa_content_block-label">Closing Date</h3>
      <p class="baa_content_block-content">December 31, 2026</p>'''
    return data


class InventoryTests(unittest.TestCase):
    def test_single_enabled_adapter_and_live_population(self):
        self.assertEqual(sum(item.slug == "darpa-iarpa" for item in REGISTRY), 1)
        self.assertTrue(adapter().enabled)
        instance = adapter()
        calls = instance.parse(payload())
        self.assertEqual({call.opportunity_number for call in calls}, {
            "DARPA-PA-25-07-06", "DARPA-PA-25-07-04", "DARPA-PA-26-02-02", "DARPA-PA-26-02-01",
        })
        self.assertTrue(instance.diagnostics["iarpa_explicit_empty"])

    def test_exact_program_deadline_overrides_stale_table_and_sibling(self):
        calls = {call["opportunity_number"]: call for call in records()}
        stage_a = calls["DARPA-PA-26-02-02"]
        self.assertEqual(stage_a["close_date"], "2026-11-30")
        self.assertEqual(calls["DARPA-PA-26-02-01"]["close_date"], "2026-12-30")
        self.assertEqual(stage_a["deadlines"][0]["source_url"], QBI)
        self.assertIn("industrial", stage_a["description"])
        self.assertFalse(stage_a["status_verification_required"])
        self.assertIn("sam.gov/opp/", stage_a["detail_page"])

    def test_qbi_special_notice_is_a_boundary_without_becoming_a_research_call(self):
        # The Dec 28 program page puts the workshop directly after IV&V in
        # the same div. Both notices have independent dates and SAM actions.
        data = payload()
        number = "DARPA-PA-26-02-01"
        action = "https://sam.gov/workspace/contract/opp/e557c456c20243a5a0af2a3aa9fa5c59/view"
        data["darpa"] = [dict(row, field_close_date="2027-01-15", field_external_url=action)
                         for row in data["darpa"] if row["field_opportunity_number"] == number]
        topic = (f"<p>{number}</p><p>QBI Topic Independent Verification and Validation (IV&amp;V)</p>"
                 "<ul><li><strong>Published:</strong> Nov. 17, 2025</li>"
                 "<li><strong>Deadline:</strong> Jan. 15, 2027</li></ul>"
                 f'<p><a href="{action}"><span>Solicitation | IV&amp;V</span></a></p>')
        workshop = ("<ul><li>Published: Oct. 28, 2026</li><li>Deadline: Dec. 30, 2026</li></ul>"
                    '<p><a href="https://sam.gov/opp/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/view">Future workshops</a></p>')
        for header in ("<p>DARPA-SN-27-14</p>", "<p><strong>darpa sn 27 14</strong></p>"):
            data["pages"][QBI] = "<div>" + topic + header + workshop + "</div>"
            with self.subTest(header=header):
                calls = records(data)
                self.assertEqual([(r["opportunity_number"], r["posted_date"], r["close_date"], r["detail_page"])
                                  for r in calls], [(number, "2025-11-17", "2027-01-15", action)])
        # Prose mentioning a special notice cannot hide conflicting dates inside this child.
        data["pages"][QBI] = topic + "<p>See DARPA-SN-27-14 for details.</p>" + workshop
        with self.assertRaisesRegex(ValueError, "submission deadline.*conflicting"):
            adapter().parse(data)

    def test_join_duplicates_and_repeat_collection_keep_stable_ids(self):
        data = payload()
        data["darpa"] *= 2
        self.assertEqual(records(data), records())

    def test_darpa_number_formatting_is_normalized_in_inventory_and_program_blocks(self):
        for separator in (" ", "\u2011", ""):
            data = payload()
            for row in data["darpa"]:
                row["field_opportunity_number"] = row["field_opportunity_number"].lower().replace("-", separator)
            for url, html in data["pages"].items():
                data["pages"][url] = re.sub(r"DARPA-PA-\d{2}-\d{2}(?:-\d{2})?", lambda m: m.group().lower().replace("-", separator), html)
            with self.subTest(separator=separator):
                self.assertEqual(records(data), records())

    def test_unrecognized_darpa_child_numbers_degrade_instead_of_healthy_zero(self):
        data = payload()
        for row in data["darpa"]:
            if len(row["field_opportunity_number"].split("-")) == 5:
                row["field_opportunity_number"] = "DARPA-PA-FY26-UNKNOWN"
        instance = adapter()
        with patch.object(instance, "fetch", return_value=data):
            live, results = collect([instance])
        self.assertEqual(live, [])
        self.assertFalse(results[0].ok)
        self.assertIn("Unrecognized DARPA", results[0].error)

    def test_observed_qbi_workshop_notice_preserves_calls_and_fetch_inventory(self):
        fixture = json.loads((FIXTURES / "qbi_workshops_20261029.json").read_text(encoding="utf-8"))
        self.assertEqual(len(fixture["rows"]), 4)
        self.assertEqual(fixture["notice"]["type"], "s")
        data = payload()
        liquid = "https://www.darpa.mil/research/programs/liquid-surge"
        rows = json.loads((FIXTURES / "liquid_surge.json").read_text(encoding="utf-8")) + [
            row for row in data["darpa"] if row["field_opportunity_number"] == "DARPA-PA-26-02-01"]

        def run(inventory):
            responses = {DARPA_LIST: json.dumps(inventory), IARPA_LIST: data["iarpa"],
                QBI: data["pages"][QBI], liquid: (FIXTURES / "liquid_surge.html").read_text(encoding="utf-8")}
            instance = adapter()
            instance.set_context({"as_of": date(2026, 10, 29)})
            with patch.object(instance._client, "get_text", side_effect=responses.__getitem__) as fetch:
                published, results = collect([instance])
            self.assertTrue(results[0].ok, results[0].error)
            return published, [call.args[0] for call in fetch.call_args_list]

        baseline, requests = run(rows)
        self.assertEqual({row["opportunity_number"] for row in baseline},
                         {"DARPA-PA-25-07-05", "DARPA-PA-26-02-01"})
        self.assertEqual(set(requests), {DARPA_LIST, IARPA_LIST, QBI, liquid})
        actual, actual_requests = run(fixture["rows"] + rows)
        self.assertEqual(actual, baseline)
        self.assertEqual(actual_requests, requests)

    def test_workshop_notice_exception_does_not_hide_unknown_research_identifiers(self):
        fixture = json.loads((FIXTURES / "qbi_workshops_20261029.json").read_text(encoding="utf-8"))
        seed = next(row for row in fixture["rows"] if row["field_body_with_summary"])
        for number, title in (("DARPA-PA-FY27-UNKNOWN", "QBI workshops"),
                              ("DARPA-SN-27-14", "QBI workshop research funding"),
                              ("DARPA-SN-27-14", "QBI research opportunity")):
            row = {**seed, "field_opportunity_number": number, "title": title}
            with self.subTest(number=number, title=title), self.assertRaisesRegex(ValueError, "Unrecognized DARPA"):
                darpa_inventory([row])
        data = payload()
        for row in data["darpa"]:
            if row["field_opportunity_number"] == "DARPA-PA-26-02-01":
                row["title"] = "QBI workshops"
        self.assertIn("DARPA-PA-26-02-01", [row["opportunity_number"] for row in records(data)])

    def test_recognized_umbrella_only_inventory_is_a_healthy_zero(self):
        data = payload()
        data["darpa"] = [r for r in data["darpa"] if r["field_opportunity_number"] in {"DARPA-PA-26-02", "DARPA-PA-25-07"}]
        instance = adapter()
        with patch.object(instance, "fetch", return_value=data):
            live, results = collect([instance])
        self.assertEqual(live, [])
        self.assertTrue(results[0].ok)

    def test_umbrella_events_rfis_and_other_darpa_topics_are_excluded(self):
        data = payload()
        seed = next(row for row in data["darpa"] if row["field_opportunity_number"] == "DARPA-PA-25-07-06" and row["field_body_with_summary"])
        for title in ["RFI: SHINE", "Proposers' Day: SHINE", "Draft SHINE", "Future Program: SHINE", "Industry Day: SHINE"]:
            with self.subTest(title=title):
                data["darpa"] = [{**seed, "title": title}]
                self.assertEqual(records(data), [])
        data["darpa"] = [{**seed, "field_opportunity_number": "DARPA-PA-25-07"}]
        self.assertEqual(records(data), [])

    def test_expired_and_future_open_dates_never_admit_a_call(self):
        for original, replacement in [("Nov. 30, 2026", "Aug. 30, 2026"),
                                      ("March 9, 2026", "October 9, 2026")]:
            data = payload()
            data["pages"][QBI] = data["pages"][QBI].replace(original, replacement)
            self.assertNotIn("DARPA-PA-26-02-02", [r["opportunity_number"] for r in records(data)])

    def test_missing_exact_child_block_is_a_source_failure(self):
        data = payload()
        data["pages"][QBI] = data["pages"][QBI].replace("DARPA-PA-26-02-02", "DARPA-PA-26-02-99")
        with self.assertRaisesRegex(ValueError, "exact solicitation"):
            adapter().parse(data)

    def test_unknown_inventory_shapes_fail_closed(self):
        for html in ["<html>maintenance</html>", '<table id="rs"><th>R&amp;D #</th><tbody></tbody></table>']:
            with self.assertRaises(ValueError):
                iarpa_inventory(html)
        data = payload()
        data["darpa"] = []
        with self.assertRaises(ValueError):
            adapter().parse(data)

    def test_unofficial_and_non_notice_action_links_degrade(self):
        for bad in ["https://sam.gov.evil.test/", "https://sam.gov/search/", "javascript:alert(1)"]:
            data = payload()
            for row in data["darpa"]:
                row["field_external_url"] = bad
            with self.assertRaisesRegex(ValueError, "required official route"):
                adapter().parse(data)

    def test_fetch_is_bounded_to_official_inventories_and_programs(self):
        data = payload()
        pages = {DARPA_LIST: json.dumps(data["darpa"]), IARPA_LIST: data["iarpa"], **data["pages"]}
        instance = adapter()
        with patch.object(instance._client, "get_text", side_effect=pages.__getitem__) as get:
            self.assertEqual(len(instance.collect()), 4)
        self.assertEqual(set(call.args[0] for call in get.call_args_list), set(pages))
        self.assertEqual(get.call_count, 5)

    def test_unrelated_pa_children_are_excluded_before_detail_fetch(self):
        data = with_iarpa()
        seed = next(row for row in data["darpa"] if row["field_opportunity_number"] == "DARPA-PA-25-07-06")
        other = {**seed, "title": "Other program research", "field_opportunity_number": "DARPA-PA-26-99-01",
                 "field_body_with_summary": '<p>Inviting submissions for another program. <a href="/research/programs/unrelated">Program</a></p>',
                 "field_body_with_summary_1": ""}
        data["darpa"].extend([other, {**other, "field_external_url": "https://sam.gov/search/"},
                              {**other, "field_opportunity_number": "DARPA-PA-FY26-UNRELATED"}])
        pages = {DARPA_LIST: json.dumps(data["darpa"]), IARPA_LIST: data["iarpa"], **data["pages"]}
        instance = adapter()
        with patch.object(instance._client, "get_text", side_effect=pages.__getitem__) as get:
            self.assertEqual(instance.collect(), records(with_iarpa()))
        self.assertFalse(any("unrelated" in call.args[0] for call in get.call_args_list))
        data["darpa"] = [other]
        data["iarpa"] = payload()["iarpa"]
        with patch.object(instance, "fetch", return_value=data):
            published, results = collect([instance])
        self.assertEqual(published, [])
        self.assertTrue(results[0].ok)

    def test_darpa_explicit_closed_markers_exclude_only_the_exact_call(self):
        for marker in ["Status: CLOSED", "Status — CLOSED", "<strong>CLOSED</strong>", "<span>Closed.</span>"]:
            data = with_iarpa()
            data["pages"][QBI] = data["pages"][QBI].replace(
                "Nov. 30, 2026", f"Nov. 30, 2026</p><p>{marker}")
            instance = adapter()
            with self.subTest(marker=marker), patch.object(instance, "fetch", return_value=data):
                published, results = collect([instance])
                self.assertTrue(results[0].ok)
                self.assertEqual(len(published), 4)
                self.assertNotIn("DARPA-PA-26-02-02", [r["opportunity_number"] for r in published])


class IarpaTests(unittest.TestCase):
    def test_open_research_call_uses_proposal_date_and_own_sponsor(self):
        call = next(r for r in records(with_iarpa()) if r["agency"] == IARPA)
        self.assertEqual(call["close_date"], "2026-10-15")
        self.assertEqual(call["posted_date"], "2026-08-01")
        self.assertEqual(call["deadlines"][0]["source_url"], IARPA_PROGRAM)
        self.assertEqual(call["source_type"], "Federal")

    def test_closed_draft_rfi_and_event_status_are_not_research_calls(self):
        for status in ["CLOSED", "DRAFT OPEN", "RFI OPEN", "Proposers' Day OPEN", "NOT OPEN", "NOT YET OPEN", "NOT CURRENTLY OPEN", "NO LONGER OPEN"]:
            data = with_iarpa()
            data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("<br>OPEN", f"<br>{status}")
            self.assertTrue(all(r["agency"] != IARPA for r in records(data)))

    def test_expired_proposal_is_not_revived_by_future_closing_or_event(self):
        data = with_iarpa()
        data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("October 15, 2026", "August 15, 2026")
        self.assertTrue(all(r["agency"] != IARPA for r in records(data)))

    def test_missing_blank_or_renamed_proposal_date_never_uses_administrative_closing(self):
        for label, value in [("Proposal Due Date", ""), ("Other Date", "October 15, 2026")]:
            data = with_iarpa()
            html = data["pages"][IARPA_PROGRAM]
            html = html.replace('>Proposal Due Date</h3>', f'>{label}</h3>').replace("October 15, 2026", value)
            data["pages"][IARPA_PROGRAM] = html
            with self.assertRaisesRegex(ValueError, "submission deadline"):
                adapter().parse(data)

    def test_other_solicitation_link_does_not_confirm_current_row(self):
        data = with_iarpa()
        data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("IARPA-BAA-26-01", "IARPA-BAA-25-01")
        with self.assertRaisesRegex(ValueError, "exact solicitation action"):
            adapter().parse(data)


class ConfirmationHealthTests(unittest.TestCase):
    def assert_degraded(self, data, message):
        instance = adapter()
        with patch.object(instance, "fetch", return_value=data):
            published, results = collect([instance])
        self.assertFalse(results[0].ok)
        self.assertIn(message, results[0].error)
        failed_prefixes = [part["id_prefix"] for part in results[0].diagnostics["partitions"] if not part["healthy"]]
        self.assertTrue(failed_prefixes)
        self.assertFalse(any(record["opportunity_id"].startswith(prefix) for record in published for prefix in failed_prefixes))
        cache = {"sources": {instance.slug: {"records": records(), "fetched_at": "2026-09-04"}}}
        live, updated, summary = resolve_live_records(results, cache, AS_OF)
        self.assertEqual({r["opportunity_id"] for r in live}, {r["opportunity_id"] for r in published})
        self.assertEqual(updated["sources"][instance.slug]["records"], live)
        self.assertFalse(summary[0]["healthy"])
        self.assertEqual(summary[0]["status"], "partial_refresh")

    def test_moved_darpa_program_routes_cannot_be_a_healthy_empty_refresh(self):
        data = payload()
        for row in data["darpa"]:
            for field in ("field_body_with_summary", "field_body_with_summary_1"):
                row[field] = row[field].replace("/research/programs/", "/new-program-route/")
        self.assert_degraded(data, "required official route")

    def test_darpa_missing_confirmation_paths_degrade_even_with_healthy_siblings(self):
        for old, new, message in [
            ("Nov. 30, 2026", "TBD", "submission deadline"),
            ("Nov. 30, 2026", "Nov. 30, 2099", "Implausible"),
            ("March 9, 2026", "TBD", "publication date"),
            ("Solicitation | Stage A", "Learn more", "exact solicitation action"),
            ("4a1aad28cb2a4b2ab1ee408c639202ef", "00000000000000000000000000000000", "conflicting exact"),
            ("https://sam.gov/opp/", "https://sam.gov/new-route/", "exact solicitation action"),
        ]:
            data = payload()
            data["pages"][QBI] = data["pages"][QBI].replace(old, new)
            with self.subTest(message=message, old=old):
                self.assert_degraded(data, message)

    def test_darpa_missing_submission_language_degrades(self):
        data = payload()
        for row in data["darpa"]:
            row["field_body_with_summary"] = ""
            row["field_body_with_summary_1"] = ""
        self.assert_degraded(data, "required official route")
        data = payload()
        for row in data["darpa"]:
            if row["field_opportunity_number"].startswith("DARPA-PA-"):
                links = " ".join(re.findall(r'<a\b.*?</a>', row["field_body_with_summary"], re.S))
                row["field_body_with_summary"] = "Disruption Opportunity: research details. " + links
                row["field_body_with_summary_1"] = ""
        self.assert_degraded(data, "research submission evidence")

    def test_inverted_windows_degrade_for_both_sponsors(self):
        data = payload()
        data["pages"][QBI] = data["pages"][QBI].replace("March 9, 2026", "December 9, 2026")
        self.assert_degraded(data, "Inverted research submission window")
        for released, deadline in [("November 1, 2026", "October 15, 2026"), ("July 20, 2026", "July 10, 2026")]:
            data = with_iarpa()
            data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("August 1, 2026", released).replace("October 15, 2026", deadline)
            self.assert_degraded(data, "Inverted research submission window")

    def test_iarpa_conflicting_or_invalid_exact_actions_degrade(self):
        for href in ["https://sam.gov/opp/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb/view", "https://sam.gov/search/"]:
            data = with_iarpa()
            data["pages"][IARPA_PROGRAM] += f'<a href="{href}">IARPA-BAA-26-01</a>'
            self.assert_degraded(data, "exact solicitation action")

    def test_duplicate_equivalent_iarpa_actions_are_not_a_conflict(self):
        data = with_iarpa()
        data["pages"][IARPA_PROGRAM] += '<a href="https://sam.gov/workspace/contract/opp/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/view">IARPA-BAA-26-01</a>'
        self.assertEqual(records(data), records(with_iarpa()))

    def test_conflicting_dates_and_statuses_degrade_instead_of_selecting_by_order(self):
        for block, message in [
            ('<h3 class="baa_content_block-label">Proposal Due Date</h3><p class="baa_content_block-content">September 1, 2026</p>', "conflicting solicitation field"),
            ('<p class="baa_content_status">BROAD AGENCY ANNOUNCEMENT (BAA) CLOSED</p>', "conflicting research solicitation status"),
        ]:
            data = with_iarpa()
            data["pages"][IARPA_PROGRAM] += block
            self.assert_degraded(data, message)
        data = payload()
        data["pages"][QBI] = data["pages"][QBI].replace("Nov. 30, 2026", "Nov. 30, 2026 Deadline: December 10, 2026")
        self.assert_degraded(data, "submission deadline")

    def test_duplicate_exact_darpa_blocks_degrade(self):
        data = payload()
        data["pages"][QBI] += '<p>DARPA-PA-26-02-02</p><p>Deadline: December 31, 2026</p>'
        self.assert_degraded(data, "one exact solicitation block")

    def test_iarpa_open_marker_in_unknown_context_is_not_positive_status(self):
        data = with_iarpa()
        data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("<br>OPEN", "<br>EXPECTED TO OPEN SOON")
        self.assert_degraded(data, "unrecognized research solicitation status")

    def test_closed_loop_research_is_not_a_closure_notice(self):
        data = payload()
        for row in data["darpa"]:
            if row["field_opportunity_number"] == "DARPA-PA-25-07-04":
                row["title"] = "Closed-loop concrete research"
        self.assertEqual(len(records(data)), 4)

    def test_iarpa_missing_confirmation_paths_degrade(self):
        for old, new, message in [
            ("<br>OPEN", "<br>STATUS UNKNOWN", "unrecognized research solicitation status"),
            ("baa_content_status", "changed_status_class", "status markup missing"),
            ("https://sam.gov/opp/", "https://sam.gov/new-route/", "exact solicitation action"),
            (">Proposal Due Date</h3>", ">Response date</h3>", "submission deadline"),
            ("October 15, 2026", "TBD", "submission deadline"),
            ("October 15, 2026", "October 15, 2099", "Implausible"),
            ("August 1, 2026", "TBD", "release date unparseable"),
        ]:
            data = with_iarpa()
            data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace(old, new)
            with self.subTest(message=message, old=old):
                self.assert_degraded(data, message)

    def test_verified_closed_and_expired_calls_remain_normal_exclusions(self):
        data = with_iarpa()
        data["pages"][QBI] = data["pages"][QBI].replace("Nov. 30, 2026", "Aug. 30, 2026")
        data["pages"][IARPA_PROGRAM] = data["pages"][IARPA_PROGRAM].replace("<br>OPEN", "<br>CLOSED")
        instance = adapter()
        with patch.object(instance, "fetch", return_value=data):
            published, results = collect([instance])
        self.assertTrue(results[0].ok)
        self.assertEqual(len(published), 3)

    def test_darpa_exclusions_precede_missing_admission_evidence(self):
        for closed in [True, False]:
            data = with_iarpa()
            for row in data["darpa"]:
                if row["field_opportunity_number"] == "DARPA-PA-26-02-02":
                    row["field_body_with_summary"] = f'<p>QBI research. <a href="{QBI}">Program</a></p>'
                    row["field_body_with_summary_1"] = ""
                    row["field_external_url"] = ""
            replacement = "TBD</p><p>Status: CLOSED" if closed else "Aug. 30, 2026"
            data["pages"][QBI] = data["pages"][QBI].replace("Nov. 30, 2026", replacement)
            instance = adapter()
            with self.subTest(closed=closed), patch.object(instance, "fetch", return_value=data):
                published, results = collect([instance])
                self.assertTrue(results[0].ok)
                self.assertEqual(len(published), 4)
                self.assertNotIn("DARPA-PA-26-02-02", [r["opportunity_number"] for r in published])

    def test_iarpa_exclusions_precede_missing_action_evidence(self):
        for closed in [True, False]:
            data = with_iarpa()
            html = data["pages"][IARPA_PROGRAM].replace("https://sam.gov/opp/", "https://sam.gov/search/")
            if closed:
                html = html.replace("<br>OPEN", "<br>CLOSED").replace("October 15, 2026", "TBD")
            else:
                html = html.replace("October 15, 2026", "August 15, 2026")
            data["pages"][IARPA_PROGRAM] = html
            instance = adapter()
            with self.subTest(closed=closed), patch.object(instance, "fetch", return_value=data):
                published, results = collect([instance])
                self.assertTrue(results[0].ok)
                self.assertEqual(len(published), 4)
                self.assertTrue(all(r["agency"] != IARPA for r in published))

    def test_page_failure_clears_entire_adapter_snapshot(self):
        instance = adapter()
        with patch.object(instance, "fetch", side_effect=ValueError("IARPA missing")):
            _, results = collect([instance])
        cache = {"sources": {instance.slug: {"records": records(), "fetched_at": "2026-09-04"}}}
        live, updated, summary = resolve_live_records(results, cache, AS_OF)
        self.assertEqual(live, [])
        self.assertEqual(updated["sources"][instance.slug]["records"], [])
        self.assertEqual(summary[0]["status"], "failed_no_fallback")


class IdentityAndIntegrationTests(unittest.TestCase):
    def test_browser_fixture_matches_adapter_records_and_search_index(self):
        catalog = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
        actual = rebuild_catalog({"schema_version": 3}, records(with_iarpa()), [])
        for field in ("opportunities", "search_index", "facets"):
            self.assertEqual(catalog[field], actual[field], field)

    def test_normalized_sponsor_and_number_dedup_preserves_grants_gov(self):
        external = records()[0]
        base = {**external, "source": "Grants.gov", "opportunity_id": "12345",
                "agency": "DARPA - Defense Sciences Office", "opportunity_number": "darpa pa 25 07 06"}
        merged, stats = merge_records([base], [external])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["opportunity_id"], "12345")
        self.assertEqual(merged[0]["source"], "Grants.gov")
        self.assertEqual(stats["external_added"], 0)
        self.assertEqual(record_identity(base), record_identity(external))

    def test_same_number_other_sponsor_and_same_title_other_number_survive(self):
        call = records()[0]
        another_sponsor = {**call, "agency": IARPA, "opportunity_id": "iarpa:other"}
        another_number = {**call, "opportunity_number": "DARPA-PA-25-07-99", "opportunity_id": "darpa:other"}
        unrelated = {**call, "agency": "Department of Energy", "opportunity_id": "doe:other"}
        merged, _ = merge_records([call], [another_sponsor, another_number, unrelated])
        self.assertEqual(len(merged), 4)
        self.assertEqual(len({record_identity(r) for r in merged}), 4)

    def test_snapshot_indexes_facets_feeds_and_alert_events_include_both_sponsors(self):
        calls = records(with_iarpa())
        catalog = rebuild_catalog({"schema_version": 3, "generated_at": "2026-09-05T12:00:00Z"}, calls, [])
        self.assertIn(DARPA, catalog["facets"]["agency"])
        self.assertIn(IARPA, catalog["facets"]["agency"])
        self.assertEqual(catalog["facets"]["source_type"]["Federal"], 5)
        self.assertIn("quantum", catalog["search_index"]["postings"])
        self.assertEqual(len(catalog["search_index"]["document_lengths"]), 5)
        events = diff_catalogs({"opportunities": []}, catalog, as_of=AS_OF)
        self.assertEqual({e["opportunity_id"] for e in events if e["type"] == "new"}, {r["opportunity_id"] for r in calls})
        with TemporaryDirectory() as directory:
            build_feeds(catalog, Path(directory), as_of=AS_OF)
            feed = (Path(directory) / "source-type/federal.xml").read_text(encoding="utf-8")
            for call in calls:
                self.assertIn(quote(call["opportunity_id"], safe=""), feed)
                self.assertIn(call["detail_page"], feed)


if __name__ == "__main__":
    unittest.main()
