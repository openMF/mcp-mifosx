// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The eligibility tasks against a stand-in LOS and Fineract, run in order as
// Conductor runs them: the same decisions as the OpenFn jobs (sandbox README, 3.3).
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";

import { bearerClient, fineractClient } from "../src/http.mjs";
import { tasks } from "../src/jobs/eligibility.mjs";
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
  fineract.state.products = [product()];
  fineract.state.clients.length = 0;
  fineract.state.loans.length = 0;
  los.requests.length = 0;
});

const lines = [];
/** The three tasks in order, each given the state the one before returned. */
async function run(input) {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER),
    log: (...p) => lines.push(p.join(" ")) };
  let state = { data: input };
  for (const task of Object.values(tasks)) state = await task(state, ctx);
  return state;
}
const moves = () => los.requests.filter((r) => r.path.endsWith("/stage"));
/** A client in Fineract with the opportunity's CURP, and its loans. */
function returning(curp, { status = { code: "clientStatusType.active", value: "Active" }, loans = [] } = {}) {
  fineract.state.clients.push({ id: 1, accountNo: "C1", externalId: curp, status });
  for (const [i, loan] of loans.entries()) fineract.state.loans.push({ id: 10 + i, accountNo: `L${10 + i}`, clientId: 1, ...loan });
}

test("advance: a complete opportunity within the product, a new applicant, moves on to documents", async () => {
  const o = los.add();
  const read = { ...o };
  const result = await run({ opportunity_id: o.id });
  assert.deepEqual(result, { opportunityId: o.id, externalId: o.external_id, decision: "advance", stage: "documents", reasons: [], missing: [] });
  assert.equal(o.stage, "documents");
  assert.match(lines.at(-1), /eligibility opp-\w+ advance/);
  // The move carries the opportunity as the rules read it
  const COMPARED = ["stage", "national_id", "full_name", "phone", "requested_amount", "currency", "term_months", "productive_use"];
  assert.deepEqual(moves()[0].body.compared, Object.fromEntries(COMPARED.map((k) => [k, read[k] ?? null])));
});

/** The three tasks in order, with `between` run after the opportunity is read and before the decision. */
async function runWith(input, between) {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), fineract: fineractClient(fineract.base, FINERACT_USER),
    log: (...p) => lines.push(p.join(" ")) };
  const [readIt, lookUp, decide] = Object.values(tasks);
  const read = await readIt({ data: input }, ctx);
  between();
  return decide(await lookUp(read, ctx), ctx);
}

test("changed: an edit between the read and the move, and nothing moves", async () => {
  const o = los.add();
  const result = await runWith({ opportunity_id: o.id }, () => { o.requested_amount = "150000.00"; });
  assert.deepEqual(result, { opportunityId: o.id, externalId: o.external_id, decision: "changed", stage: "qualifying", missing: [],
    reasons: [{ code: "changed", detail: "the opportunity's requested_amount changed since it was read" }] });
  assert.equal(o.stage, "qualifying");
  assert.match(lines.at(-1), /eligibility opp-\w+ changed/);
});

test("changed: another run moved it first; the reply gives the stage it is in now", async () => {
  const o = los.add();
  const result = await runWith({ opportunity_id: o.id }, () => { o.stage = "documents"; });
  assert.deepEqual([result.decision, result.stage, result.reasons[0].detail],
    ["changed", "documents", "the opportunity's stage changed since it was read"]);
});

test("changed on the way to paused too: an edit while it would pause, and nothing moves", async () => {
  const o = los.add({ currency: "EUR" });
  const result = await runWith({ opportunity_id: o.id }, () => { o.term_months = 24; o.phone = "+525599999999"; });
  assert.deepEqual([result.decision, result.stage, result.reasons[0].detail],
    ["changed", "qualifying", "the opportunity's phone and term_months changed since it was read"]);
  assert.equal(o.reason_code ?? null, null);
});

test("any other refusal of the move fails the task", async () => {
  const o = los.add();
  los.state.fail.add(`POST /opportunities/${o.id}/stage`);
  try {
    await assert.rejects(run({ opportunity_id: o.id }), /answered 500/);
  } finally {
    los.state.fail.clear();
  }
  assert.equal(o.stage, "qualifying");
});

