#!/usr/bin/env node
// Exercise the shipped catalog assignment and acceptance path without network or providers.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import vm from "node:vm";

export const STARTUP_PATHS = Object.freeze([
  "assets/app-config.js",
  "assets/catalog-loader.js",
  "data/catalog-metadata.js",
  "data/opportunities.js",
]);
const DEFAULT_ROOT = fileURLToPath(new URL("../", import.meta.url));
const TIMEOUT_MS = 10_000;

export function createCatalogStartupHarness(sources) {
  for (const name of STARTUP_PATHS) assert.equal(typeof sources[name], "string", `Missing startup asset: ${name}`);
  const location = new URL("https://mporosoff.github.io/grants-scraper/match_explorer.html");
  const timers = new Set();
  const initialized = [];
  const requests = [];
  const scriptErrors = [];
  let context;
  function clearTimer(timer) { clearTimeout(timer); timers.delete(timer); }
  function timer(callback, milliseconds) {
    const handle = setTimeout(() => { timers.delete(handle); callback(); }, Math.min(milliseconds, TIMEOUT_MS));
    timers.add(handle);
    return handle;
  }
  const document = {
    readyState: "loading", hidden: false, currentScript: null,
    scripts: [{ src: new URL("./data/catalog-metadata.js", location).href }],
    addEventListener() {}, querySelectorAll: () => [],
    createElement(tag) {
      const events = new Map();
      return {
        tagName: tag, dataset: {},
        addEventListener: (name, callback) => events.set(name, callback),
        removeEventListener(name, callback) { if (events.get(name) === callback) events.delete(name); },
        remove() {}, emit: name => events.get(name)?.(),
      };
    },
    head: { append(script) {
      requests.push(script.src);
      queueMicrotask(() => {
        try {
          const url = new URL(script.src, location);
          assert.equal(url.origin, location.origin, "Startup requested another origin");
          assert.equal(url.pathname, "/grants-scraper/data/opportunities.js", "Startup requested an unexpected asset");
          document.currentScript = script;
          vm.runInContext(sources["data/opportunities.js"], context, {
            filename: "data/opportunities.js", timeout: TIMEOUT_MS,
          });
          document.currentScript = null;
          script.emit("load");
        } catch (error) {
          document.currentScript = null;
          scriptErrors.push(error);
          script.emit("error");
        }
      });
    } },
  };
  context = vm.createContext({
    URL, URLSearchParams, document, location, navigator: {},
    setTimeout: timer, clearTimeout: clearTimer,
    performance: { getEntriesByName: () => [], mark() {} },
  });
  try {
    for (const name of ["assets/app-config.js", "data/catalog-metadata.js", "assets/catalog-loader.js"]) {
      vm.runInContext(sources[name], context, { filename: name, timeout: TIMEOUT_MS });
    }
    assert.equal(typeof context.FUNDING_CATALOG_LOADER?.ensureCatalogReady, "function", "Catalog loader API is missing");
    context.FUNDING_CATALOG_LOADER.configure({ initialize: (catalog, metadata) => initialized.push({ catalog, metadata }) });
  } catch (error) {
    for (const handle of timers) clearTimer(handle);
    throw error;
  }
  return {
    context, loader: context.FUNDING_CATALOG_LOADER, initialized, requests, timers, scriptErrors,
    close() { for (const handle of timers) clearTimer(handle); },
  };
}

export async function verifyCatalogStartup({ root = DEFAULT_ROOT, sources = null } = {}) {
  const inputs = sources || Object.fromEntries(await Promise.all(STARTUP_PATHS.map(async name => [
    name, await readFile(path.join(root, name), "utf8"),
  ])));
  const harness = createCatalogStartupHarness(inputs);
  let deadline;
  try {
    const catalog = await Promise.race([
      vm.runInContext("FUNDING_CATALOG_LOADER.ensureCatalogReady()", harness.context, { timeout: TIMEOUT_MS }),
      new Promise((_, reject) => { deadline = setTimeout(() => reject(new Error("Catalog startup verifier timed out")), TIMEOUT_MS); }),
    ]);
    const snapshot = harness.loader.getSnapshot();
    assert.equal(snapshot.state, "ready", "Catalog did not reach ready");
    assert.equal(snapshot.executions, 1);
    assert.equal(snapshot.initializations, 1);
    assert.equal(snapshot.quarantinedCatalogAssignments, 0);
    assert.equal(harness.initialized.length, 1);
    assert.equal(harness.requests.length, 1);
    assert.equal(harness.timers.size, 0, "Catalog left an active timeout");
    assert.strictEqual(harness.context.GRANT_CATALOG, catalog);
    assert.strictEqual(await harness.loader.ensureCatalogReady(), catalog);
    const metadata = harness.context.GRANT_CATALOG_METADATA;
    return {
      schema_version: 1, verified: true,
      input_hashes: Object.fromEntries(STARTUP_PATHS.map(name => [name, createHash("sha256").update(inputs[name]).digest("hex")])),
      record_count: catalog.record_count, generated_at: catalog.generated_at,
      pipeline_generated_at: metadata.pipeline_generated_at,
      asset_version: metadata.asset_version, release_identity: metadata.release_identity,
      loader: { state: snapshot.state, executions: snapshot.executions, initializations: snapshot.initializations },
    };
  } finally {
    clearTimeout(deadline);
    harness.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const args = process.argv.slice(2);
    assert.ok(args.length === 0 || (args.length === 2 && args[0] === "--root"), "Usage: verify_catalog_startup.mjs [--root DIRECTORY]");
    process.stdout.write(`${JSON.stringify(await verifyCatalogStartup({ root: args[1] || DEFAULT_ROOT }))}\n`);
  } catch (error) {
    process.stderr.write(`${String(error?.message || error).replace(/\s+/g, " ").slice(0, 300)}\n`);
    process.exitCode = 1;
  }
}
