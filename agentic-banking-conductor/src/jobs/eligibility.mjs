// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// Workflow opportunity_eligibility: ported from the OpenFn jobs of
// opportunity-eligibility (agentic-banking-openfn/openfn/project.yaml). The
// rules are the jobs', unchanged; only the plumbing differs: `los` and
// `fineract` clients for language-http's `get` and `post` with each job's
// credential, `fineract.settings()` for the Fineract credential's tenant,
// product and office, and `log` for `console.log`. A change to the rules goes
// into both, so the two engines stay comparable.

/** What the workflow's tasks need from the worker's environment. */
export const needs = ["los", "fineract"];

// An officer (later, the contact step) asks for one opportunity in
// `qualifying` to be checked: { "opportunity_id": "<id in the LOS>" }. Three
// tasks, as the OpenFn jobs: this one reads the opportunity with the LOS's
// eligibility token (read one opportunity, move it from qualifying to
// documents or paused, nothing else), the next looks the applicant up in
// Fineract, the last applies the rules and records the decision in the LOS.
async function readOpportunity(state, { los }) {
  const id = (state.data || {}).opportunity_id;
  const invalid = (errors) => ({ result: { decision: "invalid", errors } });
  if (typeof id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) {
    return invalid(["opportunity_id must be the id of an opportunity in the LOS"]);
  }
  try {
    return { opportunity: (await los.get(`/opportunities/${id}`)).data };
  } catch (e) {
    if (e.statusCode === 404) return invalid([`no opportunity ${id}`]);
    throw e;
  }
}

// The facts the rules need, read as agent-eligibility (READ_LOANPRODUCT,
// READ_CLIENT): the loan product's limits and, when the opportunity has a
// CURP, the client with that external ID (set by the write-back) and their
// loans. Decides nothing: the rules are all in the next task.
async function lookUpApplicant(state, { fineract }) {
  if (state.result) return state;
  const cfg = await fineract.settings();
  const opts = { headers: { "Fineract-Platform-TenantId": cfg.tenantId || "default" } };
  const idOf = (v) => (v && typeof v === "object" ? v.id : v);

  const p = (await fineract.get(`/loanproducts/${Number(cfg.productId || 1)}`, opts)).data;
  const product = {
    currency: p.currency && p.currency.code,
    minPrincipal: p.minPrincipal,
    maxPrincipal: p.maxPrincipal,
    minRepayments: p.minNumberOfRepayments,
    maxRepayments: p.maxNumberOfRepayments,
    // Term months are repayments only when it repays once a month
    monthly: idOf(p.repaymentFrequencyType) === 2 && (p.repaymentEvery || 1) === 1,
  };

  let client = null;
  const curp = state.opportunity.national_id;
  if (curp) {
    const path = `/clients/external-id/${encodeURIComponent(curp)}`;
    try {
      const found = (await fineract.get(path, opts)).data;
      const accounts = (await fineract.get(`${path}/accounts`, opts)).data;
      client = {
        status: (found.status || {}).code,
        statusName: (found.status || {}).value,
        loans: (accounts.loanAccounts || []).map((loan) => ({
          accountNo: loan.accountNo,
          status: (loan.status || {}).value,
          inArrears: loan.inArrears === true,
          open: !!loan.status && (loan.status.pendingApproval === true || loan.status.waitingForDisbursal === true),
        })),
      };
    } catch (e) {
      // No client with this CURP: a new applicant
      if (e.statusCode !== 404) throw e;
    }
  }
  return { opportunity: state.opportunity, product, client };
}

