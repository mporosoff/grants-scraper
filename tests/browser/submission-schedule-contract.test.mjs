import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {execFileSync} from "node:child_process";
import test from "node:test";
import "../../assets/submission-schedule.js";
import "../../assets/saved.js";

const api = globalThis.FUNDING_SUBMISSION_SCHEDULE;
const cases = JSON.parse(readFileSync(new URL("../fixtures/submission-schedule.json", import.meta.url), "utf8"));

test("saved administrative closes cannot become submissions or scalar fallback dates", () => {
  const record = {opportunity_id: "processing-close", title: "Processing close", close_date: "2026-12-16",
    deadlines: [{kind: "submission", date: "2026-12-16", date_qualifier: "administrative"},
      {kind: "application", date: "2026-10-14"}]};
  const saved = globalThis.FUNDING_SAVED.sanitizeItem(record);
  assert.equal(saved.deadlines[0].date_qualifier, "administrative");
  assert.equal(api.nextSubmission(saved, "2026-10-14").date, "2026-10-14");
  assert.equal(api.nextSubmission(saved, "2026-10-19").access, "closed");
  assert.equal(api.nextSubmission(saved, "2026-10-19").date, null);
  saved.deadlines = saved.deadlines.slice(0, 1);
  assert.deepEqual(api.events(saved), []);
  assert.equal(api.nextSubmission(saved, "2026-10-19").date, null);
  delete saved.deadlines[0].date_qualifier;
  assert.equal(api.nextSubmission(saved, "2026-10-19").access, "verify_stage");
  assert.equal(api.nextSubmission(saved, "2026-10-19").date, "2026-12-16");
});

test("saved SURPASS and STRI schedules keep required preliminary and full proposal stages", () => {
  const requiredCases = cases.filter(item => /^Required (SURPASS|STRI) /.test(item.name));
  assert.equal(requiredCases.length, 6);
  for (const item of requiredCases) {
    const saved = globalThis.FUNDING_SAVED.sanitizeItem(item.record);
    assert.equal(saved.deadlines[0].required, true, item.name);
    assert.equal(saved.deadlines[1].kind, "application", item.name);
    assert.equal(saved.close_date || null, item.record.close_date, "Source close date changed");
    const actual = api.nextSubmission(saved, item.as_of);
    assert.deepEqual({date: actual.date, access: actual.access, kind: actual.event?.kind ?? null},
      item.expected, item.name);
    if (item.name.endsWith("after prerequisite")) {
      assert.equal(actual.prerequisites[0].required, true, item.name);
      assert.equal(actual.event.date, item.record.deadlines[1].date, item.name);
    }
  }
});

test("saved windows retain opening dates and full source track identity", () => {
  const track = "Division of Chemistry - Chemistry of Life Processes, Chemical Structure and Dynamics, Chemical Theory, Models and Computational Methods";
  const saved = globalThis.FUNDING_SAVED.sanitizeItem({opportunity_id: "window", title: "Window",
    deadlines: [{kind: "application", date: "2026-09-15", window_start: "2026-09-01", track}]});
  const event = api.nextSubmission(saved, "2026-09-07").event;
  assert.equal(event.date, "2026-09-15");
  assert.equal(event.window_start, "2026-09-01");
  assert.equal(event.track, track);
});

test("saved continuation stages retain an explicit undated conditional deadline", () => {
  const item = cases.find(entry => entry.name.startsWith("ASCENT Track 2 continuation"));
  const saved = globalThis.FUNDING_SAVED.sanitizeItem({title: "ASCENT Track 2", opportunity_id: "arpa-h:ascent-track-2", ...item.record});
  const actual = api.nextSubmission(saved, item.as_of);
  assert.deepEqual({date: actual.date, access: actual.access, kind: actual.event?.kind ?? null}, item.expected);
  assert.equal(actual.event.date_status, "unknown");
  assert.equal(actual.prerequisites[0].date, "2026-10-15");
});

