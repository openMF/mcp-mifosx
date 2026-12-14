// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The registration tasks against a stand-in LOS and Fineract, run in order as
// Conductor runs them: the same decisions as the OpenFn jobs (sandbox README,
// 3.3), and the CURP image kept out of every task's output.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";

import { bearerClient, fineractClient } from "../src/http.mjs";
import { tasks } from "../src/jobs/registration.mjs";
import { FINERACT_USER, LOS_TOKEN, fakeFineract, fakeLos, product } from "./fakes.mjs";

let los;
let fineract;

before(async () => {
  los = await fakeLos();
  fineract = await fakeFineract();
});
after(async () => {
  await los.close();
  await fineract.close();
});
beforeEach(() => {
  los.state.opportunities.length = 0;
  los.state.registrations.length = 0;
  los.state.claims.length = 0;
  los.state.releases.length = 0;
  los.state.keeps.length = 0;
  los.state.pendings.length = 0;
  los.state.fail.clear();
  los.requests.length = 0;
  Object.assign(fineract.state, { products: [product()], clients: [], loans: [], documents: {}, notes: {}, uploads: [] });
  fineract.requests.length = 0;
});

/** The three tasks in order, each given the state the one before returned; every task's output is kept. */
async function run(input) {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  let state = { data: input };
  const outputs = [];
  for (const task of Object.values(tasks)) {
    state = await task(state, ctx);
    outputs.push(state);
  }
  return { result: state, outputs };
}
/** A qualified opportunity whose newest CURP document the identity check found valid. */
function qualified(fields = {}, document = {}) {
  const o = los.add({ stage: "qualified", ...fields });
  return { o, document: los.addCheckedDocument(o, document) };
}
const created = () => fineract.requests.filter((r) => r.method === "POST");

test("registered: client, identity document, loan application and note in Fineract, then the ids in the LOS", async () => {
  const image = Buffer.from("\x89PNG the applicant's CURP constancia");
  const { o, document } = qualified({}, { image });
  const { result, outputs } = await run({ opportunity_id: o.id });
  const [client] = fineract.state.clients;
  const [loan] = fineract.state.loans;
  assert.deepEqual(result, { decision: "registered", opportunityId: o.id, externalId: o.external_id, stage: "registered",
    clientId: client.id, loanId: loan.id, reasons: [] });
  // The client: the CURP as external ID, the name split the Mexican way
  assert.deepEqual([client.externalId, client.firstname, client.lastname, client.mobileNo],
    [o.national_id, "María José", "López García", o.phone]);
  // The image the identity check found valid, attached once, named by the LOS document
  const [upload] = fineract.state.uploads;
  assert.ok(upload.raw.includes(image), "the image's bytes reach Fineract");
  assert.match(upload.contentType, /^multipart\/form-data; boundary=/);
  assert.equal(upload.description, `Identity document checked valid on 2026-11-21; LOS document ${document.id}`);
  // The loan application, never approved, and the note for Credit
  assert.deepEqual([loan.externalId, loan.principal, loan.numberOfRepayments, loan.request.productId],
    [o.external_id, 5000, 12, 7]);
  assert.ok(!fineract.requests.some((r) => /approve/.test(JSON.stringify(r.query))), "never approved");
  const [note] = fineract.state.notes[loan.id];
  assert.ok(note.note.startsWith(`Registered from the LOS: opportunity ${o.external_id} (channel web)`));
  assert.ok(note.note.includes(`Identity document: attached to the client (LOS document ${document.id})`));
  // The LOS: the ids, with the fields the application was made from
  assert.deepEqual(los.state.registrations[0].compared,
    { national_id: o.national_id, full_name: o.full_name, requested_amount: "5000.00", currency: "USD", term_months: 12 });
  // The image never leaves the task that uploads it: Conductor keeps every task's output
  const base64 = image.toString("base64");
  for (const output of outputs) assert.ok(!JSON.stringify(output).includes(base64), "no image in a task's output");
  assert.deepEqual(Object.keys(outputs[0].document).sort(), ["checkedOn", "contentType", "curp", "id"]);
  // The claim comes first, before the opportunity is read; recording the registration ends it
  assert.deepEqual([los.requests[0].method, los.requests[0].path], ["POST", `/opportunities/${o.id}/registration/claim`]);
  assert.equal(outputs[0].claimId, los.state.claims[0].claimId);
  assert.deepEqual([o.registration_claimed_until, los.state.claims.filter((c) => c.live), los.state.releases], [null, [], []]);
});

