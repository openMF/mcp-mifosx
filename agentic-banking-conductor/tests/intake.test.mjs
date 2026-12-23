// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The intake job against a stand-in LOS: the same outcomes as the OpenFn job
// (sandbox README, 4.3). The LOS records a lead and sets it aside in one call;
// its rules (duplicates, no way to contact, a lead sent again) and their locks
// are tested in the LOS's own tests (agentic-mifos-sandbox/los/tests).
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, beforeEach, test } from "node:test";

import { bearerClient } from "../src/http.mjs";
import { tasks } from "../src/jobs/intake.mjs";
import { conductorWorker, context } from "../src/worker.mjs";
import { stub } from "./stub.mjs";

const TOKEN = "intake-token";
const FIELDS = ["channel", "external_id", "full_name", "phone", "email", "national_id",
  "requested_amount", "currency", "term_months", "productive_use"];

let los;
let store;
let refuse; // a status the LOS answers every lead with, when set
let slowIntake; // ms the LOS waits, after recording a lead, before it answers

/** POST /opportunities/intake, as the LOS answers it (in one transaction there). */
function intake(body) {
  const same = body.external_id && store.find((o) => o.external_id === body.external_id);
  if (same) return { outcome: "already_received", opportunity: same, duplicate_of: null };
  const id = randomUUID();
  const opportunity = { id, stage: "new", reason_code: null, reason_note: null,
    ...Object.fromEntries(FIELDS.map((k) => [k, null])), ...body, external_id: body.external_id || `opp-${id.slice(0, 8)}` };
  const open = store.filter((o) => !["registered", "discarded"].includes(o.stage)).reverse(); // newest first
  store.push(opportunity);
  if (!body.phone && !body.email) {
    Object.assign(opportunity, { stage: "discarded", reason_code: "no_contact", reason_note: "No phone or email" });
    return { outcome: "discarded", opportunity, duplicate_of: null };
  }
  for (const on of ["national_id", "phone"]) {
    const match = body[on] && open.find((o) => o[on] === body[on]);
    if (match) {
      Object.assign(opportunity, { stage: "paused", reason_code: "possible_duplicate",
        reason_note: `Matches ${match.external_id} on ${on}` });
      return { outcome: "possible_duplicate", opportunity, duplicate_of: { external_id: match.external_id, on } };
    }
  }
  return { outcome: "created", opportunity, duplicate_of: null };
}

async function fakeLos({ method, path, headers, body }) {
  if (headers.authorization !== `Bearer ${TOKEN}`) return [401, { detail: "unauthorized" }];
  if (method === "POST" && path === "/opportunities/intake") {
    if (refuse) return [refuse, { detail: [{ loc: ["body", "phone"], msg: "not a phone number" }] }];
    const answer = intake(body);
    if (slowIntake) await new Promise((resolve) => setTimeout(resolve, slowIntake));
    return [200, answer];
  }
  return [404, { detail: "not found" }];
}

before(async () => {
  los = await stub(fakeLos);
});
after(() => los.close());
beforeEach(() => {
  store = [];
  refuse = null;
  slowIntake = 0;
  los.requests.length = 0;
});

const lines = [];
const run = (data) => tasks.intake_opportunity({ data }, { los: bearerClient(los.url, TOKEN), log: (...p) => lines.push(p.join(" ")) });

const LEAD = {
  channel: "web", external_id: "web-1", full_name: "Ana López", phone: "+525512345678",
  national_id: "LOPA800101MDFRRN09", requested_amount: 15000, currency: "MXN", term_months: 12,
  productive_use: "Stock for the shop",
};

test("a lead without a channel is invalid, and the LOS is not called", async () => {
  const { channel, ...rest } = LEAD;
  assert.deepEqual(await run(rest), { outcome: "invalid", errors: ["channel is required"] });
  assert.equal(los.requests.length, 0);
});

