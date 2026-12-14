// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// Workflow opportunity_registration: ported from the OpenFn jobs of
// opportunity-registration (agentic-banking-openfn/openfn/project.yaml). The
// rules are the jobs', unchanged; only the plumbing differs: `los` and
// `fineract` clients for language-http's `get` and `post` with each job's
// credential, `fineract.settings()` for the Fineract credential's tenant,
// product and office, and `log` for `console.log`. One difference on purpose:
// the CURP image does not pass from task to task, as it does through OpenFn's
// state. Conductor keeps every task's input and output and shows them in its
// UI, so the first task passes the document's id only, and the Fineract task
// fetches the image from the LOS itself. A change to the rules goes into both,
// so the two engines stay comparable.

/** What the workflow's tasks need from the worker's environment. */
export const needs = ["los", "fineract"];

// Two names are the same as the identity check compares them (identity.mjs):
// accents, case, punctuation and word order aside, every word of the shorter
// is in the longer (a second surname may be missing), with at least two words.
const nameWords = (s) => (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "")
  .toUpperCase().replace(/[^A-Z ]/g, " ").split(/\s+/).filter(Boolean);
const sameName = (a, b) => {
  const [shorter, longer] = [nameWords(a), nameWords(b)].sort((x, y) => x.length - y.length);
  return shorter.length >= 2 && shorter.every((word) => longer.includes(word));
};

// Releases registration's claim when a run stops before the LOS records it,
// with the reason. Best effort: a claim that is not released expires.
async function release(los, opportunityId, claimId, reasonCode) {
  try {
    await los.request("DELETE", `/opportunities/${opportunityId}/registration/claim/${claimId}`, { query: { reason_code: reasonCode } });
  } catch (_) {
    // It expires on its own (LOS_REGISTRATION_CLAIM_SECONDS)
  }
}

// Keeps registration's claim when a run fails once its loan application may
// exist in Fineract: the opportunity stays held, but a run asked again may claim
// it, reuse the loan and record it. Best effort: a claim that is not kept still
// runs, and refuses a rerun until it expires.
async function keep(los, opportunityId, claimId, reasonCode) {
  try {
    await los.post(`/opportunities/${opportunityId}/registration/claim/${claimId}/keep`, undefined, { query: { reason_code: reasonCode } });
  } catch (_) {
    // It expires on its own (LOS_REGISTRATION_CLAIM_SECONDS)
  }
}

// Marks registration's claim pending, just before a run writes a loan
// application to Fineract (or finds an earlier run's, not recorded yet): the
// LOS then holds the opportunity with no time limit, until a registration is
// recorded or an officer reconciles it, so a run that dies from here never
// leaves the loan application unprotected. Not best effort: refused (the claim
// has ended) or unanswered, it throws, and the run writes no loan application.
async function pend(los, opportunityId, claimId) {
  try {
    await los.post(`/opportunities/${opportunityId}/registration/claim/${claimId}/pending`);
  } catch (e) {
    const detail = e && e.body && e.body.detail;
    if (e && e.statusCode === 409 && typeof detail === "string") throw new Error(`the LOS refused the loan application: ${detail}`);
    throw e;
  }
}

// An officer asks for a qualified opportunity to be registered in Fineract:
// { "opportunity_id": "<id in the LOS>" }. Three tasks, as the OpenFn jobs:
// this one claims the opportunity in the LOS, then reads it, its documents and
// events and checks it; the next creates the client, the loan application and
// a note in Fineract; the last records the Fineract ids in the LOS. The loan is
// never approved: that is Credit's, in Fineract. The LOS's registration token
// may read an opportunity, its documents and events, claim it and register it;
// nothing else.
async function readAndCheck(state, { los }) {
  const id = (state.data || {}).opportunity_id;
  const done = (decision, extra = {}) => ({ result: { decision, opportunityId: id, reasons: [], ...extra } });
  if (typeof id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) {
    return done("invalid", { reasons: [{ code: "unknown_opportunity", detail: "opportunity_id must be the id of an opportunity in the LOS" }] });
  }
  // The claim first: until the LOS records the registration or the claim is
  // released, the officer can neither move the opportunity nor change what the
  // registration compares, so nothing it writes in Fineract is left there for
  // an opportunity the LOS then refuses to register. Everything below reads the
  // opportunity under the claim. One run registers at a time: while another
  // run's claim runs, the LOS refuses this one, and nothing is written.
  let claimed;
  try {
    claimed = (await los.post(`/opportunities/${id}/registration/claim`)).data;
  } catch (e) {
    if (e.statusCode === 404) return done("invalid", { reasons: [{ code: "unknown_opportunity", detail: `no opportunity ${id}` }] });
    if (e.statusCode !== 409) throw e;
    // Only a qualified opportunity is claimed: one still qualified is another run's
    const now = (await los.get(`/opportunities/${id}`)).data;
    if (now.stage === "qualified") {
      const detail = (e.body && e.body.detail) || e.message;
      return done("in_progress", { externalId: now.external_id, stage: now.stage, reasons: [{ code: "in_progress", detail }] });
    }
    return done("not_qualified", { externalId: now.external_id, stage: now.stage });
  }
  // A read that fails under the claim releases it, then fails the task
  try {
    return await checkUnderClaim(los, id, claimed, done);
  } catch (e) {
    await release(los, id, claimed.claim_id, "error");
    throw e;
  }
}