test("not_qualified, identity_not_checked, invalid: nothing is created in Fineract", async () => {
  const early = los.add({ stage: "pre_approved" });
  assert.equal((await run({ opportunity_id: early.id })).result.decision, "not_qualified");

  const unchecked = los.add({ stage: "qualified" });
  let { result } = await run({ opportunity_id: unchecked.id });
  assert.deepEqual([result.decision, result.reasons[0].detail], ["identity_not_checked", "no CURP document"]);

  const retake = qualified({}, { result: "request_document" }).o;
  ({ result } = await run({ opportunity_id: retake.id }));
  assert.equal(result.reasons[0].detail, "the newest CURP document is request_document");

  const edited = qualified({}, { curp: "OTHE800101MDFRRN01" }).o;
  ({ result } = await run({ opportunity_id: edited.id }));
  assert.equal(result.reasons[0].detail, "the CURP changed since the document was checked");

  // The LOS keeps the document valid when the name is edited after the check
  const renamed = qualified().o;
  renamed.full_name = "Ana Ruiz Pérez";
  ({ result } = await run({ opportunity_id: renamed.id }));
  assert.deepEqual([result.decision, result.reasons],
    ["identity_not_checked", [{ code: "identity_not_checked", detail: "the name changed since the document was checked" }]]);

  const incomplete = qualified({ term_months: null }).o;
  ({ result } = await run({ opportunity_id: incomplete.id }));
  assert.deepEqual([result.decision, result.reasons], ["invalid", [{ code: "missing", detail: "term_months is missing" }]]);

  const pesos = qualified({ currency: "MXN" }).o;
  ({ result } = await run({ opportunity_id: pesos.id }));
  assert.deepEqual([result.decision, result.reasons[0].code], ["invalid", "currency_not_offered"]);

  assert.equal(created().length, 0);
  assert.equal(los.state.registrations.length, 0);
  // The one not qualified is never claimed; every other claim is released, with the decision as its reason
  assert.ok(!los.state.claims.some((c) => c.id === early.id));
  assert.deepEqual(los.state.releases.map((r) => [r.claimId, r.reasonCode]),
    los.state.claims.map((c, i) => [c.claimId, ["identity_not_checked", "identity_not_checked", "identity_not_checked",
      "identity_not_checked", "invalid", "invalid"][i]]));
  assert.ok(!los.state.claims.some((c) => c.live), "no claim left");
});

test("a claim the LOS refuses (the officer moved it a moment before): not_qualified, nothing read or written", async () => {
  const moved = los.add({ stage: "discarded" });
  const { result } = await run({ opportunity_id: moved.id });
  assert.deepEqual([result.decision, result.stage, result.reasons], ["not_qualified", "discarded", []]);
  assert.deepEqual(los.requests.map((r) => `${r.method} ${r.path}`),
    [`POST /opportunities/${moved.id}/registration/claim`, `GET /opportunities/${moved.id}`]);
  assert.equal(fineract.requests.length, 0);
});