test("a complete lead starts in new, in one call to the LOS with the intake token", async () => {
  const result = await run(LEAD);
  assert.deepEqual(result, { opportunityId: store[0].id, externalId: "web-1", stage: "new", outcome: "complete", missing: [] });
  assert.deepEqual(los.requests.map((r) => `${r.method} ${r.path}`), ["POST /opportunities/intake"]);
  assert.equal(los.requests[0].headers.authorization, `Bearer ${TOKEN}`);
  assert.deepEqual(los.requests[0].body, LEAD);
  assert.match(lines.at(-1), /intake web-1 complete/);
});

test("an incomplete lead says what is missing; blank values count as missing, and are not sent", async () => {
  const result = await run({ ...LEAD, productive_use: "  ", term_months: null, extra: "dropped" });
  assert.equal(result.outcome, "incomplete");
  assert.deepEqual(result.missing, ["term_months", "productive_use"]);
  assert.deepEqual(Object.keys(los.requests[0].body).sort(), Object.keys(LEAD).filter((k) => !["productive_use", "term_months"].includes(k)).sort());
  assert.match(lines.at(-1), /intake web-1 incomplete: term_months, productive_use/);
});

test("the same external_id again is answered with the opportunity already recorded", async () => {
  const first = await run(LEAD);
  const again = await run(LEAD);
  assert.deepEqual([again.outcome, again.opportunityId, again.stage], ["already_received", first.opportunityId, "new"]);
  assert.equal(store.length, 1);
});

test("a lead with neither phone nor email: discarded, as the LOS recorded it", async () => {
  const { phone, ...rest } = LEAD;
  const result = await run(rest);
  assert.deepEqual([result.outcome, result.stage, result.duplicateOf], ["discarded", "discarded", undefined]);
});

test("the same person as an open opportunity: possible_duplicate, naming the match", async () => {
  await run(LEAD);
  const result = await run({ ...LEAD, external_id: "web-2", phone: "+525599999999" });
  assert.deepEqual([result.outcome, result.stage, result.duplicateOf], ["possible_duplicate", "paused", "web-1"]);
  assert.equal(store[1].reason_note, "Matches web-1 on national_id");
  const onPhone = await run({ ...LEAD, external_id: "web-3", national_id: "DIAR850505MDFZSS02" });
  assert.deepEqual([onPhone.outcome, onPhone.duplicateOf], ["possible_duplicate", "web-1"]);
});

test("a lead the LOS refuses (422) is invalid, with the LOS's errors, and nothing is recorded", async () => {
  refuse = 422;
  const result = await run(LEAD);
  assert.equal(result.outcome, "invalid");
  assert.deepEqual(result.errors, { detail: [{ loc: ["body", "phone"], msg: "not a phone number" }] });
  assert.equal(store.length, 0);
});

test("any other LOS error fails the task", async () => {
  refuse = 500;
  await assert.rejects(run(LEAD), { statusCode: 500, message: "POST /opportunities/intake answered 500" });
});

test("the LOS records a lead but answers after the task's deadline: the resend is already_received", async () => {
  // A lead with no way to contact it; the LOS records and discards it in one
  // transaction, then answers too late, so the first run fails
  slowIntake = 1500;
  const worker = conductorWorker("intake_opportunity", tasks.intake_opportunity,
    (signal) => context(["los"], { LOS_URL: los.url, LOS_TOKEN: TOKEN }, signal), { timeoutSeconds: 0.5 });
  const task = (data) => ({ taskId: "t", workflowInstanceId: "wf", inputData: { state: { data } } });
  const first = await worker.execute(task({ channel: "web", external_id: "web-r7" }));
  assert.equal(first.status, "FAILED");
  assert.equal(first.reasonForIncompletion, "intake_opportunity ran past its time limit of 0.5 s");
  await new Promise((resolve) => setTimeout(resolve, 1200)); // the LOS finishes its slow answer
  assert.deepEqual([store.length, store[0].stage], [1, "discarded"], "recorded and set aside, never left in new");

  slowIntake = 0;
  const resend = await worker.execute(task({ channel: "web", external_id: "web-r7" }));
  assert.equal(resend.status, "COMPLETED");
  assert.deepEqual([resend.outputData.outcome, resend.outputData.stage], ["already_received", "discarded"]);
  assert.equal(store.length, 1, "the resend did not record it again");
});
