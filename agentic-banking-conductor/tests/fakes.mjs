// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// Stand-ins for the eligibility, registration, identity and assessment tests:
// a Fineract with the loan product, clients, loans, documents and notes those
// jobs read and create, and an LOS with opportunities, their documents (and
// images), events, checks, assessments and registration. Both check the
// caller's credentials.
import { randomUUID } from "node:crypto";

import { stub } from "./stub.mjs";

export const FINERACT_BASE = "/fineract-provider/api/v1";
export const FINERACT_USER = { username: "agent-test", password: "secret-password" };
export const LOS_TOKEN = "los-test-token";
export const PRODUCT_ID = 7;

/** The loan product as Fineract answers it: USD 1,000 to 100,000, 1 to 60 monthly repayments. */
export function product(overrides = {}) {
  return {
    id: PRODUCT_ID, shortName: "AGPL", name: "Agentic Personal Loan", currency: { code: "USD" },
    minPrincipal: 1000, maxPrincipal: 100000, minNumberOfRepayments: 1, maxNumberOfRepayments: 60,
    repaymentFrequencyType: { id: 2, value: "Months" }, repaymentEvery: 1, interestRatePerPeriod: 2,
    amortizationType: { id: 1 }, interestType: { id: 0 }, interestCalculationPeriodType: { id: 1 },
    transactionProcessingStrategyCode: "mifos-standard-strategy", ...overrides,
  };
}

/** A Fineract with one loan product; `state` holds what it knows and what was sent to it. */
export async function fakeFineract() {
  const state = { products: [product()], clients: [], loans: [], documents: {}, notes: {}, uploads: [], nextId: 100,
    fail: new Set() };
  const basic = `Basic ${Buffer.from(`${FINERACT_USER.username}:${FINERACT_USER.password}`).toString("base64")}`;
  const server = await stub(({ method, path, query, headers, body, raw }) => {
    if (headers.authorization !== basic) return [401, { developerMessage: "unauthorized" }];
    if (headers["fineract-platform-tenantid"] !== "default") return [400, { developerMessage: "no tenant" }];
    if (!path.startsWith(FINERACT_BASE)) return [404, {}];
    const p = path.slice(FINERACT_BASE.length);
    // A call a test makes fail ("POST /loans/<id>/notes")
    if (state.fail.has(`${method} ${p}`)) return [500, { developerMessage: "failing on purpose" }];
    let m;
    if (method === "GET" && p === "/loanproducts") return [200, state.products];
    if (method === "GET" && (m = /^\/loanproducts\/(\d+)$/.exec(p))) {
      const found = state.products.find((x) => x.id === Number(m[1]));
      return found ? [200, found] : [404, {}];
    }
    if (method === "GET" && (m = /^\/clients\/external-id\/([^/]+)(\/accounts)?$/.exec(p))) {
      const client = state.clients.find((c) => c.externalId === decodeURIComponent(m[1]));
      if (!client) return [404, { developerMessage: "not found" }];
      if (!m[2]) return [200, client];
      return [200, { loanAccounts: state.loans.filter((l) => l.clientId === client.id).map((l) => ({
        accountNo: l.accountNo, status: l.status, inArrears: l.inArrears === true })) }];
    }
    if (method === "POST" && p === "/clients") {
      if (body.mobileNo && state.clients.some((c) => c.mobileNo === body.mobileNo)) {
        return [403, { userMessageGlobalisationCode: "error.msg.client.duplicate.mobileNo" }];
      }
      const id = ++state.nextId;
      // Fineract's displayName: the first, middle and last names
      state.clients.push({ id, accountNo: `C${id}`, externalId: body.externalId, mobileNo: body.mobileNo,
        firstname: body.firstname, lastname: body.lastname, officeId: body.officeId,
        displayName: [body.firstname, body.middlename, body.lastname].filter(Boolean).join(" "),
        status: { code: "clientStatusType.active", value: "Active" } });
      return [200, { clientId: id, resourceId: id }];
    }
    if (method === "POST" && (m = /^\/clients\/(\d+)$/.exec(p)) && query.command === "activate") {
      const client = state.clients.find((c) => c.id === Number(m[1]));
      client.status = { code: "clientStatusType.active", value: "Active" };
      return [200, { clientId: client.id }];
    }
    if ((m = /^\/clients\/(\d+)\/documents$/.exec(p))) {
      const id = Number(m[1]);
      if (method === "GET") return [200, state.documents[id] || []];
      const text = raw.toString("latin1");
      const description = /name="description"\r\n\r\n([^\r]*)\r\n/.exec(text)?.[1];
      state.uploads.push({ clientId: id, contentType: headers["content-type"], raw, description });
      (state.documents[id] ||= []).push({ id: state.uploads.length, description });
      return [200, { resourceId: state.uploads.length }];
    }
    if (method === "GET" && (m = /^\/loans\/external-id\/([^/]+)$/.exec(p))) {
      const loan = state.loans.find((l) => l.externalId === decodeURIComponent(m[1]));
      return loan ? [200, loan] : [404, { developerMessage: "not found" }];
    }
    if (method === "POST" && p === "/loans") {
      const id = ++state.nextId;
      state.loans.push({ id, accountNo: `L${id}`, clientId: body.clientId, externalId: body.externalId,
        principal: body.principal, numberOfRepayments: body.numberOfRepayments, request: body,
        status: { value: "Submitted and pending approval", pendingApproval: true } });
      return [200, { loanId: id, resourceId: id }];
    }
    if ((m = /^\/loans\/(\d+)\/notes$/.exec(p))) {
      const id = Number(m[1]);
      if (method === "GET") return [200, state.notes[id] || []];
      (state.notes[id] ||= []).push({ note: body.note });
      return [200, { resourceId: id }];
    }
    if (method === "GET" && p === "/search") {
      return [200, state.clients.filter((c) => c.mobileNo === query.query).map((c) => ({
        entityType: "CLIENT", entityId: c.id, entityAccountNo: c.accountNo, entityMobileNo: c.mobileNo }))];
    }
    return [404, { developerMessage: `unexpected ${method} ${p}` }];
  });
  return { ...server, state, base: server.url + FINERACT_BASE };
}