test("saved anticipated schedules retain uncertainty before and after the forecast date", () => {
  const saved = globalThis.FUNDING_SAVED.sanitizeItem({opportunity_id: "forecast", title: "Forecast",
    deadlines: [{kind: "application", date: "2026-07-31", date_qualifier: "anticipated", estimated: true}]});
  assert.equal(saved.deadlines[0].estimated, true);
  assert.equal(api.nextSubmission(saved, "2026-07-01").access, "verify_stage");
  assert.equal(api.nextSubmission(saved, "2026-09-07").access, "verify_stage");
});

test("browser and Python consumers select the same dates and access from typed schedules", () => {
  const python = JSON.parse(execFileSync("python", ["-c", "import json; from pathlib import Path; from scripts.submission_schedule import next_submission; print(json.dumps([next_submission(c['record'],c['as_of']) for c in json.loads(Path('tests/fixtures/submission-schedule.json').read_text())]))"], {encoding:"utf8"}));
  cases.forEach((item, index) => {
    const before = structuredClone(item.record);
    const actual = api.nextSubmission(item.record, item.as_of);
    assert.deepEqual({date: actual.date, access: actual.access, kind: actual.event?.kind ?? null}, item.expected, item.name);
    assert.deepEqual(actual, python[index], `${item.name}: cross-runtime parity`);
    assert.deepEqual(item.record, before, "Source fields were modified");
  });
});

test("saved aliases resolve only to one canonical opportunity", () => {
  const record = {opportunity_id:"123", source_aliases:[{opportunity_id:"exchange:RFP-1"}]};
  assert.equal(api.recordById([record], "exchange:RFP-1"), record);
  assert.equal(api.recordById([record], "123"), record);
  assert.equal(api.recordById([record, {...record, opportunity_id:"456"}], "exchange:RFP-1"), null);
});

test("invalid or undated native fields cannot become calendar dates", () => {
  for (const date of ["2027-02-30", "2027-13-01", "02/01/2027", null])
    assert.equal(api.nextSubmission({deadlines:[{kind:"application", date}]}, "2026-09-07").date, null);
});

test("saved snapshots retain undated required steps when the catalog is unavailable", () => {
  const record = {opportunity_id: "source-contract", title: "Source contract", close_date: "2027-05-01",
    submission_requirements: [{kind: "concept_paper", date: null, required: true}]};
  const saved = globalThis.FUNDING_SAVED.sanitizeItem(record);
  const result = api.nextSubmission(saved, "2026-09-07");
  assert.equal(result.date, "2027-05-01");
  assert.equal(result.access, "verify_prerequisite");
  assert.equal(result.prerequisites[0].required, true);
  assert.equal(result.prerequisites[0].date, null);
});

test("saved snapshots retain recommended dates and explicitly rolling prerequisites", () => {
  const record = {opportunity_id: "source-contract", title: "Source contract", close_date: "2026-11-16",
    deadlines: [{kind: "application", date: "2026-11-16", date_qualifier: "recommended"}],
    submission_requirements: [{kind: "white_paper", date: null, required: true, rolling: true}]};
  const saved = globalThis.FUNDING_SAVED.sanitizeItem(record);
  assert.equal(api.nextSubmission(saved, "2026-09-07").access, "open");
  assert.equal(api.nextSubmission(saved, "2026-11-17").access, "verify_stage");
});

test("saved Abstract schedules preserve both stages and unknown prerequisite access", () => {
  for (const item of cases.filter(item => item.name.startsWith("DARPA "))) {
    const saved = globalThis.FUNDING_SAVED.sanitizeItem(item.record);
    assert.deepEqual(api.events(saved).map(event => [event.kind, event.date]),
      [["abstract", "2026-11-03"], ["application", "2026-12-14"]]);
    assert.equal(saved.deadlines[0].required, item.record.deadlines[0].required);
    assert.equal(saved.close_date, "2026-12-14");
    const actual = api.nextSubmission(saved, item.as_of);
    assert.deepEqual({date: actual.date, access: actual.access, kind: actual.event?.kind ?? null},
      item.expected, item.name);
  }
});
