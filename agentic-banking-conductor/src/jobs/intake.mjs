// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// Workflow opportunity_intake: ported from the OpenFn job "intake-opportunity"
// of opportunity-intake (agentic-banking-openfn/openfn/project.yaml). The
// rules are the job's, unchanged; only the plumbing differs: `los.get` and
// `los.post` for language-http's `get` and `post`, `log` for `console.log`.
// A change to the rules goes into both, so the two engines stay comparable.

/** What each task of this workflow needs from the worker's environment. */
export const needs = ["los"];

// A lead from a channel (landing page, Mifos Mobile, ...), checked by rules and
// recorded in the LOS, the record of opportunities until they reach Fineract.
// No model: completeness and duplicates have exact answers. The LOS finds the
// duplicates, under a lock; what makes a lead complete is the job's. The eligibility
// step decides what happens next. The worker calls the LOS with its intake
// token, so the LOS records it as `intake`. The entry replies with the result
// once the workflow has finished, as Lightning's after_completion webhook does.
async function intakeOpportunity(state, { los, log }) {
  const FIELDS = ["channel", "external_id", "full_name", "phone", "email", "national_id",
    "requested_amount", "currency", "term_months", "productive_use"];
  // What a complete lead has. The list per product is the institution's to
  // set; this is the sandbox's.
  const REQUIRED = ["full_name", "phone", "national_id", "requested_amount", "term_months", "productive_use"];

  const input = state.data || {};
  const lead = {};
  for (const key of FIELDS) {
    const value = input[key];
    if (value !== undefined && value !== null && String(value).trim() !== "") lead[key] = value;
  }
  const missingIn = (record) => REQUIRED.filter((key) => record[key] === undefined || record[key] === null);
  const missing = missingIn(lead);
  const result = (opportunity, outcome, extra = {}) => ({
    opportunityId: opportunity.id,
    externalId: opportunity.external_id,
    stage: opportunity.stage,
    outcome,
    missing: missingIn(opportunity),
    ...extra,
  });

  if (!lead.channel) {
    return { outcome: "invalid", errors: ["channel is required"] };
  }
  try {
    // One call: the LOS records the lead and, in the same transaction, sets it
    // aside if it cannot be worked on. A lead whose external_id it knows (the
    // channel sent it again) is already_received; one nobody can contact is
    // discarded; one with the CURP, or else the phone, of an open or paused
    // opportunity is paused as a possible_duplicate, naming that opportunity.
    // Two leads for one person, or one lead sent twice, wait for each other there.
    const { outcome, opportunity, duplicate_of } = (await los.post("/opportunities/intake", lead)).data;
    if (outcome === "created") {
      log("intake", opportunity.external_id, missing.length ? `incomplete: ${missing.join(", ")}` : "complete");
      return result(opportunity, missing.length ? "incomplete" : "complete");
    }
    return result(opportunity, outcome, duplicate_of ? { duplicateOf: duplicate_of.external_id } : {});
  } catch (e) {
    // The LOS refused the lead's data (a phone, email or CURP it cannot read,
    // an amount without a currency): nothing is recorded.
    if (e.statusCode === 422) return { outcome: "invalid", errors: e.body };
    throw e;
  }
}

/** The workflow's tasks, by Conductor task name, in the order they run. */
export const tasks = {
  intake_opportunity: intakeOpportunity,
};