// The eligibility rules, in order. The thresholds are the Fineract product's;
// which rules apply per product is the institution's to set.
//   0. Not in qualifying: nothing to do (not_qualifying)
//   1. Data missing: stays in qualifying, the reply lists it (request_data)
//   2-6. Currency, amount, term, a loan in arrears, an application in
//        progress: paused with the first failure's reason code (not_eligible)
//   7. A case the rules cannot judge: paused, needs_review, for a person
//   Otherwise: on to documents (advance)
// The reason note names every failure. The move carries the opportunity as the
// rules read it (`compared`): if an edit or another run changed it meanwhile,
// the LOS refuses the move (409), nothing moves, and the reply is `changed`,
// for the officer to ask again. The entry replies with the result once
// the workflow has finished, as Lightning's after_completion webhook does.
async function decideEligibility(state, { los, log }) {
  if (state.result) return state.result;
  const { opportunity, product, client } = state;
  // The same list as the intake job's: what a complete lead has.
  const REQUIRED = ["full_name", "phone", "national_id", "requested_amount", "term_months", "productive_use"];
  const CLIENT_IN_GOOD_STANDING = ["clientStatusType.pending", "clientStatusType.active"];
  const reply = (record, decision, extra = {}) => ({
    opportunityId: record.id,
    externalId: record.external_id,
    decision,
    stage: record.stage,
    reasons: [],
    missing: [],
    ...extra,
  });
  // The opportunity as the rules read it: the LOS refuses the move (409) if any of it changed since
  const compared = Object.fromEntries(["stage", "national_id", "full_name", "phone", "requested_amount",
    "currency", "term_months", "productive_use"].map((key) => [key, opportunity[key] ?? null]));
  const move = async (stage, reason_code, reason_note) => {
    try {
      return { moved: (await los.post(`/opportunities/${opportunity.id}/stage`, { stage, reason_code, reason_note, compared })).data };
    } catch (e) {
      if (e.statusCode !== 409) throw e;
      // Changed while the rules ran (an edit, or another run moved it): nothing moves
      const now = (await los.get(`/opportunities/${opportunity.id}`)).data;
      const detail = (e.body && e.body.detail) || e.message;
      log("eligibility", now.external_id, "changed");
      return { changed: reply(now, "changed", { reasons: [{ code: "changed", detail }] }) };
    }
  };

  // 0. Eligibility follows the first contact
  if (opportunity.stage !== "qualifying") return reply(opportunity, "not_qualifying");

  // 1. Someone asks the applicant for what is missing; nothing moves
  const missing = REQUIRED.filter((key) => opportunity[key] === null || opportunity[key] === undefined);
  if (missing.length) return reply(opportunity, "request_data", { missing });

  const failed = [];
  const review = [];
  const amount = Number(opportunity.requested_amount);
  const term = opportunity.term_months;
  // 2. Currency
  if (opportunity.currency !== product.currency) {
    failed.push({ code: "currency_not_offered", detail: `currency ${opportunity.currency} not offered (${product.currency})` });
  }
  // 3. Amount
  if (product.minPrincipal != null && amount < product.minPrincipal) {
    failed.push({ code: "amount_out_of_range", detail: `amount ${opportunity.requested_amount} below the product's ${product.minPrincipal}` });
  } else if (product.maxPrincipal != null && amount > product.maxPrincipal) {
    failed.push({ code: "amount_out_of_range", detail: `amount ${opportunity.requested_amount} above the product's ${product.maxPrincipal}` });
  }
  // 4. Term
  if (!product.monthly) {
    review.push({ code: "needs_review", detail: "the product does not repay monthly, so the term cannot be checked" });
  } else if ((product.minRepayments != null && term < product.minRepayments) ||
      (product.maxRepayments != null && term > product.maxRepayments)) {
    failed.push({ code: "term_out_of_range", detail: `term ${term} months outside the product's ${product.minRepayments} to ${product.maxRepayments}` });
  }
  // 5-6. A returning applicant's loans
  if (client) {
    for (const loan of client.loans.filter((l) => l.inArrears)) {
      failed.push({ code: "in_arrears", detail: `loan ${loan.accountNo} in arrears` });
    }
    for (const loan of client.loans.filter((l) => l.open)) {
      failed.push({ code: "open_application", detail: `loan ${loan.accountNo} ${String(loan.status).toLowerCase()}` });
    }
    // 7. A client who is closed, rejected, withdrawn, ...
    if (!CLIENT_IN_GOOD_STANDING.includes(client.status)) {
      review.push({ code: "needs_review", detail: `the client in Fineract is ${String(client.statusName).toLowerCase()}` });
    }
  }

  const reasons = [...failed, ...review];
  if (!reasons.length) {
    const { moved, changed } = await move("documents");
    if (changed) return changed;
    log("eligibility", moved.external_id, "advance");
    return reply(moved, "advance");
  }
  const decision = failed.length ? "not_eligible" : "needs_review";
  const note = reasons.map((r) => r.detail).join("; ");
  const { moved: paused, changed } = await move("paused", reasons[0].code, note.length > 1000 ? `${note.slice(0, 997)}...` : note);
  if (changed) return changed;
  log("eligibility", paused.external_id, decision, reasons.map((r) => r.code).join(","));
  return reply(paused, decision, { reasons });
}

/** The workflow's tasks, by Conductor task name, in the order they run. */
export const tasks = {
  eligibility_read_opportunity: readOpportunity,
  eligibility_look_up_applicant: lookUpApplicant,
  eligibility_decide_eligibility: decideEligibility,
};