test("request_data: what is missing, and nothing moves", async () => {
  const o = los.add({ productive_use: null, phone: null });
  const result = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "request_data");
  assert.deepEqual(result.missing, ["phone", "productive_use"]);
  assert.equal(o.stage, "qualifying");
  assert.equal(moves().length, 0);
});

test("not_eligible: a currency the product does not offer", async () => {
  const o = los.add({ currency: "MXN" });
  const result = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "not_eligible");
  assert.deepEqual([o.stage, o.reason_code], ["paused", "currency_not_offered"]);
  assert.equal(o.reason_note, "currency MXN not offered (USD)");
});

test("not_eligible: an amount below or above the product's limits", async () => {
  for (const [amount, words] of [["500.00", "below the product's 1000"], ["500000.00", "above the product's 100000"]]) {
    const o = los.add({ requested_amount: amount });
    const result = await run({ opportunity_id: o.id });
    assert.deepEqual([result.decision, o.reason_code], ["not_eligible", "amount_out_of_range"]);
    assert.ok(o.reason_note.includes(words), o.reason_note);
  }
});

test("not_eligible: a term outside the product's repayments", async () => {
  const o = los.add({ term_months: 72 });
  await run({ opportunity_id: o.id });
  assert.deepEqual([o.reason_code, o.reason_note], ["term_out_of_range", "term 72 months outside the product's 1 to 60"]);
});

test("not_eligible: a returning applicant with a loan in arrears, or an application in progress", async () => {
  const o = los.add();
  returning(o.national_id, { loans: [
    { status: { value: "Active" }, inArrears: true },
    { status: { value: "Submitted and pending approval", pendingApproval: true } },
  ] });
  const result = await run({ opportunity_id: o.id });
  assert.equal(result.decision, "not_eligible");
  assert.deepEqual(result.reasons.map((r) => r.code), ["in_arrears", "open_application"]);
  assert.equal(o.reason_code, "in_arrears", "the first failure is the reason code");
  assert.equal(o.reason_note, "loan L10 in arrears; loan L11 submitted and pending approval", "the note names every failure");
});

test("needs_review: a closed client, or a product that does not repay monthly", async () => {
  const closed = los.add();
  returning(closed.national_id, { status: { code: "clientStatusType.closed", value: "Closed" } });
  assert.equal((await run({ opportunity_id: closed.id })).decision, "needs_review");
  assert.deepEqual([closed.stage, closed.reason_code, closed.reason_note], ["paused", "needs_review", "the client in Fineract is closed"]);

  fineract.state.clients.length = 0;
  fineract.state.products = [product({ repaymentFrequencyType: { id: 1, value: "Weeks" } })];
  const weekly = los.add();
  assert.equal((await run({ opportunity_id: weekly.id })).decision, "needs_review");
  assert.equal(weekly.reason_note, "the product does not repay monthly, so the term cannot be checked");
});

test("not_qualifying and invalid: nothing moves", async () => {
  const o = los.add({ stage: "contacting" });
  assert.equal((await run({ opportunity_id: o.id })).decision, "not_qualifying");
  assert.deepEqual(await run({ opportunity_id: "not-a-uuid" }),
    { decision: "invalid", errors: ["opportunity_id must be the id of an opportunity in the LOS"] });
  const unknown = "11111111-2222-4333-8444-555555555555";
  assert.deepEqual(await run({ opportunity_id: unknown }), { decision: "invalid", errors: [`no opportunity ${unknown}`] });
  assert.equal(moves().length, 0);
});

test("Fineract is called as the service user, with the tenant, and the product is looked up once", async () => {
  for (let i = 0; i < 3; i++) await run({ opportunity_id: los.add().id });
  const calls = fineract.requests;
  assert.ok(calls.length > 0);
  assert.ok(calls.every((r) => r.headers.authorization.startsWith("Basic ")));
  assert.equal(calls.filter((r) => r.path.endsWith("/loanproducts")).length, 1, "the product list is read once per process");
  assert.ok(calls.some((r) => r.path.endsWith("/loanproducts/7")), "then the product by its id");
});
