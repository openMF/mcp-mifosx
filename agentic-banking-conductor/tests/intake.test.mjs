// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The intake job's rules against a stand-in LOS: the same outcomes as the
// OpenFn job (sandbox README, 4.3).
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
let refuse; // a status the LOS answers every create with, when set
let slowCreate; // ms the LOS waits, after recording a create, before it answers
let tick = 0;
// Each record a second after the one before, as the LOS's created_at
const clock = () => new Date(Date.UTC(2026, 10, 29) + ++tick * 1000).toISOString();

/** A record already in the LOS, as a first request (or an officer) left it. */
function seed(fields) {
  const id = randomUUID();
  const opportunity = { id, stage: "new", ...Object.fromEntries(FIELDS.map((k) => [k, null])),
    channel: "web", external_id: `opp-${id.slice(0, 8)}`, created_at: clock(), ...fields };
  store.push(opportunity);
  return opportunity;
}

async function fakeLos({ method, path, query, headers, body }) {
  if (headers.authorization !== `Bearer ${TOKEN}`) return [401, { detail: "unauthorized" }];
  if (method === "GET" && path === "/opportunities") {
    // Newest first, as the LOS answers
    const found = store.filter((o) => ["external_id", "national_id", "phone"].every((k) => !query[k] || o[k] === query[k]))
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    return [200, { opportunities: found }];
  }
  if (method === "POST" && path === "/opportunities") {
    if (refuse) return [refuse, { detail: [{ loc: ["body", "phone"], msg: "not a phone number" }] }];
    const opportunity = seed({ ...body, external_id: body.external_id || undefined });
    if (!body.external_id) opportunity.external_id = `opp-${opportunity.id.slice(0, 8)}`;
    if (slowCreate) await new Promise((resolve) => setTimeout(resolve, slowCreate));
    return [201, opportunity];
  }
  const move = /^\/opportunities\/([^/]+)\/stage$/.exec(path);
  if (method === "POST" && move) {
    const opportunity = store.find((o) => o.id === move[1]);
    Object.assign(opportunity, { stage: body.stage, reason_code: body.reason_code, reason_note: body.reason_note });
    return [200, opportunity];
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
  slowCreate = 0;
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

test("a complete lead starts in new, and the LOS is called with the intake token", async () => {
  const result = await run(LEAD);
  assert.equal(result.outcome, "complete");
  assert.equal(result.stage, "new");
  assert.deepEqual(result.missing, []);
  assert.equal(result.externalId, "web-1");
  assert.ok(los.requests.every((r) => r.headers.authorization === `Bearer ${TOKEN}`));
  assert.match(lines.at(-1), /intake web-1 complete/);
});

test("an incomplete lead says what is missing; blank values count as missing", async () => {
  const result = await run({ ...LEAD, productive_use: "  ", term_months: null });
  assert.equal(result.outcome, "incomplete");
  assert.deepEqual(result.missing, ["term_months", "productive_use"]);
  assert.equal(store[0].productive_use, null, "a blank value is not sent to the LOS");
});

test("the same external_id again is answered with the opportunity already recorded", async () => {
  const first = await run(LEAD);
  const again = await run(LEAD);
  assert.equal(again.outcome, "already_received");
  assert.equal(again.opportunityId, first.opportunityId);
  assert.equal(store.length, 1);
});

test("a lead with neither phone nor email is recorded as discarded, no_contact", async () => {
  const { phone, ...rest } = LEAD;
  const result = await run(rest);
  assert.equal(result.outcome, "discarded");
  assert.equal(result.stage, "discarded");
  assert.equal(store[0].reason_code, "no_contact");
});

test("the CURP of an open opportunity: paused, possible_duplicate, naming the match", async () => {
  await run(LEAD);
  const result = await run({ ...LEAD, external_id: "web-2", phone: "+525599999999" });
  assert.equal(result.outcome, "possible_duplicate");
  assert.equal(result.stage, "paused");
  assert.equal(result.duplicateOf, "web-1");
  assert.equal(store[1].reason_code, "possible_duplicate");
  assert.equal(store[1].reason_note, "Matches web-1 on national_id");
});

test("the phone of an open opportunity: possible_duplicate on phone", async () => {
  await run(LEAD);
  const result = await run({ ...LEAD, external_id: "web-2", national_id: "DIAR850505MDFZSS02" });
  assert.equal(result.outcome, "possible_duplicate");
  assert.equal(store[1].reason_note, "Matches web-1 on phone");
});

test("a match that is registered or discarded is no duplicate", async () => {
  await run(LEAD);
  store[0].stage = "registered";
  const result = await run({ ...LEAD, external_id: "web-2" });
  assert.equal(result.outcome, "complete");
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
  await assert.rejects(run(LEAD), { statusCode: 500, message: "POST /opportunities answered 500" });
});

// A resent lead whose first request created the opportunity but stopped before
// setting it aside (F24): the resend finishes that move, as the first request would have.

test("a resent lead still in new with no phone or email: discarded now, and the reply says resumed", async () => {
  const left = seed({ external_id: "web-r1" }); // created, never discarded
  const result = await run({ channel: "web", external_id: "web-r1" });
  assert.equal(result.outcome, "discarded");
  assert.equal(result.resumed, true);
  assert.equal(result.opportunityId, left.id);
  assert.deepEqual([left.stage, left.reason_code, left.reason_note], ["discarded", "no_contact", "No phone or email"]);
  assert.equal(store.length, 1, "nothing created again");
});

test("a resent lead still in new, with an earlier open match: paused now, naming the match", async () => {
  const earlier = seed({ external_id: "web-a", national_id: LEAD.national_id, phone: "+525500000001" });
  const left = seed({ ...LEAD, external_id: "web-r2", phone: "+525500000002" }); // created after, never paused
  const result = await run({ ...LEAD, external_id: "web-r2", phone: "+525500000002" });
  assert.deepEqual([result.outcome, result.duplicateOf, result.resumed], ["possible_duplicate", "web-a", true]);
  assert.deepEqual([left.stage, left.reason_code, left.reason_note],
    ["paused", "possible_duplicate", "Matches web-a on national_id"]);
  assert.equal(earlier.stage, "new", "the earlier one is left alone");
  assert.equal(store.length, 2);
});

test("a match on the phone counts too, when the CURP has none", async () => {
  seed({ external_id: "web-a", phone: "+525500000003" });
  const left = seed({ external_id: "web-r3", phone: "+525500000003" });
  const result = await run({ channel: "web", external_id: "web-r3", phone: "+525500000003" });
  assert.deepEqual([result.outcome, result.duplicateOf], ["possible_duplicate", "web-a"]);
  assert.equal(left.reason_note, "Matches web-a on phone");
});

test("an earlier match created in the same millisecond still counts: compared in microseconds", async () => {
  seed({ external_id: "web-a", national_id: LEAD.national_id, created_at: "2026-11-29T13:53:59.640341Z" });
  const left = seed({ ...LEAD, external_id: "web-r8", created_at: "2026-11-29T13:53:59.640342Z" });
  const result = await run({ ...LEAD, external_id: "web-r8" });
  assert.deepEqual([result.outcome, result.duplicateOf, result.resumed], ["possible_duplicate", "web-a", true]);
  assert.equal(left.stage, "paused");
});

test("a match created after the resent lead does not count: already_received, nothing moves", async () => {
  const left = seed({ ...LEAD, external_id: "web-r4" });
  seed({ external_id: "web-b", national_id: LEAD.national_id }); // came later, and was itself the duplicate
  const result = await run({ ...LEAD, external_id: "web-r4" });
  assert.equal(result.outcome, "already_received");
  assert.equal(result.resumed, undefined);
  assert.equal(left.stage, "new");
  assert.ok(!los.requests.some((r) => r.path.endsWith("/stage")), "no move");
});

test("a resent lead that is no longer new (moved by an officer) is only already_received", async () => {
  const left = seed({ external_id: "web-r5", stage: "contacting" }); // no contact, but someone moved it on
  const result = await run({ channel: "web", external_id: "web-r5" });
  assert.equal(result.outcome, "already_received");
  assert.equal(left.stage, "contacting");
  assert.ok(!los.requests.some((r) => r.path.endsWith("/stage")), "no move");
});

test("an earlier match that is registered or discarded does not count on a resend either", async () => {
  seed({ external_id: "web-a", national_id: LEAD.national_id, stage: "registered" });
  const left = seed({ ...LEAD, external_id: "web-r6" });
  const result = await run({ ...LEAD, external_id: "web-r6" });
  assert.equal(result.outcome, "already_received");
  assert.equal(left.stage, "new");
});

test("the LOS records a create but answers after the task's deadline: the resend finishes the move", async () => {
  // A lead with no way to contact it; the LOS keeps the create, then answers
  // too late, so the first run fails with the opportunity left in new
  slowCreate = 1500;
  const worker = conductorWorker("intake_opportunity", tasks.intake_opportunity,
    (signal) => context(["los"], { LOS_URL: los.url, LOS_TOKEN: TOKEN }, signal), { timeoutSeconds: 0.5 });
  const task = (data) => ({ taskId: "t", workflowInstanceId: "wf", inputData: { state: { data } } });
  const first = await worker.execute(task({ channel: "web", external_id: "web-r7" }));
  assert.equal(first.status, "FAILED");
  assert.equal(first.reasonForIncompletion, "intake_opportunity ran past its time limit of 0.5 s");
  await new Promise((resolve) => setTimeout(resolve, 1200)); // the LOS finishes its slow answer
  assert.equal(store.length, 1);
  assert.equal(store[0].stage, "new", "created, never discarded");

  slowCreate = 0;
  const resend = await worker.execute(task({ channel: "web", external_id: "web-r7" }));
  assert.equal(resend.status, "COMPLETED");
  assert.deepEqual([resend.outputData.outcome, resend.outputData.resumed], ["discarded", true]);
  assert.deepEqual([store[0].stage, store[0].reason_code], ["discarded", "no_contact"]);
  assert.equal(store.length, 1, "the resend did not create it again");
});
