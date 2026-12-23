// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// The shared HTTP client: paths under a base path, raw and base64 bodies,
// language-http's options, errors without personal data, and Fineract's
// self-signed certificate accepted by the Fineract client only.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:https";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";

import { Agent, fetch as undiciFetch } from "undici";

import { bearerClient, client, fineractClient, HttpError, TRANSPORT_TIMEOUTS } from "../src/http.mjs";
import { stub } from "./stub.mjs";

let service;
before(async () => {
  service = await stub(async ({ path }) => {
    if (path.endsWith("/image")) return [200, Buffer.from([0x89, 0x50, 0x4e, 0x47, 0, 255])];
    if (path.endsWith("/slow")) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      return [200, {}];
    }
    if (path.endsWith("/missing")) return [404, { message: "not found" }];
    return [200, { ok: true }];
  });
});
after(() => service.close());

test("a path is appended to the base URL's own path, with its query, as language-http does", async () => {
  const api = client(`${service.url}/fineract-provider/api/v1/`);
  await api.get("/clients/5?command=activate", { query: { extra: "x" } });
  const [request] = service.requests.slice(-1);
  assert.equal(request.path, "/fineract-provider/api/v1/clients/5");
  assert.deepEqual(request.query, { command: "activate", extra: "x" });
});

test("undici's own 300 s timeouts are off: a request ends at its own limit, as with language-http", async () => {
  // A vision model's read answers, headers included, after up to 9 minutes
  assert.deepEqual(TRANSPORT_TIMEOUTS, { headersTimeout: 0, bodyTimeout: 0 });
  let sent;
  const api = client(service.url, { fetchImpl: (url, init) => {
    sent = init;
    return undiciFetch(url, init);
  } });
  await api.get("/anything");
  assert.ok(sent.dispatcher instanceof Agent, "the client's own agent, not the global one with its 300 s defaults");
});

test("a Buffer or string body is sent as it is, with its own content type; anything else as JSON", async () => {
  const api = client(service.url);
  const bytes = Buffer.from("--b\r\nmultipart bytes\r\n--b--\r\n");
  await api.post("/upload", bytes, { headers: { "Content-Type": "multipart/form-data; boundary=b" } });
  let [request] = service.requests.slice(-1);
  assert.ok(request.raw.equals(bytes));
  assert.equal(request.headers["content-type"], "multipart/form-data; boundary=b");
  await api.post("/json", { a: 1 });
  [request] = service.requests.slice(-1);
  assert.deepEqual([request.body, request.headers["content-type"]], [{ a: 1 }, "application/json"]);
});

test("parseAs base64 answers the bytes as base64", async () => {
  const { data } = await client(service.url).get("/image", { parseAs: "base64" });
  assert.equal(data, Buffer.from([0x89, 0x50, 0x4e, 0x47, 0, 255]).toString("base64"));
});

test("language-http's timeout option limits a request", async () => {
  await assert.rejects(client(service.url).get("/slow", { timeout: 50 }), { name: "TimeoutError" });
});

test("an error names the method, the path and the status, without an external ID", async () => {
  const api = client(`${service.url}/api`);
  await assert.rejects(api.get("/clients/external-id/LOPA800101MDFRRN09/missing"), (e) => {
    assert.ok(e instanceof HttpError);
    assert.equal(e.statusCode, 404);
    assert.equal(e.message, "GET /api/clients/external-id/…/missing answered 404");
    return true;
  });
});

test("the Fineract client signs in with basic auth, and fails clearly without the loan product", async () => {
  const fineract = fineractClient(service.url, { username: "agent-x", password: "pw", productShortName: "NONE" });
  await assert.rejects(fineract.settings(), /no loan product NONE in Fineract/);
  const [request] = service.requests.slice(-1);
  assert.equal(request.headers.authorization, `Basic ${Buffer.from("agent-x:pw").toString("base64")}`);
});

// A real HTTPS server with a self-signed certificate, made with openssl (on
// CI's runners; the test is skipped where openssl is missing)
let hasOpenssl = true;
try {
  execFileSync("openssl", ["version"], { stdio: "ignore" });
} catch {
  hasOpenssl = false;
}

test("only the Fineract client with skipTlsVerify accepts a self-signed certificate", { skip: !hasOpenssl && "no openssl" }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "self-signed-"));
  execFileSync("openssl", ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
    "-subj", "/CN=127.0.0.1", "-days", "1", "-keyout", join(dir, "key.pem"), "-out", join(dir, "cert.pem")], { stdio: "ignore" });
  const server = createServer({ key: readFileSync(join(dir, "key.pem")), cert: readFileSync(join(dir, "cert.pem")) }, (req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify([{ id: 7, shortName: "AGPL" }]));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `https://127.0.0.1:${server.address().port}`;
  try {
    const trusting = fineractClient(base, { username: "u", password: "p", skipTlsVerify: true });
    assert.equal((await trusting.settings()).productId, 7);
    const checking = fineractClient(base, { username: "u", password: "p" });
    await assert.rejects(checking.get("/loanproducts"), "without skipTlsVerify the certificate is checked");
    await assert.rejects(bearerClient(base, "token").get("/loanproducts"), "other clients always check it");
  } finally {
    server.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
