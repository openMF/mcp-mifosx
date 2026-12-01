// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The identity tasks against a stand-in LOS and Ollama, run in order as
// Conductor runs them: the same results as the OpenFn jobs (sandbox README,
// 3.3), and the CURP image kept out of every task's output.
import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";

import { bearerClient, client } from "../src/http.mjs";
import { tasks } from "../src/jobs/identity.mjs";
import { LOS_TOKEN, fakeLos } from "./fakes.mjs";
import { stub } from "./stub.mjs";

let los;
let ollama;
let answer; // what the stand-in Ollama answers next: the model's message content

before(async () => {
  los = await fakeLos();
  ollama = await stub(({ path }) => (path === "/api/chat"
    ? [200, { model: "qwen2.5vl:3b", message: { role: "assistant", content: answer } }]
    : [404, {}]));
});
after(async () => {
  await los.close();
  await ollama.close();
});
beforeEach(() => {
  los.state.opportunities.length = 0;
  los.state.checks.length = 0;
  ollama.requests.length = 0;
});

const today = new Date().toISOString().slice(0, 10);
const daysAgo = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);
/** What the model reads off a constancia, as JSON. */
const read = (fields = {}) => JSON.stringify({ curpClave: "LOPA800101MDFRRN09", fullName: "MARIA JOSE LOPEZ GARCIA",
  registrationEntity: "CIUDAD DE MEXICO", issueDate: today, civilRegistryVerified: true, confidence: 0.95, ...fields });

/** The three tasks in order; every task's output is kept. */
async function run(input) {
  const ctx = { los: bearerClient(los.url, LOS_TOKEN),
    ollama: Object.assign(client(ollama.url), { visionModel: "qwen2.5vl:3b" }), log: () => {} };
  let state = { data: input };
  const outputs = [];
  for (const task of Object.values(tasks)) {
    state = await task(state, ctx);
    outputs.push(state);
  }
  return { result: state, outputs };
}
/** An opportunity in documents with an uploaded CURP constancia. */
function uploaded(fields = {}, image = Buffer.from("\x89PNG the constancia")) {
  const o = los.add({ stage: "documents", ...fields });
  const document = los.addCheckedDocument(o, { image, result: null });
  return { o, document, image };
}

test("valid: the model's reading matches; on to assessing, the check recorded, the image only sent to Ollama", async () => {
  const { o, document, image } = uploaded();
  answer = read();
  const { result, outputs } = await run({ opportunity_id: o.id });
  assert.deepEqual([result.decision, result.stage, result.reasons, result.documentId], ["advance", "assessing", [], document.id]);
  assert.equal(o.stage, "assessing");
  const [check] = los.state.checks;
  assert.equal(check.result, "valid");
  assert.deepEqual(check.compared, { national_id: o.national_id, full_name: o.full_name });
  assert.equal(check.extracted.curpClave, "LOPA800101MDFRRN09");
  // The vision model got the image and the model's name
  const [chat] = ollama.requests;
  assert.equal(chat.body.model, "qwen2.5vl:3b");
  assert.deepEqual(chat.body.messages[0].images, [image.toString("base64")]);
  assert.deepEqual(chat.body.options, { temperature: 0.1, num_predict: 256 });
  // ... and no task passed it on
  for (const output of outputs) assert.ok(!JSON.stringify(output).includes(image.toString("base64")), "no image in a task's output");
  assert.deepEqual(outputs[0].document, { id: document.id });
});

test("names match in any order, without accents, with a second surname missing", async () => {
  const { o } = uploaded({ full_name: "María José López" });
  answer = read({ fullName: "LOPEZ GARCIA MARIA JOSE" });
  assert.equal((await run({ opportunity_id: o.id })).result.decision, "advance");
});

