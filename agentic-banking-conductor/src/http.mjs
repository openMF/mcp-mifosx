// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The HTTP plumbing the workers share: a small client for one service (the
// LOS, Fineract, Ollama, an agent's runner) that answers like OpenFn's
// language-http, so the jobs' code ports unchanged: `(await los.get(path)).data`,
// and an error carrying `statusCode` and the parsed `body` when the service
// answers with an error status.
import { Agent, fetch as undiciFetch } from "undici";

export class HttpError extends Error {
  constructor(method, path, statusCode, body) {
    // The path only: query strings and bodies can carry personal data, and
    // this message becomes the task's reason for failing, shown in Conductor.
    // An external ID in the path is a CURP or a lead's id: left out too.
    super(`${method} ${path.replace(/(\/external-id\/)[^/]+/g, "$1…")} answered ${statusCode}`);
    this.name = "HttpError";
    this.statusCode = statusCode;
    this.body = body;
  }
}

// undici's own timeouts, off: each request has its own limit (and the task's
// deadline), enforced with an AbortSignal. Left at their defaults, they end a
// request after 300 s without response headers, or between two chunks of
// its body, whatever its limit: a vision model's read answers only when it is
// done, after up to 9 minutes. language-http sets both to the request's
// timeout instead, which comes to the same.
export const TRANSPORT_TIMEOUTS = { headersTimeout: 0, bodyTimeout: 0 };
const PLAIN = new Agent(TRANSPORT_TIMEOUTS);

/**
 * A client for one service.
 *
 * @param {string} baseUrl  e.g. http://los:8000, or with a path:
 *   https://fineract:8443/fineract-provider/api/v1 (a request's path is
 *   appended to it, as language-http does)
 * @param {object} [options]
 * @param {Record<string, string>} [options.headers]  sent with every request (a bearer token)
 * @param {number} [options.timeoutMs]  per request (default 60 s)
 * @param {AbortSignal} [options.signal]  the task's deadline: aborts any request
 *   still running when it fires, so a job's calls together cannot outlast it
 * @param {typeof fetch} [options.fetchImpl]  the fetch to use (default: undici's)
 * @param {object} [options.dispatcher]  passed to fetchImpl (an undici Agent;
 *   default: one without undici's own timeouts)
 *
 * A request takes `query`, `headers`, `timeoutMs` (or language-http's
 * `timeout`), and `parseAs: "base64"` for a binary answer. A body that is a
 * Buffer or a string is sent as it is (with the request's own content-type);
 * anything else as JSON.
 */
export function client(baseUrl, { headers = {}, timeoutMs = 60_000, signal, fetchImpl = undiciFetch, dispatcher = PLAIN } = {}) {
  const base = baseUrl.replace(/\/+$/, "");
  async function request(method, path, { query, body, headers: extra, timeoutMs: ms, timeout, parseAs } = {}) {
    signal?.throwIfAborted();
    const url = new URL(base + path);
    for (const [key, value] of Object.entries(query || {})) {
      if (value !== undefined && value !== null) url.searchParams.set(key, String(value));
    }
    const limit = AbortSignal.timeout(ms ?? timeout ?? timeoutMs);
    const init = { method, headers: { accept: "application/json", ...headers, ...extra },
      signal: signal ? AbortSignal.any([limit, signal]) : limit };
    if (dispatcher) init.dispatcher = dispatcher;
    if (body !== undefined) {
      if (typeof body === "string" || body instanceof Uint8Array) {
        init.body = body;
      } else {
        init.body = JSON.stringify(body);
        init.headers["content-type"] = "application/json";
      }
    }
    const response = await fetchImpl(url, init);
    let data;
    if (parseAs === "base64" && response.ok) {
      data = Buffer.from(await response.arrayBuffer()).toString("base64");
    } else {
      const text = await response.text();
      data = text;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch {
          // Not JSON: keep the text
        }
      } else {
        data = null;
      }
    }
    if (!response.ok) throw new HttpError(method, url.pathname, response.status, data);
    return { status: response.status, data };
  }
  return {
    get: (path, options) => request("GET", path, options),
    post: (path, body, options) => request("POST", path, { ...options, body }),
    put: (path, body, options) => request("PUT", path, { ...options, body }),
    patch: (path, body, options) => request("PATCH", path, { ...options, body }),
    request,
  };
}

/** A client that sends `Authorization: Bearer <token>`, as language-http does with `access_token`. */
export function bearerClient(baseUrl, token, options = {}) {
  return client(baseUrl, { ...options, headers: { ...(options.headers || {}), authorization: `Bearer ${token}` } });
}

// Fineract's self-signed certificate is accepted only by the Fineract client,
// through this agent: every other call (the LOS, Conductor) still checks TLS
const SELF_SIGNED = new Agent({ ...TRANSPORT_TIMEOUTS, connect: { rejectUnauthorized: false } });

// The loan product's id, by base URL, tenant and short name: looked up once
// per worker process
const productIds = new Map();

/**
 * A client for Fineract, signed in as one service user with basic auth, as
 * language-http does with `username` and `password`. Its `settings()` answer
 * what the OpenFn jobs read from their credential: the tenant, the loan
 * product's id (found by its short name, as the bootstrap finds it) and the
 * office.
 */
export function fineractClient(baseUrl, { username, password, tenant = "default", officeId = 1,
  productShortName = "AGPL", skipTlsVerify = false, ...options }) {
  const basic = Buffer.from(`${username}:${password}`).toString("base64");
  const fineract = client(baseUrl, {
    ...options,
    headers: { ...(options.headers || {}), authorization: `Basic ${basic}` },
    ...(skipTlsVerify ? { fetchImpl: undiciFetch, dispatcher: SELF_SIGNED } : {}),
  });
  fineract.settings = async () => {
    const key = `${baseUrl}|${tenant}|${productShortName}`;
    if (!productIds.has(key)) {
      const products = (await fineract.get("/loanproducts", { headers: { "Fineract-Platform-TenantId": tenant } })).data;
      const product = Array.isArray(products) && products.find((p) => p.shortName === productShortName);
      if (!product) throw new Error(`no loan product ${productShortName} in Fineract (the bootstrap creates it)`);
      productIds.set(key, product.id);
    }
    return { tenantId: tenant, productId: productIds.get(key), officeId };
  };
  return fineract;
}
