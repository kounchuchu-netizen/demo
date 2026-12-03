import { mkdir, writeFile } from "node:fs/promises";

const baseUrl = "https://llm-chat-gateway.kounchuchu.workers.dev";
const mode = process.argv[2] === "acceptance" ? "acceptance" : "minimal";

async function callWorker(path, options = {}) {
  const startedAt = performance.now();
  try {
    const response = await fetch(baseUrl + path, {
      ...options,
      signal: AbortSignal.timeout(75_000)
    });
    const text = await response.text();
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      body = { non_json_body_preview: text.slice(0, 500) };
    }
    return {
      http_status: response.status,
      elapsed_ms: Math.round(performance.now() - startedAt),
      body
    };
  } catch (error) {
    return {
      http_status: null,
      elapsed_ms: Math.round(performance.now() - startedAt),
      network_error: error instanceof Error ? error.name : "UnknownError"
    };
  }
}

function chat(model, content, maxTokens) {
  return callWorker("/v1/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      model,
      messages: [{ role: "user", content }],
      max_tokens: maxTokens
    })
  });
}

const health = await callWorker("/health");
const prompt = mode === "acceptance"
  ? "请分别提出三种解释‘工业革命首先发生在英国’的可能机制，每种用一句话说明核心逻辑和成立条件，不必选出唯一答案。"
  : "Reply with exactly: OK";
const maxTokens = mode === "acceptance" ? 600 : 8;
const startedAt = performance.now();
const results = await Promise.allSettled([
  chat("gemini-4-hydrogen", prompt, maxTokens),
  chat("deepseek-flash", prompt, maxTokens)
]);
const wallMs = Math.round(performance.now() - startedAt);

const report = {
  mode,
  tested_at: new Date().toISOString(),
  health,
  prompt,
  wall_ms: wallMs,
  gemini: results[0].status === "fulfilled" ? results[0].value : { promise_rejected: true },
  deepseek: results[1].status === "fulfilled" ? results[1].value : { promise_rejected: true }
};
report.elapsed_sum_ms = (report.gemini.elapsed_ms || 0) + (report.deepseek.elapsed_ms || 0);
report.concurrent_wall_less_than_sum = wallMs < report.elapsed_sum_ms;

if (mode === "acceptance") {
  report.error_checks = {
    invalid_model: await callWorker("/v1/chat/completions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ model: "not-configured", messages: [{ role: "user", content: "test" }] })
    }),
    invalid_json: await callWorker("/v1/chat/completions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{not-json"
    })
  };
}

await mkdir("artifacts", { recursive: true });
await writeFile(`artifacts/live-${mode}.json`, JSON.stringify(report, null, 2) + "\n", "utf8");
console.log(JSON.stringify(report, null, 2));