test("a claim the LOS refuses while another run registers it: in_progress, nothing read or written", async () => {
  const { o } = qualified();
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  const first = await tasks.registration_read_and_check({ data: { opportunity_id: o.id } }, ctx);
  los.requests.length = 0;
  const { result } = await run({ opportunity_id: o.id });
  assert.deepEqual(result, { decision: "in_progress", opportunityId: o.id, externalId: o.external_id, stage: "qualified",
    reasons: [{ code: "in_progress", detail: "another registration of this opportunity is under way, until 17:00:00 UTC or until it finishes" }] });
  assert.deepEqual(los.requests.map((r) => `${r.method} ${r.path}`),
    [`POST /opportunities/${o.id}/registration/claim`, `GET /opportunities/${o.id}`]);
  assert.equal(fineract.requests.length, 0);
  // The first run's claim is untouched, and it registers
  assert.deepEqual([los.state.releases, los.state.keeps], [[], []]);
  const written = await tasks.registration_register_in_fineract(first, ctx);
  assert.equal((await tasks.registration_record_registration(written, ctx)).decision, "registered");
});

test("registration asked twice at once: one run registers, the other answers in_progress", async () => {
  const { o } = qualified();
  const results = (await Promise.all([run({ opportunity_id: o.id }), run({ opportunity_id: o.id })])).map((r) => r.result.decision);
  assert.deepEqual(results.sort(), ["in_progress", "registered"]);
  assert.deepEqual([fineract.state.clients.length, fineract.state.uploads.length, fineract.state.loans.length],
    [1, 1, 1]);
  assert.equal(o.stage, "registered");
});

test("a run that stops in Fineract, or fails there, releases its claim", async () => {
  // needs_review: a client with this CURP under another name
  const { o } = qualified();
  fineract.state.clients.push({ id: 9, accountNo: "C9", externalId: o.national_id, firstname: "Ana", lastname: "Ruiz",
    displayName: "Ana Ruiz", status: { code: "clientStatusType.active", value: "Active" } });
  const { result } = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "needs_review");
  assert.deepEqual(los.state.releases.map((r) => r.reasonCode), ["needs_review"]);

  // An error: Fineract answers what it should not; the claim is released, then the task fails
  const failing = qualified().o;
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(los.url, FINERACT_USER), log: () => {} };
  const checked = await tasks.registration_read_and_check({ data: { opportunity_id: failing.id } }, ctx);
  await assert.rejects(tasks.registration_register_in_fineract(checked, ctx));
  assert.deepEqual(los.state.releases.at(-1), { id: failing.id, claimId: checked.claimId, reasonCode: "error" });
  assert.equal(failing.registration_claimed_until, null);
  assert.deepEqual(los.state.keeps, [], "no loan could exist: released, not kept");
  assert.deepEqual(los.state.pendings, [], "never pending before the loan application");
});

test("a run marks its claim pending once, just before the loan application", async () => {
  const { o } = qualified();
  const { result } = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "registered");
  const [claimed] = los.state.claims;
  assert.deepEqual(los.state.pendings, [{ id: o.id, claimId: claimed.claimId }]);
  const at = (requests, method, pattern) => requests.find((r) => r.method === method && pattern.test(r.path)).at;
  const pending = at(los.requests, "POST", /\/pending$/);
  assert.ok(at(fineract.requests, "POST", /^\/fineract-provider\/api\/v1\/clients$/) < pending, "after the client");
  assert.ok(pending < at(fineract.requests, "POST", /^\/fineract-provider\/api\/v1\/loans$/), "before the loan application");
  // Recording the registration ends the hold
  assert.equal(o.registration_pending, false);
});

