// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// Workflow opportunity_identity: ported from the OpenFn jobs of
// opportunity-identity (agentic-banking-openfn/openfn/project.yaml). The rules
// are the jobs', unchanged; only the plumbing differs: `los` and `ollama`
// clients for language-http's `get` and `post` with each job's credential,
// `ollama.visionModel` for the "ollama" credential's model, and `log` for
// `console.log`. One difference on purpose: the CURP image does not pass from
// task to task, as it does through OpenFn's state. Conductor keeps every task's
// input and output and shows them in its UI, so the first task passes the
// document's id only, and the vision task fetches the image from the LOS
// itself. A change to the rules goes into both, so the two engines stay comparable.

/** What the workflow's tasks need from the worker's environment. */
export const needs = ["los", "ollama"];

// An officer has uploaded the applicant's CURP constancia to the LOS and asks
// for it to be checked: { "opportunity_id": "<id in the LOS>" }. The entry
// answers at once, because a vision model on CPU takes minutes: the result is
// kept on the document in the LOS (GET /opportunities/{id}/documents). Three
// tasks, as the OpenFn jobs: this one finds the newest CURP document, the next
// reads it with the vision model, the last applies the rules and records the
// result in the LOS. The LOS's identity token may read an opportunity and its
// documents, record a check, and move it from documents to assessing or paused.
async function readDocument(state, { los }) {
  const id = (state.data || {}).opportunity_id;
  const done = (decision, extra = {}) => ({ result: { decision, opportunityId: id, ...extra } });
  if (typeof id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id)) {
    return done("invalid", { errors: ["opportunity_id must be the id of an opportunity in the LOS"] });
  }
  let opportunity;
  try {
    opportunity = (await los.get(`/opportunities/${id}`)).data;
  } catch (e) {
    if (e.statusCode === 404) return done("invalid", { errors: [`no opportunity ${id}`] });
    throw e;
  }
  if (opportunity.stage !== "documents") return done("not_documents", { stage: opportunity.stage });
  const [document] = (await los.get(`/opportunities/${id}/documents`)).data.documents.filter((d) => d.kind === "curp");
  if (!document) return done("no_document", { stage: opportunity.stage });
  // The document's id only: the next task fetches the image itself
  return { opportunity, document: { id: document.id } };
}