test("request_document: unreadable, not certified, no issue date, or expired; it stays in documents", async () => {
  const cases = [
    [read({ curpClave: "not a curp" }), ["unreadable"]],
    [read({ fullName: null }), ["unreadable"]],
    [read({ civilRegistryVerified: false }), ["not_certified"]],
    [read({ issueDate: null }), ["issue_date_unreadable"]],
    [read({ issueDate: daysAgo(40) }), ["expired"]],
  ];
  for (const [reading, codes] of cases) {
    const { o } = uploaded();
    answer = reading;
    const { result } = await run({ opportunity_id: o.id });
    assert.equal(result.decision, "request_document", reading);
    assert.deepEqual(result.reasons.map((r) => r.code), codes);
    assert.equal(o.stage, "documents");
  }
});

test("issue_date_unreadable: an impossible date, which Date.parse would move into the last 30 days", async () => {
  const realNow = Date.now;
  Date.now = () => Date.parse("2026-12-01T12:00:00Z"); // 2026-11-31 would be read as today, December 1
  try {
    const { o } = uploaded();
    answer = read({ issueDate: "2026-11-31" });
    const { result } = await run({ opportunity_id: o.id });
    assert.deepEqual([result.decision, result.reasons], ["request_document",
      [{ code: "issue_date_unreadable", detail: "issue date 2026-11-31 is not a calendar date" }]]);
    assert.equal(o.stage, "documents");
  } finally {
    Date.now = realNow;
  }
});

test("certification: the model's false stands though its answer quotes the phrases; without a true or false, the phrases decide", async () => {
  const quoted = 'It does not say "CURP Certificada: verificada con el Registro Civil".';
  const denied = uploaded().o;
  answer = `${read({ civilRegistryVerified: false })}\n${quoted}`;
  const { result } = await run({ opportunity_id: denied.id });
  assert.deepEqual([result.decision, result.reasons.map((r) => r.code)], ["request_document", ["not_certified"]]);
  assert.equal(los.state.checks.at(-1).extracted.civilRegistryVerified, false);

  const unsaid = uploaded().o;
  answer = `${read({ civilRegistryVerified: undefined })}\n${quoted}`;
  assert.equal((await run({ opportunity_id: unsaid.id })).result.decision, "advance");
});

test("document_mismatch: someone else's CURP or name; paused for a person", async () => {
  const other = uploaded().o;
  answer = read({ curpClave: "OTHE800101MDFRRN01" });
  let { result } = await run({ opportunity_id: other.id });
  assert.deepEqual([result.decision, result.reasons.map((r) => r.code)], ["document_mismatch", ["curp_mismatch"]]);
  assert.deepEqual([other.stage, other.reason_code], ["paused", "document_mismatch"]);

  const named = uploaded().o;
  answer = read({ fullName: "PEDRO RAMIREZ SOTO" });
  ({ result } = await run({ opportunity_id: named.id }));
  assert.deepEqual(result.reasons.map((r) => r.code), ["name_mismatch"]);
});

test("the model's answer: JSON in Markdown or after a think block, or prose read by the fallbacks", async () => {
  const fenced = uploaded().o;
  answer = `<think>looking at the document</think>\n\`\`\`json\n${read()}\n\`\`\``;
  assert.equal((await run({ opportunity_id: fenced.id })).result.decision, "advance");

  const prose = uploaded().o;
  const d = new Date();
  const month = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"][d.getUTCMonth()];
  answer = `The document says CURP LOPA800101MDFRRN09, NOMBRE: MARIA JOSE LOPEZ GARCIA, issued ${d.getUTCDate()} de ${month} de ${d.getUTCFullYear()}. CURP Certificada: verificada con el Registro Civil.`;
  const { result } = await run({ opportunity_id: prose.id });
  assert.equal(result.decision, "advance");
  assert.equal(los.state.checks.at(-1).extracted.issueDate, today);
});

test("not_documents, no_document and invalid: Ollama is not asked", async () => {
  const early = los.add({ stage: "qualifying" });
  assert.deepEqual((await run({ opportunity_id: early.id })).result, { decision: "not_documents", opportunityId: early.id, stage: "qualifying" });
  const empty = los.add({ stage: "documents" });
  assert.equal((await run({ opportunity_id: empty.id })).result.decision, "no_document");
  assert.equal((await run({ opportunity_id: "nope" })).result.decision, "invalid");
  assert.equal(ollama.requests.length, 0);
  assert.equal(los.state.checks.length, 0);
});