test("a pending mark the LOS refuses or does not answer: no loan application, the claim is released, the task fails", async () => {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  // Refused: the run's claim ended (it expired while the run wrote the client)
  const ended = qualified().o;
  let checked = await tasks.registration_read_and_check({ data: { opportunity_id: ended.id } }, ctx);
  for (const c of los.state.claims) c.live = false;
  await assert.rejects(tasks.registration_register_in_fineract(checked, ctx),
    /^Error: the LOS refused the loan application: this registration's claim has ended, so it may not write to Fineract/);
  assert.deepEqual(los.state.releases.at(-1), { id: ended.id, claimId: checked.claimId, reasonCode: "error" });

  // No answer
  const failing = qualified().o;
  checked = await tasks.registration_read_and_check({ data: { opportunity_id: failing.id } }, ctx);
  los.state.fail.add(`POST /opportunities/${failing.id}/registration/claim/${checked.claimId}/pending`);
  await assert.rejects(tasks.registration_register_in_fineract(checked, ctx), /answered 500/);
  assert.deepEqual(los.state.releases.at(-1), { id: failing.id, claimId: checked.claimId, reasonCode: "error" });

  assert.equal(fineract.state.loans.length, 0, "no loan application");
  assert.deepEqual([los.state.keeps, los.state.pendings], [[], []]);
  assert.deepEqual([ended.registration_pending, failing.registration_pending], [false, false]);
});

test("a returning applicant's client is reused, and activated if pending", async () => {
  const { o } = qualified();
  fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: o.national_id, displayName: "María José López García",
    status: { code: "clientStatusType.pending", value: "Pending" } });
  const { result } = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.clientId], ["registered", 1]);
  assert.equal(fineract.state.clients[0].status.code, "clientStatusType.active");
  assert.equal(fineract.state.clients.length, 1, "no second client");
});

test("a returning applicant's name, written differently, is the same as the identity check compares names", async () => {
  // Case and accents, the order of the words, a second surname left out
  for (const displayName of ["MARIA JOSE LOPEZ GARCIA", "López García María José", "María José López"]) {
    Object.assign(fineract.state, { clients: [], loans: [] });
    const { o } = qualified();
    fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: o.national_id, displayName,
      status: { code: "clientStatusType.active", value: "Active" } });
    const { result } = await run({ opportunity_id: o.id });
    assert.deepEqual([result.decision, result.clientId], ["registered", 1], displayName);
  }
  // Without a displayName, the name's parts
  Object.assign(fineract.state, { clients: [], loans: [] });
  const { o } = qualified();
  fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: o.national_id, firstname: "María", middlename: "José",
    lastname: "López García", status: { code: "clientStatusType.active", value: "Active" } });
  assert.equal((await run({ opportunity_id: o.id })).result.decision, "registered");
  // An edit of the LOS name that the identity check would still find the same
  Object.assign(fineract.state, { clients: [], loans: [] });
  const shortened = qualified().o;
  shortened.full_name = "maria jose lopez";
  assert.equal((await run({ opportunity_id: shortened.id })).result.decision, "registered");
});

test("needs_review: a client with this CURP under another name, and nothing is written", async () => {
  for (const displayName of ["María José Lopes García", "Ana Ruiz Pérez", "María"]) {
    Object.assign(fineract.state, { clients: [], loans: [] });
    fineract.requests.length = 0;
    const { o } = qualified();
    fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: o.national_id, displayName,
      status: { code: "clientStatusType.pending", value: "Pending" } });
    const { result } = await run({ opportunity_id: o.id });
    assert.deepEqual([result.decision, result.reasons], ["needs_review",
      [{ code: "client_name_mismatch", detail: "client C1 with this CURP has another name in Fineract" }]], displayName);
    assert.equal(created().length, 0, "nothing written, not even the pending client's activation");
    assert.equal(fineract.state.clients[0].status.code, "clientStatusType.pending");
  }
  assert.equal(los.state.registrations.length, 0);
});