// The vision model reads the CURP constancia, with the loan flow's prompt and
// field extraction (Process Documents (CURP vision) in Loan Submit; keep the
// two in step). What it read is untrusted data: the next task's rules decide.
// The image is fetched here and dropped here, so no task's output holds it.
async function readCurp(state, { los, ollama, log }) {
  if (state.result) return state;
  const { visionModel } = ollama;
  const image = (await los.get(`/opportunities/${state.opportunity.id}/documents/${state.document.id}/content`,
    { parseAs: "base64" })).data;

  const VISION_PROMPT = [
    "You are a document specialist for Mexican CURP constancias issued by RENAPO.",
    "Extract the fields from the image and return ONLY a valid JSON object. Do not include markdown formatting, explanations, or thinking tags.",
    "",
    "{",
    '  "curpClave": "18-character code",',
    '  "fullName": "Full name as printed on document",',
    '  "registrationEntity": "State of registration",',
    '  "issueDate": "YYYY-MM-DD",',
    '  "civilRegistryVerified": true,',
    '  "confidence": 0.95',
    "}",
    "",
    'IMPORTANT: Set "civilRegistryVerified" to true ONLY if the document explicitly contains BOTH phrases: "CURP Certificada" AND "verificada con el Registro Civil".',
  ].join("\n");

  const CURP_CLAVE = /\b([A-Z]{4}\d{6}[HM][A-Z]{5}[0-9A-Z]\d)\b/;
  const MONTHS_ES = { enero: 1, febrero: 2, marzo: 3, abril: 4, mayo: 5, junio: 6, julio: 7, agosto: 8,
    septiembre: 9, setiembre: 9, octubre: 10, noviembre: 11, diciembre: 12 };
  const firstText = (o, ...keys) => {
    for (const k of keys) {
      const v = o && o[k];
      if (v != null && String(v).trim() && String(v).toLowerCase() !== "null") return String(v);
    }
    return null;
  };
  const extract = (raw) => {
    const cleaned = raw.replace(/<think>[\s\S]*?<\/think>/g, " ").replace(/```(?:json)?/g, " ").trim();
    const doc = { type: "CURP" };
    try {
      const json = JSON.parse(cleaned.slice(cleaned.indexOf("{"), cleaned.lastIndexOf("}") + 1));
      const clave = firstText(json, "curpClave", "curp", "clave", "claveCurp", "CURP");
      if (clave) doc.curpClave = clave.toUpperCase().replace(/\s+/g, "");
      const name = firstText(json, "fullName", "nombre", "name", "nombreCompleto");
      if (name) doc.fullName = name.trim().toUpperCase();
      doc.registrationEntity = firstText(json, "registrationEntity", "entidad", "entidadRegistro");
      const issue = firstText(json, "issueDate", "fechaEmision", "fecha", "date");
      if (issue && /^\d{4}-\d{2}-\d{2}/.test(issue.trim())) doc.issueDate = issue.trim().slice(0, 10);
      // The model's own true or false stands: the phrases below decide only
      // without one (its answer may quote them from the prompt)
      if (typeof json.civilRegistryVerified === "boolean") doc.civilRegistryVerified = json.civilRegistryVerified;
      if (json.confidence != null) doc.confidence = Number(json.confidence);
    } catch (e) {
      log("Vision JSON parse failed, using text fallbacks:", e.message);
    }
    // Text fallbacks (the model sometimes answers in prose)
    const upper = cleaned.toUpperCase();
    if (!doc.curpClave) {
      const m = upper.replace(/\s+/g, "").match(CURP_CLAVE) || upper.match(CURP_CLAVE);
      if (m) doc.curpClave = m[1];
    }
    if (!doc.fullName) {
      const m = upper.match(/NOMBRE\s*:?\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{4,80})/);
      if (m) doc.fullName = m[1].replace(/\s+/g, " ").trim();
    }
    if (!doc.issueDate) {
      const m = cleaned.match(/(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})/i);
      const month = m && MONTHS_ES[m[2].toLowerCase()];
      if (month) doc.issueDate = `${m[3]}-${String(month).padStart(2, "0")}-${m[1].padStart(2, "0")}`;
    }
    if (typeof doc.civilRegistryVerified !== "boolean") {
      doc.civilRegistryVerified = /CURP\s+Certificada/i.test(cleaned) && /verificada\s+con\s+el\s+Registro\s+Civil/i.test(cleaned);
    }
    return doc;
  };

  // On a CPU, reading the image takes most of the time: about 4 to 7 minutes
  // on 8 cores (seconds with a GPU). 540 s is within the task's limit (600 s).
  // The answer is about 100 tokens: 256 stops a model that rambles on an odd
  // image, and a cut answer is read as unreadable.
  const started = Date.now();
  const res = await ollama.post("/api/chat", {
    model: visionModel,
    messages: [{ role: "user", content: VISION_PROMPT, images: [image] }],
    stream: false,
    think: false,
    options: { temperature: 0.1, num_predict: 256 },
  }, { timeout: 540000 });
  const message = (res.data && res.data.message) || {};
  const extracted = extract(String(message.content || message.thinking || (res.data && res.data.response) || ""));
  const seconds = Math.round((Date.now() - started) / 1000);
  log("identity", state.opportunity.external_id, "read by", visionModel, "in", seconds, "s");
  return { opportunity: state.opportunity, document: state.document, extracted, visionModel, seconds };
}

// The rules, on what the vision model read (the loan flow's checks, against
// the opportunity instead of an application), in order:
//   1. No CURP clave in its format, or no name: unreadable, another document
//      is needed (request_document)
//   2. Another CURP or another name than the opportunity's: the document may
//      be someone else's, paused for a person (document_mismatch)
//   3. Not certified ("CURP Certificada: verificada con el Registro Civil"),
//      no issue date, or issued more than 30 days ago (request_document)
//   Otherwise: valid, on to assessing
// One request records the result on the document and makes its move, in one
// transaction; with request_document the opportunity stays in documents for
// the applicant's next upload. The LOS refuses (409) a check that no longer
// applies (a newer upload, or a CURP or name edited while the model read):
// the task fails, and the officer asks again. Retrying this step alone
// repeats the same check, which then changes nothing.
async function recordCheck(state, { los, log }) {
  if (state.result) {
    log("identity", JSON.stringify(state.result));
    return state.result;
  }
  const { opportunity, document, extracted } = state;
  // The loan flow's limit for a constancia's age.
  const MAX_ISSUE_AGE_DAYS = 30;
  const CURP_FORMAT = /^[A-Z]{4}\d{6}[HM][A-Z]{5}[0-9A-Z]\d$/;
  const words = (s) => (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "")
    .toUpperCase().replace(/[^A-Z ]/g, " ").split(/\s+/).filter(Boolean);
  // Every word of the shorter name is in the longer one, in any order (a
  // second surname may be missing); at least two words to compare.
  const sameName = (a, b) => {
    const [shorter, longer] = [words(a), words(b)].sort((x, y) => x.length - y.length);
    return shorter.length >= 2 && shorter.every((word) => longer.includes(word));
  };

  const reasons = [];
  let result;
  if (!extracted.curpClave || !CURP_FORMAT.test(extracted.curpClave) || !extracted.fullName) {
    reasons.push({ code: "unreadable", detail: "no CURP clave in its format, or no name, could be read from the image" });
    result = "request_document";
  } else {
    if (extracted.curpClave !== String(opportunity.national_id || "").toUpperCase()) {
      reasons.push({ code: "curp_mismatch", detail: "the CURP on the document is not the opportunity's" });
    }
    if (!sameName(extracted.fullName, opportunity.full_name)) {
      reasons.push({ code: "name_mismatch", detail: "the name on the document is not the opportunity's" });
    }
    const mismatch = reasons.length > 0;
    if (extracted.civilRegistryVerified !== true) {
      reasons.push({ code: "not_certified", detail: "no 'CURP Certificada: verificada con el Registro Civil'" });
    }
    // A calendar date only: Date.parse turns 2026-11-31 into December 1
    const issued = extracted.issueDate ? Date.parse(`${extracted.issueDate}T00:00:00Z`) : NaN;
    const calendarDate = Number.isFinite(issued) && new Date(issued).toISOString().slice(0, 10) === extracted.issueDate;
    const age = calendarDate ? Math.floor((Date.now() - issued) / 86400000) : NaN;
    if (Number.isNaN(age) || age < 0) {
      reasons.push({ code: "issue_date_unreadable", detail: !extracted.issueDate ? "no issue date could be read"
        : !calendarDate ? `issue date ${extracted.issueDate} is not a calendar date` : `issue date ${extracted.issueDate} is in the future` });
    } else if (age > MAX_ISSUE_AGE_DAYS) {
      reasons.push({ code: "expired", detail: `issued ${age} days ago (at most ${MAX_ISSUE_AGE_DAYS})` });
    }
    result = mismatch ? "document_mismatch" : reasons.length ? "request_document" : "valid";
  }

  // What the model read, within the LOS's limits
  const kept = {};
  for (const [key, value] of Object.entries(extracted)) {
    kept[key] = typeof value === "string" ? value.slice(0, 200) : Number.isNaN(value) ? null : value;
  }
  const compared = { national_id: opportunity.national_id, full_name: opportunity.full_name };
  const after = (await los.post(`/opportunities/${opportunity.id}/documents/${document.id}/check`,
    { result, reasons, extracted: kept, compared })).data.opportunity;
  const decision = { valid: "advance", request_document: "request_document", document_mismatch: "document_mismatch" }[result];
  log("identity", opportunity.external_id, decision, reasons.map((r) => r.code).join(","));
  return {
    decision,
    opportunityId: opportunity.id,
    externalId: opportunity.external_id,
    documentId: document.id,
    stage: after.stage,
    reasons,
    visionModel: state.visionModel,
    seconds: state.seconds,
  };
}

/** The workflow's tasks, by Conductor task name, in the order they run. */
export const tasks = {
  identity_read_document: readDocument,
  identity_read_curp: readCurp,
  identity_record_check: recordCheck,
};