// readAndCheck's checks, under the claim: a stop releases it, with its decision.
async function checkUnderClaim(los, id, claimed, done) {
  const opportunity = claimed.opportunity;
  const claimId = claimed.claim_id;
  const stop = async (decision, reasons) => {
    await release(los, id, claimId, decision);
    return done(decision, { externalId: opportunity.external_id, stage: opportunity.stage, reasons });
  };

  // What a loan application needs (the eligibility rules checked these,
  // but the opportunity may have been edited since)
  const missing = ["full_name", "national_id", "requested_amount", "currency", "term_months"]
    .filter((key) => opportunity[key] === null || opportunity[key] === undefined);
  if (missing.length) {
    return stop("invalid", missing.map((key) => ({ code: "missing", detail: `${key} is missing` })));
  }

  // The client's external ID is the CURP: only one the identity check
  // found valid on the opportunity's newest CURP document
  const [document] = (await los.get(`/opportunities/${id}/documents`)).data.documents.filter((d) => d.kind === "curp");
  if (!document || document.check_result !== "valid") {
    return stop("identity_not_checked", [{ code: "identity_not_checked",
      detail: document ? `the newest CURP document is ${document.check_result || "not checked"}` : "no CURP document" }]);
  }
  const read = document.extracted || {};
  if (read.curpClave !== opportunity.national_id) {
    return stop("identity_not_checked", [{ code: "identity_not_checked", detail: "the CURP changed since the document was checked" }]);
  }
  // The LOS keeps a document valid when the name is edited afterwards
  if (!sameName(read.fullName, opportunity.full_name)) {
    return stop("identity_not_checked", [{ code: "identity_not_checked", detail: "the name changed since the document was checked" }]);
  }

  // A note for Credit, from the LOS
  const events = (await los.get(`/opportunities/${id}/events`)).data.events;
  const day = (at) => String(at).slice(0, 10);
  const last = (match) => [...events].reverse().find(match);
  const eligibility = last((e) => e.actor === "eligibility" && e.action === "stage");
  const qualified = last((e) => e.action === "stage" && e.to_stage === "qualified");
  const consent = (kind) => (opportunity[`${kind}_consent_at`] ? day(opportunity[`${kind}_consent_at`]) : "none");
  const note = [
    `Registered from the LOS: opportunity ${opportunity.external_id} (channel ${opportunity.channel})`,
    `Requested: ${opportunity.requested_amount} ${opportunity.currency} over ${opportunity.term_months} months, productive use: ${opportunity.productive_use || "not given"}`,
    `Eligibility: ${eligibility ? `moved to ${eligibility.to_stage} on ${day(eligibility.at)} (eligibility)` : "not checked by the eligibility workflow"}`,
    `Identity: CURP ${read.curpClave} checked valid on ${day(document.checked_at)} (name ${read.fullName}, issued ${read.issueDate})`,
    `Qualified by: ${qualified ? `${qualified.actor} on ${day(qualified.at)}` : "unknown"}`,
    `Consents: bureau ${consent("bureau")}, SAT ${consent("sat")}, contact ${consent("contact")}`,
    `Identity document: attached to the client (LOS document ${document.id})`,
  ].join("\n");
  // The document the identity check found valid, for the client's documents:
  // its id only (the next task fetches the image), never the image itself
  return { opportunity, note, document: { id: document.id, contentType: document.content_type, curp: read.curpClave,
    checkedOn: day(document.checked_at) }, claimId };
}

