// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The assessment tasks against a stand-in LOS and agent runner, run in order
// as Conductor runs them: the same results as the OpenFn jobs (sandbox README,
// 3.3): the simulated bureau, the rules, the agent's evidence gate and
// guardrail, and the fallback to the rules.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";

import { bearerClient, client } from "../src/http.mjs";
import { tasks } from "../src/jobs/assessment.mjs";
import { LOS_TOKEN, fakeLos } from "./fakes.mjs";
import { stub } from "./stub.mjs";

const AGENT_TOKEN = "agent-test-token";
let los;
let runner;
let reply; // what the stand-in runner answers next: [status, body]

before(async () => {
  los = await fakeLos();
  runner = await stub(({ path, headers }) => {
    if (headers.authorization !== `Bearer ${AGENT_TOKEN}`) return [401, { error: "unauthorized" }];
    return path === "/run" ? reply : [404, {}];
  });
});
after(async () => {
  await los.close();
  await runner.close();
});
beforeEach(() => {
  los.state.opportunities.length = 0;
  los.state.assessments.length = 0;
  runner.requests.length = 0;
  reply = [503, { error: "the agent is busy with another case" }];
});

/** The agent's answer, as the runner wraps it: Pi's final text and the tools it called. */
const agentSays = (recommendation, tools = ["search_clients"]) => [200, {
  output: `Here is my answer: ${JSON.stringify({ recommendation, summary: `no arrears found; ${recommendation}` })}`,
  tool_calls: tools.map((tool) => ({ tool, arguments: {}, is_error: false })), model: "llama3.2:3b", duration_ms: 42000 }];

/** The four tasks in order, with the agent at `url` (empty: no credential). */
async function run(input, url = runner.url) {
  const agent = Object.assign(url ? client(url) : {}, { url, token: url ? AGENT_TOKEN : "" });
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), agent, log: () => {} };
  let state = { data: input };
  for (const task of Object.values(tasks)) state = await task(state, ctx);
  return state;
}
/** An opportunity in assessing whose CURP ends in `last` (it chooses the simulated bureau's answer). */
const assessing = (last, fields = {}) => los.add({ stage: "assessing", national_id: `LOPA800101MDFRRN0${last}`, ...fields });
const recorded = () => los.state.assessments.at(-1);

test("consent_missing: without the bureau consent nothing is queried, and the agent is not asked", async () => {
  const o = assessing(0, { bureau_consent_at: null });
  const result = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.reasons[0].code, result.stage], ["consent_missing", "consent_missing", "assessing"]);
  assert.equal(recorded().bureau, undefined);
  assert.equal(runner.requests.length, 0);
});

test("the simulated bureau and the rules: approve, refer, reject; a reject wins over a refer", async () => {
  const cases = [
    [0, {}, "approve", [], "assessing"],
    [6, {}, "refer", ["bureau_score_borderline"], "assessing"],
    [8, {}, "reject", ["bureau_score_low"], "paused"],
    [9, {}, "reject", ["delinquent"], "paused"],
    [0, { requested_amount: "60000.00" }, "refer", ["high_amount"], "assessing"],
    [8, { requested_amount: "60000.00" }, "reject", ["bureau_score_low", "high_amount"], "paused"],
  ];
  for (const [last, fields, decision, codes, stage] of cases) {
    const o = assessing(last, fields);
    const result = await run({ opportunity_id: o.id }); // the runner is busy: the rules decide
    assert.deepEqual([result.decision, result.reasons.map((r) => r.code), result.stage, result.source],
      [decision, codes, stage, "rules-fallback"], `CURP ending ${last}, ${JSON.stringify(fields)}`);
    if (decision === "reject") assert.equal(o.reason_code, codes[0], "paused with the first reason code");
  }
  assert.equal(recorded().bureau.provider, "simulated-bureau");
});

