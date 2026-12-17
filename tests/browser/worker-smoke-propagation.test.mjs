import assert from "node:assert/strict";
import test from "node:test";
import { requireCurrentRerank, waitForHealth } from "../../tools/smoke_search_worker.mjs";

const worker = new URL("https://worker.example/");
const generation = { corpus_sha256: "a".repeat(64), model_space_fingerprint: "b".repeat(64) };
const healthy = { status: 200, body: { ...generation, service: "available",
  budget_state: "available", previous_corpus_supported: true } };

test("smoke waits for the matching edge after a prior handshake succeeded elsewhere", async () => {
  const calls = [], waits = [];
  await waitForHealth(worker, generation, {
    request: async url => {
      calls.push(url.pathname);
      return calls.length === 1 ? { ...healthy, body: { ...healthy.body, corpus_sha256: "c".repeat(64) } } : healthy;
    },
    sleep: async ms => waits.push(ms),
  });
  assert.deepEqual(calls, ["/health", "/health"]);
  assert.deepEqual(waits, [5000]);
});

test("transport and non-JSON edge failures receive bounded health retries", async () => {
  let calls = 0;
  await waitForHealth(worker, generation, {
    request: async () => {
      calls += 1;
      if (calls === 1) throw new TypeError("private response text");
      return calls === 2 ? { status: 503, content_type: "text/html", body: {} } : healthy;
    }, sleep: async () => {},
  });
  assert.equal(calls, 3);
});

test("persistent mismatch or denial terminates without provider dispatch or raw bodies", async () => {
  for (const response of [
    { ...healthy, body: { ...healthy.body, previous_corpus_supported: false } },
    { status: 403, content_type: "application/json", body: { private: "do not persist" } },
  ]) {
    let calls = 0, waits = 0;
    await assert.rejects(waitForHealth(worker, generation, {
      request: async url => { assert.equal(url.pathname, "/health"); calls += 1; return response; },
      sleep: async () => { waits += 1; },
    }), error => {
      assert.match(error.message, /"attempt":12/);
      assert.match(error.message, /"mismatch":/);
      assert.doesNotMatch(error.message, /do not persist/);
      return true;
    });
    assert.equal(calls, 12);
    assert.equal(waits, 11);
  }
});

const rejectedByPriorWorker = { status: 400, content_type: "application/json; charset=utf-8",
  body: { error: { code: "invalid_candidates" } } };

test("current rerank can outlast propagation after candidate health passes on another edge", async () => {
  const waits = [];
  const accepted = { status: 200, body: { rankings: [{ index: 0 }] } };
  const replies = [rejectedByPriorWorker, accepted];
  const result = await requireCurrentRerank(async () => replies.shift(), {
    sleep: async ms => waits.push(ms),
  });
  assert.deepEqual(result, { ...accepted, pre_provider_retries: 1 });
  assert.equal(replies.length, 0);
  assert.deepEqual(waits, [5000]);
});

test("persistent pre-provider rejections fail after the bounded wait", async () => {
  let calls = 0;
  const waits = [];
  await assert.rejects(requireCurrentRerank(async () => {
    calls += 1;
    return rejectedByPriorWorker;
  }, { sleep: async ms => waits.push(ms) }), /invalid_candidates after 3 attempts/);
  assert.equal(calls, 3);
  assert.deepEqual(waits, [5000, 5000]);
});

test("current rerank does not repeat ambiguous or other failed requests", async () => {
  const ambiguous = [
    () => { throw new TypeError("transport interrupted"); },
    () => ({ status: 200, body: { rankings: [] } }),
    () => ({ status: 400, content_type: "text/html", body: rejectedByPriorWorker.body }),
    () => ({ status: 400, content_type: "application/json", body: { error: { code: "invalid_json" } } }),
    () => ({ status: 403, content_type: "application/json", body: rejectedByPriorWorker.body }),
    () => ({ status: 503, content_type: "application/json", body: rejectedByPriorWorker.body }),
  ];
  for (const reply of ambiguous) {
    let calls = 0;
    await assert.rejects(requireCurrentRerank(async () => {
      calls += 1;
      return reply();
    }, { sleep: async () => assert.fail("Unexpected retry") }), /failed with HTTP|transport interrupted/);
    assert.equal(calls, 1);
  }
});