test("needs_review: a closed client, a loan that differs, or a mobile number another client has", async () => {
  const closed = qualified().o;
  fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: closed.national_id,
    status: { code: "clientStatusType.closed", value: "Closed" } });
  let { result } = await run({ opportunity_id: closed.id });
  assert.deepEqual([result.decision, result.reasons[0].code, result.reasons[0].detail],
    ["needs_review", "client_not_active", "client C1 with this CURP is closed"]);

  Object.assign(fineract.state, { clients: [], loans: [] });
  const conflict = qualified().o;
  fineract.state.loans.push({ id: 9, accountNo: "L9", clientId: 999, externalId: conflict.external_id, principal: 7000,
    numberOfRepayments: 12, status: { value: "Submitted and pending approval", pendingApproval: true } });
  ({ result } = await run({ opportunity_id: conflict.id }));
  assert.deepEqual([result.decision, result.reasons[0].code], ["needs_review", "loan_conflict"]);
  // Another client's loan is found before anything is written: no client or document is left behind
  assert.equal(created().length, 0, "nothing written for another client's loan");

  // The client found by CURP, pending, and a loan with the opportunity's external ID that is another client's
  Object.assign(fineract.state, { clients: [], loans: [] });
  const pending = qualified().o;
  fineract.state.clients.push({ id: 2, accountNo: "C2", externalId: pending.national_id, displayName: pending.full_name,
    status: { code: "clientStatusType.pending", value: "Pending" } });
  fineract.state.loans.push({ id: 10, accountNo: "L10", clientId: 999, externalId: pending.external_id, principal: 5000,
    numberOfRepayments: 12, status: { value: "Submitted and pending approval", pendingApproval: true } });
  ({ result } = await run({ opportunity_id: pending.id }));
  assert.deepEqual([result.decision, result.reasons[0].code], ["needs_review", "loan_conflict"]);
  assert.equal(fineract.state.clients[0].status.code, "clientStatusType.pending", "the client is not activated");
  assert.equal(created().length, 0, "nothing written");

  Object.assign(fineract.state, { clients: [], loans: [] });
  fineract.state.clients.push({ id: 5, accountNo: "C5", externalId: "SOMEONEELSE", mobileNo: "+525599990000",
    status: { code: "clientStatusType.active", value: "Active" } });
  const shared = qualified({ phone: "+525599990000" }).o;
  ({ result } = await run({ opportunity_id: shared.id }));
  assert.deepEqual([result.decision, result.reasons[0].code], ["needs_review", "phone_in_use"]);
  assert.equal(result.reasons[0].detail,
    "mobile number +525599990000 already belongs to Fineract client 5 (account C5); Fineract allows one client per mobile number");
  assert.equal(fineract.state.clients.length, 1, "nothing created");
  assert.equal(los.state.registrations.length, 0);
  assert.deepEqual(los.state.pendings, [], "a stop before the loan application is never pending");
});

test("asked again after a run that stopped half way: the client, document, loan and note are reused", async () => {
  const { o } = qualified();
  // The first run gets as far as Fineract, then dies: the LOS never records it, and its claim still runs
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  const checked = await tasks.registration_read_and_check({ data: { opportunity_id: o.id } }, ctx);
  await tasks.registration_register_in_fineract(checked, ctx);
  const posts = created().length;
  assert.equal(o.stage, "qualified");
  assert.equal((await run({ opportunity_id: o.id })).result.decision, "in_progress", "until its claim expires");

  // Once it has expired
  for (const c of los.state.claims) c.live = false;
  o.registration_claimed_until = null;
  const { result } = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "registered");
  assert.equal(created().length, posts, "nothing created twice");
  assert.deepEqual([fineract.state.clients.length, fineract.state.uploads.length, fineract.state.loans.length,
    fineract.state.notes[result.loanId].length], [1, 1, 1, 1]);
});