test("the agent may make the result stricter: its reason leads", async () => {
  const o = assessing(0);
  reply = agentSays("reject", ["search_clients", "get_client_accts"]);
  const result = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.reasons[0].code, result.source, result.stage],
    ["reject", "decision_agent", "agent-decision", "paused"]);
  assert.deepEqual(recorded().agent.toolCalls, ["search_clients", "get_client_accts"]);
  // The case the runner got, with the token as a bearer
  const input = JSON.parse(runner.requests[0].body.input);
  assert.deepEqual([input.applicant.curp, input.rules.recommendation, input.credit.score], [o.national_id, "APPROVE", 720]);
  assert.equal(runner.requests[0].body.timeout_seconds, 240);
});

test("but never more lenient (the guardrail)", async () => {
  const o = assessing(8);
  reply = agentSays("approve");
  const result = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.source, result.reasons.map((r) => r.code)], ["reject", "agent-decision", ["bureau_score_low"]]);
});

test("its answer counts only if it looked the applicant up (the evidence gate)", async () => {
  const o = assessing(0);
  reply = agentSays("reject", ["get_loan_products"]);
  const result = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.source], ["approve", "rules-fallback"]);
  assert.equal(recorded().agent.error, "the agent did not look the applicant up in Fineract");

  // Calls of another shape are skipped: a real lookup among them still counts
  reply = [200, { output: JSON.stringify({ recommendation: "reject", summary: "arrears" }),
    tool_calls: [null, "search_clients", { tool: 7 }, { tool: "search_clients" }] }];
  const counted = await run({ opportunity_id: assessing(0).id });
  assert.deepEqual([counted.decision, counted.source], ["reject", "agent-decision"]);
  assert.deepEqual(recorded().agent.toolCalls, ["search_clients"]);
});

test("unreachable, too slow, or another shape: the rules decide (rules-fallback), with the reason", async () => {
  const cases = [
    ["", undefined, "no agent-decision credential"],
    ["http://127.0.0.1:9", undefined, null],
    [undefined, [504, { error: "the agent did not finish in time" }], "POST /run answered 504"],
    [undefined, [200, { output: "I cannot decide." }], "unreadable answer"],
    [undefined, [200, { output: '{"recommendation": "maybe"}', tool_calls: [{ tool: "search_clients" }] }], "unexpected recommendation: maybe"],
    [undefined, [200, { output: '{"recommendation": "reject"}', tool_calls: { tool: "search_clients" } }], "the agent did not look the applicant up"],
  ];
  for (const [url, answer, error] of cases) {
    if (answer) reply = answer;
    const o = assessing(0);
    const result = await run({ opportunity_id: o.id }, url ?? runner.url);
    assert.deepEqual([result.decision, result.source], ["approve", "rules-fallback"]);
    if (error) assert.ok(recorded().agent.error.startsWith(error), recorded().agent.error);
  }
});

test("a retried last step sends the same assessment id, and the LOS keeps one", async () => {
  const o = assessing(8);
  const ctx = { los: bearerClient(los.url, LOS_TOKEN), agent: { url: "", token: "" }, log: () => {} };
  let state = { data: { opportunity_id: o.id } };
  for (const name of ["assessment_read_opportunity", "assessment_bureau_and_rules", "assessment_decision_support"]) {
    state = await tasks[name](state, ctx);
  }
  const first = await tasks.assessment_record_assessment(state, ctx);
  const again = await tasks.assessment_record_assessment(state, ctx);
  assert.deepEqual(again, first);
  assert.equal(los.state.assessments.length, 1);
});

test("not_assessing, missing data and invalid ids: nothing is recorded", async () => {
  const early = los.add({ stage: "documents" });
  assert.deepEqual(await run({ opportunity_id: early.id }), { decision: "not_assessing", opportunityId: early.id, reasons: [], stage: "documents" });
  const incomplete = assessing(0, { term_months: null });
  assert.deepEqual((await run({ opportunity_id: incomplete.id })).reasons, [{ code: "missing", detail: "term_months is missing" }]);
  assert.equal((await run({ opportunity_id: "nope" })).reasons[0].code, "unknown_opportunity");
  assert.equal(los.state.assessments.length, 0);
});
