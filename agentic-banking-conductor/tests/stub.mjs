// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
//
// A stand-in HTTP service for the tests (the LOS, Conductor, Fineract):
// answers with a handler and records every request it gets.
import { createServer } from "node:http";

/**
 * @param {(req: {method, path, query, headers, body, raw}) => [number, any] | Promise<[number, any]>} handler
 *   `body` is the parsed JSON, or undefined when the request had none or was
 *   not JSON (a multipart upload); `raw` is the bytes as sent. The handler
 *   answers a JSON value, a string (text/plain) or a Buffer (bytes).
 * @returns {Promise<{url: string, requests: object[], close: () => Promise<void>}>}
 */
export async function stub(handler) {
  const requests = [];
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const raw = Buffer.concat(chunks);
    let body;
    try {
      body = raw.length ? JSON.parse(raw.toString("utf8")) : undefined;
    } catch {
      body = undefined;
    }
    const url = new URL(req.url, "http://stub");
    // `at`: when it came, to order requests to two stubs
    const request = { method: req.method, path: url.pathname, query: Object.fromEntries(url.searchParams),
      headers: req.headers, body, raw, at: process.hrtime.bigint() };
    requests.push(request);
    const [status, answer] = await handler(request);
    if (Buffer.isBuffer(answer)) {
      res.writeHead(status, { "content-type": "application/octet-stream" });
      res.end(answer);
    } else if (typeof answer === "string") {
      res.writeHead(status, { "content-type": "text/plain" });
      res.end(answer);
    } else {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(answer ?? null));
    }
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return {
    url: `http://127.0.0.1:${server.address().port}`,
    requests,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}