test("a rerun that finds an earlier run's loan keeps its claim when it fails before reaching the loan", async () => {
  const { o } = qualified();
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  // The first run wrote everything to Fineract, was never recorded, and its claim expired
  await tasks.registration_register_in_fineract(
    await tasks.registration_read_and_check({ data: { opportunity_id: o.id } }, ctx), ctx);
  for (const c of los.state.claims) c.live = false;
  o.registration_claimed_until = null;
  // Asked again, the document must be attached again, and that fails
  const [client] = fineract.state.clients;
  fineract.state.documents[client.id] = [];
  fineract.state.fail.add(`POST /clients/${client.id}/documents`);
  const checked = await tasks.registration_read_and_check({ data: { opportunity_id: o.id } }, ctx);
  await assert.rejects(tasks.registration_register_in_fineract(checked, ctx));
  assert.ok(los.state.claims.some((c) => c.claimId === checked.claimId && c.live && !c.running), "the rerun's claim is kept");
  assert.deepEqual(los.state.keeps, [{ id: o.id, claimId: checked.claimId, reasonCode: "error" }]);
  assert.ok(o.registration_claimed_until, "the opportunity is held");
  // Pending from finding the earlier run's loan, before the document
  assert.ok(los.state.pendings.some((p) => p.claimId === checked.claimId), "the rerun's claim is pending");
  assert.equal(o.registration_pending, true);
  assert.equal(los.state.releases.length, 0);
});

test("a read that fails under the claim releases it, then fails the task", async () => {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  // The events, read after the claim
  const reading = qualified().o;
  los.state.fail.add(`GET /opportunities/${reading.id}/events`);
  await assert.rejects(tasks.registration_read_and_check({ data: { opportunity_id: reading.id } }, ctx), /answered 500/);
  assert.deepEqual(los.state.releases.map((r) => [r.id, r.reasonCode]), [[reading.id, "error"]]);
  assert.equal(fineract.requests.length, 0, "nothing written");
});

test("a failure once the loan may exist keeps the claim, and a rerun claims it and records the loan", async () => {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER), log: () => {} };
  const live = (o) => los.state.claims.filter((c) => c.id === o.id && c.live).length;
  const kept = (o) => los.state.claims.filter((c) => c.id === o.id && c.live && !c.running).length;

  // The note for Credit fails, after the loan was created
  const noting = qualified().o;
  const checked = await tasks.registration_read_and_check({ data: { opportunity_id: noting.id } }, ctx);
  fineract.state.fail.add(`POST /loans/${fineract.state.nextId + 2}/notes`);
  await assert.rejects(tasks.registration_register_in_fineract(checked, ctx));
  assert.equal(fineract.state.loans.length, 1);
  assert.deepEqual([live(noting), kept(noting)], [1, 1], "the claim is kept");
  assert.ok(noting.registration_claimed_until, "the opportunity is held");
  assert.equal(noting.registration_pending, true, "held until recorded or reconciled");

  // The recording in the LOS fails, after Fineract
  const recording = qualified().o;
  los.state.fail.add(`POST /opportunities/${recording.id}/registration`);
  const written = await tasks.registration_register_in_fineract(
    await tasks.registration_read_and_check({ data: { opportunity_id: recording.id } }, ctx), ctx);
  await assert.rejects(tasks.registration_record_registration(written, ctx), /answered 500/);
  assert.deepEqual([live(recording), kept(recording)], [1, 1], "the claim is kept");
  assert.equal(recording.registration_pending, true, "held until recorded or reconciled");
  assert.deepEqual(los.state.keeps.map((k) => [k.id, k.reasonCode]), [[noting.id, "error"], [recording.id, "error"]]);
  assert.ok(!los.state.releases.some((r) => r.id === noting.id || r.id === recording.id), "nothing released");

  // Asked again, each run claims it at once (a kept claim does not refuse it), reuses the loan and
  // records it, which ends every claim
  fineract.state.fail.clear();
  los.state.fail.clear();
  for (const o of [noting, recording]) {
    const { result } = await run({ opportunity_id: o.id });
    assert.equal(result.decision, "registered");
    assert.deepEqual([live(o), o.registration_pending], [0, false]);
  }
  assert.equal(fineract.state.loans.length, 2, "no loan created twice");
});

test("invalid opportunity ids", async () => {
  assert.equal((await run({ opportunity_id: "nope" })).result.reasons[0].code, "unknown_opportunity");
  const unknown = "11111111-2222-4333-8444-555555555555";
  assert.equal((await run({ opportunity_id: unknown })).result.reasons[0].detail, `no opportunity ${unknown}`);
});