// The client (external ID: the CURP), its identity document (the CURP image the
// identity check found valid), the loan application (external ID: the
// opportunity's) and a note for Credit, in that order. A rerun reuses what
// exists, so a run that stopped half way can be asked again. What exists is
// checked before anything is written: anything that does not match (a closed
// client, a client with another name, a loan that differs or is another
// client's, a mobile number another client has) goes to a person
// (needs_review), and nothing is created or changed in Fineract.
// Never approves: agent-registration may not (fineract-rbac.json). A run that
// stops here releases the LOS's claim first. Before a loan application can
// exist for the opportunity (it is found, or its request is about to be sent),
// the run marks its claim pending, which holds the opportunity until a
// registration is recorded or an officer reconciles it. One that fails releases
// the claim only while no loan application can exist; once one may, it keeps
// the claim, so it cannot be discarded with the loan pending in Fineract. A
// rerun may claim it, reuse the loan and record it.
async function registerInFineract(state, ctx) {
  if (state.result) return state;
  const { opportunity, claimId } = state;
  const progress = { loanMayExist: false };
  let written;
  try {
    written = await writeToFineract(state, ctx, progress);
  } catch (e) {
    if (progress.loanMayExist) await keep(ctx.los, opportunity.id, claimId, "error");
    else await release(ctx.los, opportunity.id, claimId, "error");
    throw e;
  }
  if (written.result) {
    await release(ctx.los, opportunity.id, claimId, written.result.decision);
    return written;
  }
  // The claim stays: recording the registration, in the last task, ends it
  return written;
}

