import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const project = readFileSync(new URL('../openfn/project.yaml', import.meta.url), 'utf8');
const decisionJob = project.match(/^ {6}ollama-decide:\r?\n([\s\S]*?)(?=^ {6}\S)/m)[1];
const decisionBody = decisionJob.split(/^ {8}body: \|\r?\n/m)[1];

const overdueTool = 'get_overdue_loans_for_client';
const clientLookup = { tool: 'get_client_accts', is_error: false };
const overdueSuccess = { tool: overdueTool, arguments: { clientId: 20 }, is_error: false };
const overdueFailure = { ...overdueSuccess, is_error: true };
const otherClientSuccess = { ...overdueSuccess, arguments: { clientId: 21 } };

async function reviewHistory(toolCalls, reportedHistory = {}) {
  const reply = {
    output: JSON.stringify({
      recommendation: 'REFER',
      match: 'name',
      client_id: 20,
      active_loans: 1,
      overdue_loans: 0,
      ...reportedHistory,
    }),
    tool_calls: [clientLookup, ...toolCalls],
  };
  const post = url => async () => url.endsWith('/run') ? { data: reply } : {};
  let run;
  new Function('fn', 'post', 'console', decisionBody)(
    job => { run = job; },
    post,
    { log() {} },
  );
  const { aiDecision } = await run({
    application: { workflowId: 'test' },
    assessments: [],
    configuration: { url: 'http://agent.example', token: 'test' },
    gatewayBaseUrl: 'http://gateway.example',
  });
  return aiDecision.history;
}

test('a failed overdue lookup leaves a reported zero unknown', async () => {
  const history = await reviewHistory([overdueFailure]);
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, [`${overdueTool} failed`]);
});

test('an omitted overdue lookup leaves the count unknown for an active borrower', async () => {
  const history = await reviewHistory([]);
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, [`overdue loans without ${overdueTool}`]);
});

test('a successful overdue lookup can verify zero even after an earlier failure', async () => {
  const history = await reviewHistory([overdueFailure, overdueSuccess]);
  assert.equal(history.overdueLoans, 0);
  assert.equal(history.verified, true);
  assert.deepEqual(history.unverified, []);
});

test('a successful overdue lookup can verify a positive count', async () => {
  const history = await reviewHistory([overdueSuccess], { overdue_loans: 2 });
  assert.equal(history.overdueLoans, 2);
  assert.equal(history.verified, true);
});

test('a borrower with no active loans can report zero without an overdue lookup', async () => {
  const history = await reviewHistory([], { active_loans: 0 });
  assert.equal(history.overdueLoans, 0);
  assert.equal(history.verified, true);
});

for (const [label, activeLoans] of [
  ['missing', undefined],
  ['null', null],
  ['blank', ' '],
  ['false', false],
]) {
  test(`a ${label} active-loan count cannot justify skipping the overdue lookup`, async () => {
    const history = await reviewHistory([], { active_loans: activeLoans });
    assert.equal(history.activeLoans, null);
    assert.equal(history.overdueLoans, null);
    assert.equal(history.verified, false);
  });
}

test('an overdue lookup for a different client cannot verify the count', async () => {
  const history = await reviewHistory([otherClientSuccess]);
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
});

test('an overdue lookup without a client ID cannot verify the count', async () => {
  const history = await reviewHistory([{ ...overdueSuccess, arguments: {} }]);
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
});

test('an overdue lookup cannot verify the count when the reported client ID is missing', async () => {
  const history = await reviewHistory([overdueSuccess], { client_id: undefined });
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
});

test('another client’s successful overdue lookup does not override the reported client’s failure', async () => {
  const history = await reviewHistory([overdueFailure, otherClientSuccess]);
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, [`${overdueTool} failed`]);
});

test('a successful lookup cannot verify an invalid overdue count', async () => {
  const history = await reviewHistory([overdueSuccess], { overdue_loans: -1 });
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, ['overdue loans not a valid count']);
});

test('zero active loans cannot verify a missing overdue count', async () => {
  const history = await reviewHistory([], { active_loans: 0, overdue_loans: undefined });
  assert.equal(history.overdueLoans, null);
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, ['overdue loans not a valid count']);
});

test('a failed lookup remains the only reason for an unknown overdue count', async () => {
  const history = await reviewHistory([overdueFailure], { overdue_loans: null });
  assert.equal(history.verified, false);
  assert.deepEqual(history.unverified, [`${overdueTool} failed`]);
});
