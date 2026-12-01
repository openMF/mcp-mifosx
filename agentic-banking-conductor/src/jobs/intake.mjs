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
// No model: completeness and duplicates have exact answers. The eligibility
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

  const search = async (query) => (await los.get("/opportunities", { query: { ...query, limit: 200 } })).data.opportunities;
  const create = async () => (await los.post("/opportunities", lead)).data;
  const move = async (opportunity, stage, reason_code, reason_note) =>
    (await los.post(`/opportunities/${opportunity.id}/stage`, { stage, reason_code, reason_note })).data;

  const open = (opportunity) => !["registered", "discarded"].includes(opportunity.stage);
  // The newest open or paused opportunity with the same CURP, or else the
  // same phone. For a resent lead (`self`): not that opportunity itself, and
  // only one created before it, which is what the first request compared it with.
  // created_at in microseconds: the LOS keeps microseconds, Date.parse only
  // milliseconds, and two leads created in one millisecond would tie. A number holds
  // them exactly (about 1.8e15 now; exact up to 9e15)
  const micros = (at) => {
    const [, seconds, fraction = "", zone] = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$/.exec(String(at)) || [];
    return seconds ? Date.parse(seconds + zone) * 1000 + Number((fraction + "000000").slice(0, 6)) : null;
  };
  const findDuplicate = async (record, self = null) => {
    const earlier = (opportunity) => !self
      || (opportunity.id !== self.id && micros(opportunity.created_at) !== null && micros(self.created_at) !== null
        && micros(opportunity.created_at) < micros(self.created_at));
    for (const on of ["national_id", "phone"]) {
      if (record[on]) {
        const [found] = (await search({ [on]: record[on] })).filter(open).filter(earlier);
        if (found) return { opportunity: found, on };
      }
    }
    return null;
  };
  const discard = async (opportunity, extra = {}) =>
    result(await move(opportunity, "discarded", "no_contact", "No phone or email"), "discarded", extra);
  const pause = async (opportunity, match, extra = {}) =>
    result(await move(opportunity, "paused", "possible_duplicate", `Matches ${match.opportunity.external_id} on ${match.on}`),
      "possible_duplicate", { duplicateOf: match.opportunity.external_id, ...extra });

  if (!lead.channel) {
    return { outcome: "invalid", errors: ["channel is required"] };
  }
  try {
    // 1. A channel sending the same lead again. If the first request created
    // the opportunity but stopped before setting it aside (its answer was
    // lost, or the move failed), the opportunity is still new: finish that
    // move now, as the first request would have, and say so (resumed).
    // Registered and discarded are final, so an earlier opportunity that is
    // open now was open then too.
    if (lead.external_id) {
      const [same] = await search({ external_id: lead.external_id });
      if (same) {
        if (same.stage === "new") {
          if (!same.phone && !same.email) return await discard(same, { resumed: true });
          const match = await findDuplicate(same, same);
          if (match) return await pause(same, match, { resumed: true });
        }
        return result(same, "already_received");
      }
    }

    // 2. Nobody can contact the lead: kept for the numbers, not worked on
    if (!lead.phone && !lead.email) return await discard(await create());

    // 3. The same person in an open or paused opportunity: a person decides
    const match = await findDuplicate(lead);
    if (match) return await pause(await create(), match);

    // 4. A new opportunity, complete or not
    const created = await create();
    log("intake", created.external_id, missing.length ? `incomplete: ${missing.join(", ")}` : "complete");
    return result(created, missing.length ? "incomplete" : "complete");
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