/** An LOS with opportunities; `state` holds them, their documents, images and events. */
export async function fakeLos() {
  const state = { opportunities: [], documents: {}, images: {}, events: {}, registrations: [], checks: [], assessments: [],
    claims: [], releases: [], keeps: [], pendings: [], fail: new Set() };
  const server = await stub(({ method, path, query, headers, body }) => {
    if (headers.authorization !== `Bearer ${LOS_TOKEN}`) return [401, { detail: "unauthorized" }];
    // A call a test makes fail ("GET /opportunities/<id>/events")
    if (state.fail.has(`${method} ${path}`)) return [500, { detail: "failing on purpose" }];
    let m;
    const find = (id) => state.opportunities.find((o) => o.id === id);
    if (method === "GET" && (m = /^\/opportunities\/([^/]+)$/.exec(path))) {
      const found = find(m[1]);
      return found ? [200, found] : [404, { detail: "not found" }];
    }
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/stage$/.exec(path))) {
      const o = find(m[1]);
      // `compared`: the opportunity as the caller read it; refused if any of it changed since
      const changed = Object.entries(body.compared || {}).filter(([k, v]) => (o[k] ?? null) !== (v ?? null)).map(([k]) => k).sort();
      if (changed.length) return [409, { detail: `the opportunity's ${changed.join(" and ")} changed since it was read` }];
      Object.assign(o, { stage: body.stage, reason_code: body.reason_code ?? null, reason_note: body.reason_note ?? null });
      return [200, o];
    }
    if (method === "GET" && (m = /^\/opportunities\/([^/]+)\/documents$/.exec(path))) {
      return [200, { documents: state.documents[m[1]] || [] }];
    }
    if (method === "GET" && (m = /^\/opportunities\/([^/]+)\/documents\/([^/]+)\/content$/.exec(path))) {
      const image = state.images[m[2]];
      return image ? [200, image] : [404, { detail: "not found" }];
    }
    if (method === "GET" && (m = /^\/opportunities\/([^/]+)\/events$/.exec(path))) {
      return [200, { events: state.events[m[1]] || [] }];
    }
    // An identity check, with the move it calls for (valid: assessing,
    // document_mismatch: paused with the reasons, request_document: none)
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/documents\/([^/]+)\/check$/.exec(path))) {
      const o = find(m[1]);
      state.checks.push({ id: o.id, documentId: m[2], ...body });
      if (body.result === "valid") o.stage = "assessing";
      if (body.result === "document_mismatch") {
        Object.assign(o, { stage: "paused", reason_code: "document_mismatch", reason_note: body.reasons.map((r) => r.detail).join("; ") });
      }
      return [200, { document: { id: m[2], check_result: body.result }, opportunity: o }];
    }
    // An assessment, with the move it calls for (reject: paused with its first
    // reason code); the same id again changes nothing
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/assessments$/.exec(path))) {
      const o = find(m[1]);
      if (!state.assessments.some((a) => a.id === body.id)) {
        state.assessments.push({ opportunityId: o.id, ...body });
        if (body.recommendation === "reject") {
          Object.assign(o, { stage: "paused", reason_code: body.reasons[0].code, reason_note: body.reasons.map((r) => r.detail).join("; ") });
        }
      }
      return [201, { assessment: { id: body.id }, opportunity: o }];
    }
    // Registration's claims, one per run, only of a qualified opportunity, and one running at a time;
    // `live` holds those not released (nor expired, as a test sets it), `running` those not kept,
    // `pending` those whose run may have written a loan application (they hold past their time)
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/registration\/claim$/.exec(path))) {
      const o = find(m[1]);
      if (!o) return [404, { detail: "not found" }];
      if (o.stage !== "qualified") return [409, { detail: `only a qualified opportunity can be registered; this one is ${o.stage}` }];
      if (state.claims.some((c) => c.id === o.id && c.live && c.running)) {
        return [409, { detail: "another registration of this opportunity is under way, until 17:00:00 UTC or until it finishes" }];
      }
      const claim = { claim_id: randomUUID(), claimed_until: "2026-12-03T17:00:00+00:00" };
      state.claims.push({ id: o.id, claimId: claim.claim_id, live: true, running: true });
      o.registration_claimed_until = claim.claimed_until;
      return [200, { ...claim, opportunity: { ...o } }];
    }
    // A run's release: its own claim only
    if (method === "DELETE" && (m = /^\/opportunities\/([^/]+)\/registration\/claim\/([^/]+)$/.exec(path))) {
      const o = find(m[1]);
      state.releases.push({ id: o.id, claimId: m[2], reasonCode: query.reason_code ?? null });
      for (const c of state.claims) if (c.claimId === m[2]) Object.assign(c, { live: false, released: true });
      if (!state.claims.some((c) => c.id === o.id && c.live)) o.registration_claimed_until = null;
      o.registration_pending = state.claims.some((c) => c.id === o.id && c.pending && !c.released);
      return [200, o];
    }
    // A run's pending mark, just before its loan application: refused unless its claim is live and running
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/registration\/claim\/([^/]+)\/pending$/.exec(path))) {
      const o = find(m[1]);
      const c = state.claims.find((x) => x.claimId === m[2] && x.id === o.id);
      if (!c || !c.live || !c.running) {
        return [409, { detail: "this registration's claim has ended, so it may not write to Fineract: ask for the registration again" }];
      }
      if (!c.pending) state.pendings.push({ id: o.id, claimId: m[2] });
      c.pending = true;
      o.registration_pending = true;
      return [200, o];
    }
    // A run's keep: its claim still holds the opportunity, but no longer runs
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/registration\/claim\/([^/]+)\/keep$/.exec(path))) {
      const o = find(m[1]);
      state.keeps.push({ id: o.id, claimId: m[2], reasonCode: query.reason_code ?? null });
      for (const c of state.claims) if (c.claimId === m[2] && c.live) c.running = false;
      return [200, o];
    }
    if (method === "POST" && (m = /^\/opportunities\/([^/]+)\/registration$/.exec(path))) {
      const o = find(m[1]);
      state.registrations.push({ id: o.id, ...body });
      Object.assign(o, { stage: "registered", fineract_client_id: body.fineract_client_id, fineract_loan_id: body.fineract_loan_id,
        registration_claimed_until: null, registration_pending: false });
      for (const c of state.claims) if (c.id === o.id) Object.assign(c, { live: false, released: true });
      return [200, o];
    }
    return [404, { detail: `unexpected ${method} ${path}` }];
  });
  /** An opportunity as the LOS answers it. */
  const add = (fields = {}) => {
    const id = randomUUID();
    const opportunity = {
      id, external_id: `opp-${id.slice(0, 8)}`, channel: "web", stage: "qualifying",
      full_name: "María José López García", phone: "+525512345678", email: null, national_id: "LOPA800101MDFRRN09",
      requested_amount: "5000.00", currency: "USD", term_months: 12, productive_use: "A second sewing machine",
      bureau_consent_at: "2026-11-20T10:00:00Z", sat_consent_at: null, contact_consent_at: null,
      reason_code: null, reason_note: null, ...fields,
    };
    state.opportunities.push(opportunity);
    return opportunity;
  };
  /** A CURP document the identity check found valid, with its image. */
  const addCheckedDocument = (opportunity, { image = Buffer.from("\x89PNG fake image bytes"), result = "valid", curp } = {}) => {
    const document = { id: randomUUID(), kind: "curp", content_type: "image/png", check_result: result,
      checked_at: "2026-11-21T09:00:00Z",
      extracted: { curpClave: curp ?? opportunity.national_id, fullName: opportunity.full_name, issueDate: "2026-11-15" } };
    (state.documents[opportunity.id] ||= []).unshift(document);
    state.images[document.id] = image;
    return document;
  };
  return { ...server, state, add, addCheckedDocument };
}