async function writeToFineract(state, { los, fineract }, progress) {
  const cfg = await fineract.settings();
  const { opportunity, note, document } = state;
  // The image, from the LOS, before anything is created in Fineract (as the
  // OpenFn job reads it in the step before); kept in this task only
  const image = (await los.get(`/opportunities/${opportunity.id}/documents/${document.id}/content`, { parseAs: "base64" })).data;
  const opts = { headers: { "Fineract-Platform-TenantId": cfg.tenantId || "default" } };
  const productId = Number(cfg.productId || 1);
  const idOf = (v) => (v && typeof v === "object" ? v.id : v);
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December"];
  const fmt = (d) => `${String(d.getDate()).padStart(2, "0")} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
  const dates = { locale: "en", dateFormat: "dd MMMM yyyy" };
  const today = fmt(new Date());
  const find = async (path) => {
    try {
      return (await fineract.get(path, opts)).data;
    } catch (e) {
      if (e.statusCode === 404) return null;
      throw e;
    }
  };
  const stop = (decision, reasons) => ({ result: { decision, opportunityId: opportunity.id,
    externalId: opportunity.external_id, stage: opportunity.stage, reasons } });
  // Once a loan application may exist, the claim is pending (pend above):
  // marked once, before loanMayExist, so a refusal leaves it false and the
  // claim is released
  const loanMayExist = async () => {
    if (progress.loanMayExist) return;
    await pend(los, opportunity.id, state.claimId);
    progress.loanMayExist = true;
  };
  // Fineract allows one client per mobile number: a new client with one that
  // another client has is refused (HTTP 403, error.msg.client.duplicate.mobileNo)
  const phoneInUse = (e) => {
    let body = e && e.body;
    if (typeof body === "string") {
      try { body = JSON.parse(body); } catch (_) { body = null; }
    }
    if (!e || e.statusCode !== 403 || !body || typeof body !== "object") return false;
    const code = "error.msg.client.duplicate.mobileNo";
    return body.userMessageGlobalisationCode === code
      || (Array.isArray(body.errors) && body.errors.some((x) => x && x.userMessageGlobalisationCode === code));
  };
  // The client that has the number, by id and account only: that person's
  // details stay in Fineract, for the officer to open there. The search also
  // matches names and external IDs, so only a row whose mobile number is this
  // one names a client.
  const phoneOwner = async (phone) => {
    try {
      const found = (await fineract.get(`/search?query=${encodeURIComponent(phone)}&resource=clients&exactMatch=true`,
        { ...opts, timeout: 15000 })).data || [];
      const owner = found.find((r) => r.entityType === "CLIENT" && String(r.entityMobileNo || "") === phone);
      return owner ? `Fineract client ${owner.entityId} (account ${owner.entityAccountNo})` : "another Fineract client";
    } catch (e) {
      return "another Fineract client";
    }
  };

  // The product still fits: the amount is never changed to fit it
  const product = (await fineract.get(`/loanproducts/${productId}`, opts)).data;
  const amount = Number(opportunity.requested_amount);
  const term = opportunity.term_months;
  const reasons = [];
  const currency = product.currency && product.currency.code;
  if (opportunity.currency !== currency) {
    reasons.push({ code: "currency_not_offered", detail: `currency ${opportunity.currency} not offered (${currency})` });
  }
  if ((product.minPrincipal != null && amount < product.minPrincipal) || (product.maxPrincipal != null && amount > product.maxPrincipal)) {
    reasons.push({ code: "amount_out_of_range", detail: `amount ${opportunity.requested_amount} outside the product's ${product.minPrincipal} to ${product.maxPrincipal}` });
  }
  const monthly = idOf(product.repaymentFrequencyType) === 2 && (product.repaymentEvery || 1) === 1;
  if (!monthly) {
    reasons.push({ code: "product_not_monthly", detail: "the product does not repay monthly, so the term cannot be its repayments" });
  } else if ((product.minNumberOfRepayments != null && term < product.minNumberOfRepayments) ||
      (product.maxNumberOfRepayments != null && term > product.maxNumberOfRepayments)) {
    reasons.push({ code: "term_out_of_range", detail: `term ${term} months outside the product's ${product.minNumberOfRepayments} to ${product.maxNumberOfRepayments}` });
  }
  if (reasons.length) return stop("invalid", reasons);

  // The client, by CURP: a returning applicant's is reused while it is active
  // (or pending, activated below) and has the opportunity's name. A name that
  // differs goes to a person, who compares the two; the detail names the
  // client by account only, as the names stay in Fineract and the LOS.
  const clientPath = `/clients/external-id/${encodeURIComponent(opportunity.national_id)}`;
  const client = await find(clientPath);
  const clientStatus = client && (client.status || {}).code;
  if (client) {
    if (clientStatus !== "clientStatusType.pending" && clientStatus !== "clientStatusType.active") {
      return stop("needs_review", [{ code: "client_not_active",
        detail: `client ${client.accountNo} with this CURP is ${String((client.status || {}).value).toLowerCase()}` }]);
    }
    const clientName = client.displayName || [client.firstname, client.middlename, client.lastname].filter(Boolean).join(" ");
    if (!sameName(clientName, opportunity.full_name)) {
      return stop("needs_review", [{ code: "client_name_mismatch",
        detail: `client ${client.accountNo} with this CURP has another name in Fineract` }]);
    }
  }

  // The loan application, by the opportunity's external ID: reused only
  // while it still is this opportunity's application, of the client found by
  // CURP (with no client found, it is another client's)
  const loan = await find(`/loans/external-id/${encodeURIComponent(opportunity.external_id)}`);
  if (loan) {
    const loanStatus = loan.status || {};
    const open = loanStatus.pendingApproval || loanStatus.waitingForDisbursal || loanStatus.active;
    if (!client || loan.clientId !== client.id || Number(loan.principal) !== amount || loan.numberOfRepayments !== term || !open) {
      return stop("needs_review", [{ code: "loan_conflict",
        detail: `loan ${loan.accountNo} with this external ID is ${String(loanStatus.value).toLowerCase()}, principal ${loan.principal}, ${loan.numberOfRepayments} repayments, client ${loan.clientId}` }]);
    }
    // An earlier run's loan, not recorded yet: from here the claim is pending,
    // and a failure keeps it
    await loanMayExist();
  }

  // Everything checked: the client, activated or created
  let clientId;
  if (client) {
    if (clientStatus === "clientStatusType.pending") {
      await fineract.post(`/clients/${client.id}?command=activate`, { activationDate: today, ...dates }, opts);
    }
    clientId = client.id;
  } else {
    // Mexican names end in two surnames: "María José López García" is
    // María José / López García; with two words, the second is the surname
    const words = opportunity.full_name.trim().split(/\s+/);
    const surnames = words.length >= 3 ? 2 : 1;
    try {
      clientId = (await fineract.post("/clients", {
        officeId: Number(cfg.officeId || 1),
        firstname: words.length > 1 ? words.slice(0, -surnames).join(" ") : words[0],
        lastname: words.length > 1 ? words.slice(-surnames).join(" ") : "NA",
        legalFormId: 1,
        active: true,
        activationDate: today,
        externalId: opportunity.national_id,
        ...(opportunity.email ? { emailAddress: opportunity.email } : {}),
        ...(opportunity.phone ? { mobileNo: opportunity.phone } : {}),
        ...dates,
      }, opts)).data.clientId;
    } catch (e) {
      if (!phoneInUse(e)) throw e;
      return stop("needs_review", [{ code: "phone_in_use",
        detail: `mobile number ${opportunity.phone} already belongs to ${await phoneOwner(opportunity.phone)}; Fineract allows one client per mobile number` }]);
    }
  }

  // The identity document the check found valid, on the client, once per LOS
  // document. The multipart body is built here, as in the OpenFn job: name,
  // description, then the file itself.
  const tag = `LOS document ${document.id}`;
  const attached = (await fineract.get(`/clients/${clientId}/documents`, opts)).data || [];
  if (!attached.some((d) => String(d.description || "").includes(tag))) {
    const boundary = `----los-${Math.random().toString(16).slice(2)}${Date.now().toString(16)}`;
    const field = (name, value) => `--${boundary}\r\nContent-Disposition: form-data; name="${name}"\r\n\r\n${value}\r\n`;
    // The LOS document's id makes the name unique: Fineract's S3 store
    // keys files by client and name, so a returning applicant's second
    // image would otherwise replace the first.
    const filename = `curp-${document.curp}-${document.id}.${document.contentType === "image/png" ? "png" : "jpg"}`;
    const body = Buffer.concat([
      Buffer.from(field("name", `CURP ${document.curp}`)
        + field("description", `Identity document checked valid on ${document.checkedOn}; ${tag}`)
        + `--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="${filename}"\r\n`
        + `Content-Type: ${document.contentType}\r\n\r\n`),
      Buffer.from(image, "base64"),
      Buffer.from(`\r\n--${boundary}--\r\n`),
    ]);
    await fineract.post(`/clients/${clientId}/documents`, body,
      { headers: { ...opts.headers, "Content-Type": `multipart/form-data; boundary=${boundary}` } });
  }

  // The loan application: the one checked above, or a new one
  let loanId;
  await loanMayExist();
  if (loan) {
    loanId = loan.id;
  } else {
    loanId = (await fineract.post("/loans", {
      clientId,
      productId,
      principal: amount,
      loanTermFrequency: term,
      loanTermFrequencyType: 2,
      numberOfRepayments: term,
      repaymentEvery: 1,
      repaymentFrequencyType: 2,
      interestRatePerPeriod: product.interestRatePerPeriod,
      amortizationType: idOf(product.amortizationType) ?? 1,
      interestType: idOf(product.interestType) ?? 0,
      interestCalculationPeriodType: idOf(product.interestCalculationPeriodType) ?? 1,
      transactionProcessingStrategyCode: product.transactionProcessingStrategyCode || "mifos-standard-strategy",
      // Credit can change it before approving
      expectedDisbursementDate: fmt(new Date(Date.now() + 7 * 24 * 60 * 60 * 1000)),
      submittedOnDate: today,
      loanType: "individual",
      externalId: opportunity.external_id,
      ...dates,
    }, opts)).data.loanId;
  }

  // The note for Credit, once
  const marker = note.split("\n")[0];
  const notes = (await fineract.get(`/loans/${loanId}/notes`, opts)).data || [];
  if (!notes.some((n) => String(n.note || "").startsWith(marker))) {
    await fineract.post(`/loans/${loanId}/notes`, { note }, opts);
  }
  return { opportunity, clientId, loanId, claimId: state.claimId };
}

