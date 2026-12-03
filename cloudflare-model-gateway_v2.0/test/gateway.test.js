import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/gateway.js";

const baseEnv = {
  DEEPSEEK_API_KEY: "deepseek-test-placeholder",
  GEMINI_API_KEY: "gemini-test-placeholder",
  UPSTREAM_TIMEOUT_MS: "10000",
  MAX_UPSTREAM_TOTAL_MS: "10000"
};

function chatRequest(model = "gemini-4-hydrogen") {
  return new Request("https://worker.test/v1/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      model,
      messages: [{ role: "user", content: "Reply with exactly: OK" }],
      max_tokens: 8
    })
  });
}

test("health only reports Worker availability", async () => {
  const response = await worker.fetch(new Request("https://worker.test/health"), {});
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { ok: true });
});

test("Gemini client errors are not retried and diagnostics are sanitized", async (t) => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return new Response(JSON.stringify({
      error: {
        code: 400,
        status: "INVALID_ARGUMENT",
        message: "api_key=unit-test-secret Bearer unit-test-token AIza12345678901234567890"
      }
    }), {
      status: 400,
      headers: { "content-type": "application/json", "x-request-id": "request-123" }
    });
  });

  const response = await worker.fetch(chatRequest(), baseEnv);
  const body = await response.json();
  assert.equal(response.status, 502);
  assert.equal(calls, 1);
  assert.equal(body.error.provider, "gemini");
  assert.equal(body.error.upstream_status, 400);
  assert.equal(body.error.upstream_code, "INVALID_ARGUMENT");
  assert.equal(body.error.attempts, 1);
  assert.equal(body.error.upstream_request_id, "request-123");
  assert.doesNotMatch(body.error.upstream_message, /unit-test-secret|unit-test-token|AIza/);
});

test("Gemini 503 uses bounded retries and preserves the last upstream error", async (t) => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return new Response(JSON.stringify({
      error: { code: 503, status: "UNAVAILABLE", message: "Model is temporarily unavailable." }
    }), { status: 503, headers: { "content-type": "application/json" } });
  });
  t.mock.method(globalThis, "setTimeout", (callback, delay) => {
    if (delay <= 5000) callback();
    return 1;
  });

  const response = await worker.fetch(chatRequest(), baseEnv);
  const body = await response.json();
  assert.equal(response.status, 502);
  assert.equal(calls, 3);
  assert.equal(body.error.upstream_status, 503);
  assert.equal(body.error.upstream_code, "UNAVAILABLE");
  assert.equal(body.error.upstream_message, "Model is temporarily unavailable.");
  assert.equal(body.error.attempts, 3);
  assert.equal(body.error.retry_after, null);
  assert.ok(Number.isSafeInteger(body.error.elapsed_ms));
  assert.ok(Number.isSafeInteger(body.error.last_attempt_ms));
});

test("an explicit daily quota exhaustion is not retried", async (t) => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return new Response(JSON.stringify({
      error: {
        code: 429,
        status: "RESOURCE_EXHAUSTED",
        message: "Quota exceeded for metric: generate_content_free_tier_requests, limit: 20. Generate content requests per day limit exceeded on Free Tier. Please retry in 13h45m52s."
      }
    }), { status: 429, headers: { "content-type": "application/json" } });
  });
  t.mock.method(globalThis, "setTimeout", (callback, delay) => {
    if (delay <= 5000) callback();
    return 1;
  });

  const response = await worker.fetch(chatRequest(), baseEnv);
  const body = await response.json();
  assert.equal(response.status, 502);
  assert.equal(calls, 1);
  assert.equal(body.error.upstream_status, 429);
  assert.equal(body.error.upstream_code, "RESOURCE_EXHAUSTED");
  assert.equal(body.error.attempts, 1);
  assert.match(body.error.upstream_message, /requests per day limit exceeded/);
});

test("a long Retry-After prevents an immediate retry", async (t) => {
  let calls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls += 1;
    return new Response(JSON.stringify({
      error: { status: "RESOURCE_EXHAUSTED", message: "Try again later." }
    }), { status: 429, headers: { "retry-after": "60" } });
  });

  const response = await worker.fetch(chatRequest(), baseEnv);
  const body = await response.json();
  assert.equal(response.status, 502);
  assert.equal(calls, 1);
  assert.equal(body.error.attempts, 1);
  assert.equal(body.error.retry_after, "60");
});

test("upstream timeouts return a distinct 504 error", async (t) => {
  t.mock.method(globalThis, "fetch", async (_url, options) => new Promise((_resolve, reject) => {
    if (options.signal.aborted) {
      reject(new Error("aborted"));
      return;
    }
    options.signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
  }));
  t.mock.method(globalThis, "setTimeout", (callback, delay) => {
    if (delay === 1000) callback();
    return 1;
  });

  const response = await worker.fetch(chatRequest(), {
    ...baseEnv,
    UPSTREAM_TIMEOUT_MS: "1000",
    MAX_UPSTREAM_TOTAL_MS: "1000"
  });
  const body = await response.json();
  assert.equal(response.status, 504);
  assert.equal(body.error.provider, "gemini");
  assert.equal(body.error.upstream_code, "TIMEOUT");
  assert.ok(body.error.attempts >= 1 && body.error.attempts <= 3);
});

test("DeepSeek keeps non-thinking mode and returns its completion", async (t) => {
  let upstreamBody;
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    upstreamBody = JSON.parse(options.body);
    return new Response(JSON.stringify({
      id: "chat-test",
      object: "chat.completion",
      created: 1,
      model: "deepseek-flash",
      choices: [{ index: 0, message: { role: "assistant", content: "OK" }, finish_reason: "stop" }],
      usage: { prompt_tokens: 5, completion_tokens: 1, total_tokens: 6 }
    }), { status: 200, headers: { "content-type": "application/json" } });
  });

  const response = await worker.fetch(chatRequest("deepseek-flash"), baseEnv);
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.choices[0].message.content, "OK");
  assert.deepEqual(upstreamBody.thinking, { type: "disabled" });
  assert.equal(upstreamBody.stream, false);
});

test("developer roles remain unsupported", async (t) => {
  const fetchMock = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Upstream must not be called.");
  });
  const request = new Request("https://worker.test/v1/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      model: "deepseek-flash",
      messages: [{ role: "developer", content: "test" }]
    })
  });
  const response = await worker.fetch(request, baseEnv);
  assert.equal(response.status, 400);
  assert.equal(fetchMock.mock.callCount(), 0);
});
