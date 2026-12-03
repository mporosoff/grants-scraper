import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../assets/catalog-loader.js", import.meta.url), "utf8");
const first = source.indexOf("  function statusIdentity(");
const last = source.indexOf("  function validatedMetadata()", first);
assert.ok(first >= 0 && last > first);
const clock = vm.createContext({ Date });
vm.runInContext(source.slice(first, last), clock);

test("recovered catalog audit timestamps retain their canonical UTC release identity", () => {
  for (const timestamp of [
    "2026-12-03T14:13:18.070515Z",
    "2026-12-03T14:13:18.070515+00:00",
    "2026-12-03T15:13:18.070515+01:00",
    "2026-12-03T09:13:18.070515-05:00",
  ]) {
    const catalog = {
      generated_at: "2026-12-03T12:44:01.421876Z",
      catalog_audit_generated_at: timestamp,
    };
    assert.equal(clock.catalogPipelineTimestamp(catalog).value, "2026-12-03T14:13:18.070515Z");
    assert.equal(clock.catalogAssetVersion(catalog), "catalog-20261203T141318070515Z");
  }
});

test("pipeline selection orders mixed UTC representations at microsecond precision", () => {
  for (const [earlier, later] of [
    ["2026-12-03T14:13:18.070515+00:00", "2026-12-03T14:13:18.070900Z"],
    ["2026-12-03T14:13:18.070515Z", "2026-12-03T14:13:18.070900+00:00"],
    ["2026-12-03T14:13:18.070515+00:00", "2026-12-03T14:13:18.070516Z"],
  ]) {
    for (const [generated_at, catalog_audit_generated_at] of [[earlier, later], [later, earlier]]) {
      const catalog = { generated_at, catalog_audit_generated_at };
      assert.equal(clock.catalogPipelineTimestamp(catalog).value,
        later.replace("+00:00", "Z"));
      assert.equal(clock.catalogAssetVersion(catalog),
        later.includes("070516") ? "catalog-20261203T141318070516Z" : "catalog-20261203T141318070900Z");
    }
  }
});

test("normalized pipeline timestamps match Python metadata fractional formatting", () => {
  for (const [timestamp, normalized, version] of [
    ["2026-12-03T14:13:18+00:00", "2026-12-03T14:13:18Z", "catalog-20261203T141318000000Z"],
    ["2026-12-03T14:13:18.000000Z", "2026-12-03T14:13:18Z", "catalog-20261203T141318000000Z"],
    ["2026-12-03T14:13:18.1+00:00", "2026-12-03T14:13:18.100000Z", "catalog-20261203T141318100000Z"],
    ["2026-12-03T23:13:18.070515-05:00", "2026-12-04T04:13:18.070515Z", "catalog-20261204T041318070515Z"],
  ]) {
    const catalog = { generated_at: timestamp };
    assert.equal(clock.catalogPipelineTimestamp(catalog).value, normalized);
    assert.equal(clock.catalogAssetVersion(catalog), version);
  }
});

test("timestamp normalization leaves unsupported or missing release identities rejected", () => {
  assert.throws(() => clock.catalogAssetVersion({}), /no valid pipeline timestamp/);
  assert.throws(() => clock.catalogAssetVersion({ generated_at: "invalid" }), /no valid pipeline timestamp/);
  assert.throws(() => clock.catalogAssetVersion({ generated_at: "2026-12-03T14:13:18" }), /not canonical UTC/);
});