// Moves the opportunity to registered with the Fineract ids, sending the
// fields the application was made from, which also ends the claim. Under the
// claim they cannot have changed; the LOS still refuses (409) if they did (a
// claim that expired), and the task fails; asked again, the loan check above
// sends it to a person. The same ids again change nothing, so a rerun after a
// lost reply is safe. A recording that fails keeps the claim: the loan is in
// Fineract, so the opportunity must not move until a rerun records it, or the
// claim expires.
async function recordRegistration(state, { los, log }) {
  if (state.result) {
    // The decision and reason codes only: a reason's detail can hold the
    // applicant's data, such as a mobile number
    log("registration", state.result.decision, (state.result.reasons || []).map((r) => r.code).join(",") || "-");
    return state.result;
  }
  const { opportunity, clientId, loanId, claimId } = state;
  const compared = {};
  for (const key of ["national_id", "full_name", "requested_amount", "currency", "term_months"]) compared[key] = opportunity[key];
  let registered;
  try {
    registered = (await los.post(`/opportunities/${opportunity.id}/registration`,
      { fineract_client_id: clientId, fineract_loan_id: loanId, compared })).data;
  } catch (e) {
    await keep(los, opportunity.id, claimId, "error");
    throw e;
  }
  log("registration", opportunity.external_id, "client", clientId, "loan", loanId);
  return { decision: "registered", opportunityId: opportunity.id, externalId: opportunity.external_id,
    stage: registered.stage, clientId, loanId, reasons: [] };
}

/** The workflow's tasks, by Conductor task name, in the order they run. */
export const tasks = {
  registration_read_and_check: readAndCheck,
  registration_register_in_fineract: registerInFineract,
  registration_record_registration: recordRegistration,
};
