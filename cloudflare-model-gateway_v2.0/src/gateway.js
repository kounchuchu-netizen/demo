const CHAT_COMPLETIONS_PATH = "/v1/chat/completions";
const DEEPSEEK_DEFAULT_MODEL = "deepseek-flash";
const GEMINI_DEFAULT_MODEL = "gemini-4-hydrogen";
const DEFAULT_MAX_BODY_BYTES = 32_768;
const DEFAULT_MAX_OUTPUT_TOKENS = 8_192;
const DEFAULT_UPSTREAM_TIMEOUT_MS = 25_000;
const DEFAULT_MAX_UPSTREAM_TOTAL_MS = 60_000;
const MAX_PROVIDER_ERROR_BYTES = 16_384;
const MAX_PROVIDER_ERROR_CHARS = 1_000;
const MAX_RETRY_DELAY_MS = 5_000;
const RETRYABLE_UPSTREAM_STATUSES = new Set([408, 429, 500, 502, 503, 504]);
const MAX_MESSAGES = 32;
const MAX_MESSAGE_CHARS = 12_000;
const MAX_TOTAL_MESSAGE_CHARS = 20_000;

class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

class UpstreamRequestError extends Error {
  constructor(message, details) {
    super(message);
    this.details = details;
  }
}

function corsHeaders(request, env) {
  const configured = typeof env.ALLOWED_ORIGIN === "string" ? env.ALLOWED_ORIGIN.trim() : "*";
  const origin = request.headers.get("Origin");
  const headers = new Headers({
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "Content-Type",
    "access-control-max-age": "86400",
    "vary": "Origin"
  });

  if (configured === "*") {
    headers.set("access-control-allow-origin", "*");
  } else {
    const allowed = configured.split(",").map((value) => value.trim()).filter(Boolean);
    if (origin && allowed.includes(origin)) {
      headers.set("access-control-allow-origin", origin);
    }
  }

  return headers;
}

function jsonResponse(payload, status, request, env, extraHeaders = {}) {
  const headers = corsHeaders(request, env);
  headers.set("content-type", "application/json; charset=utf-8");
  headers.set("cache-control", "no-store");
  headers.set("x-content-type-options", "nosniff");

  for (const [name, value] of Object.entries(extraHeaders)) {
    headers.set(name, String(value));
  }

  return new Response(JSON.stringify(payload), { status, headers });
}

function intSetting(value, fallback, minimum, maximum) {
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < minimum || parsed > maximum) {
    return fallback;
  }
  return parsed;
}

async function readBoundedBody(request, maximumBytes) {
  const declaredLength = Number(request.headers.get("content-length"));
  if (Number.isFinite(declaredLength) && declaredLength > maximumBytes) {
    throw new RequestError(413, "Request body is too large.");
  }

  if (!request.body) {
    throw new RequestError(400, "A JSON request body is required.");
  }

  const reader = request.body.getReader();
  const chunks = [];
  let totalBytes = 0;

  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      totalBytes += part.value.byteLength;
      if (totalBytes > maximumBytes) {
        await reader.cancel();
        throw new RequestError(413, "Request body is too large.");
      }
      chunks.push(part.value);
    }
  } catch (error) {
    if (error instanceof RequestError) throw error;
    throw new RequestError(400, "The request body could not be read.");
  }

  const bytes = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes;
}

function decodeJson(bytes) {
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new RequestError(400, "The request body must be valid UTF-8 JSON.");
  }
}

function validModelName(value, fallback) {
  const model = typeof value === "string" && value.trim() ? value.trim() : fallback;
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(model)) {
    throw new Error("Invalid model configuration.");
  }
  return model;
}

function getModelConfigurations(env) {
  const deepseekModel = validModelName(env.DEEPSEEK_MODEL, DEEPSEEK_DEFAULT_MODEL);
  const geminiModel = validModelName(env.GEMINI_MODEL, GEMINI_DEFAULT_MODEL);
  if (deepseekModel === geminiModel) throw new Error("Model names must be distinct.");

  return new Map([
    [deepseekModel, {
      provider: "deepseek",
      model: deepseekModel,
      keyName: "DEEPSEEK_API_KEY"
    }],
    [geminiModel, {
      provider: "gemini",
      model: geminiModel,
      keyName: "GEMINI_API_KEY"
    }]
  ]);
}

function validatePayload(payload, models, defaultModel, maximumOutputTokens) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new RequestError(400, "The request body must be a JSON object.");
  }

  const allowedKeys = new Set(["messages", "model", "max_tokens"]);
  if (Object.keys(payload).some((key) => !allowedKeys.has(key))) {
    throw new RequestError(400, "Only messages, model, and max_tokens are accepted.");
  }

  if (payload.model !== undefined && typeof payload.model !== "string") {
    throw new RequestError(400, "model must be a string.");
  }

  const requestedModel = payload.model === undefined ? defaultModel : payload.model;
  const model = models.get(requestedModel);
  if (!model) {
    throw new RequestError(400, "Use the configured DeepSeek or Gemini model name.");
  }

  let outputTokens = maximumOutputTokens;
  if (payload.max_tokens !== undefined) {
    if (!Number.isSafeInteger(payload.max_tokens) || payload.max_tokens < 1) {
      throw new RequestError(400, "max_tokens must be a positive integer.");
    }
    outputTokens = Math.min(payload.max_tokens, maximumOutputTokens);
  }

  if (!Array.isArray(payload.messages) || payload.messages.length < 1 || payload.messages.length > MAX_MESSAGES) {
    throw new RequestError(400, "messages must contain between 1 and 32 items.");
  }

  let totalCharacters = 0;
  const messages = payload.messages.map((message) => {
    if (!message || typeof message !== "object" || Array.isArray(message)) {
      throw new RequestError(400, "Each message must contain a role and text content.");
    }
    if (Object.keys(message).some((key) => key !== "role" && key !== "content")) {
      throw new RequestError(400, "Message objects may contain only role and content.");
    }
    if (!["system", "user", "assistant"].includes(message.role) || typeof message.content !== "string") {
      throw new RequestError(400, "Messages support system, user, or assistant roles with text content.");
    }
    if (message.content.length > MAX_MESSAGE_CHARS) {
      throw new RequestError(413, "A message is too long.");
    }
    totalCharacters += message.content.length;
    if (totalCharacters > MAX_TOTAL_MESSAGE_CHARS) {
      throw new RequestError(413, "The conversation is too long.");
    }
    return { role: message.role, content: message.content };
  });

  return { model, messages, outputTokens };
}

function makeGeminiRequest(messages, outputTokens) {
  const systemMessages = messages
    .filter((message) => message.role === "system")
    .map((message) => ({ text: message.content }));
  const contents = messages
    .filter((message) => message.role !== "system")
    .map((message) => ({
      role: message.role === "assistant" ? "model" : "user",
      parts: [{ text: message.content }]
    }));

  const body = {
    contents,
    generationConfig: { maxOutputTokens: outputTokens }
  };
  if (systemMessages.length > 0) {
    body.systemInstruction = { parts: systemMessages };
  }
  return body;
}

function safeTokenCount(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : 0;
}

function mapGeminiFinishReason(reason, hasCandidate) {
  if (!hasCandidate) return "content_filter";
  if (reason === "MAX_TOKENS") return "length";
  if (["SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"].includes(reason)) {
    return "content_filter";
  }
  return "stop";
}

function toChatCompletion(response, modelName) {
  const candidate = Array.isArray(response.candidates) ? response.candidates[0] : undefined;
  const parts = candidate && candidate.content && Array.isArray(candidate.content.parts)
    ? candidate.content.parts
    : [];
  const text = parts
    .filter((part) => typeof part.text === "string" && part.thought !== true)
    .map((part) => part.text)
    .join("");
  const usage = response.usageMetadata || {};
  const promptTokens = safeTokenCount(usage.promptTokenCount);
  const completionTokens = safeTokenCount(usage.candidatesTokenCount);
  const totalTokens = Number.isSafeInteger(usage.totalTokenCount) && usage.totalTokenCount >= 0
    ? usage.totalTokenCount
    : promptTokens + completionTokens;

  return {
    id: typeof response.responseId === "string" && response.responseId
      ? response.responseId
      : "gemini-" + crypto.randomUUID(),
    object: "chat.completion",
    created: Math.floor(Date.now() / 1000),
    model: modelName,
    choices: [{
      index: 0,
      message: { role: "assistant", content: text || null },
      finish_reason: mapGeminiFinishReason(candidate && candidate.finishReason, Boolean(candidate))
    }],
    usage: {
      prompt_tokens: promptTokens,
      completion_tokens: completionTokens,
      total_tokens: totalTokens
    }
  };
}

async function fetchProvider(provider, apiKey, messages, outputTokens, signal) {
  if (provider.provider === "deepseek") {
    const body = {
      model: provider.model,
      messages,
      max_tokens: outputTokens,
      stream: false,
      thinking: { type: "disabled" }
    };
    return fetch("https://api.deepseek.com/chat/completions", {
      method: "POST",
      redirect: "manual",
      signal,
      headers: {
        "content-type": "application/json",
        "authorization": "Bearer " + apiKey
      },
      body: JSON.stringify(body)
    });
  }

  const endpoint = "https://generativelanguage.googleapis.com/v1beta/models/"
    + encodeURIComponent(provider.model)
    + ":generateContent";
  return fetch(endpoint, {
    method: "POST",
    redirect: "manual",
    signal,
    headers: {
      "content-type": "application/json",
      "x-goog-api-key": apiKey
    },
    body: JSON.stringify(makeGeminiRequest(messages, outputTokens))
  });
}

function retryAfterMilliseconds(value) {
  if (typeof value !== "string" || !value.trim() || value.length > 100) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number(trimmed);
    return Number.isSafeInteger(seconds) ? seconds * 1000 : null;
  }
  const date = Date.parse(trimmed);
  return Number.isFinite(date) ? Math.max(0, date - Date.now()) : null;
}

function sanitizeUpstreamMessage(value) {
  return value
    .replace(/AIza[0-9A-Za-z_-]{20,}/g, "[redacted]")
    .replace(/\bsk-[A-Za-z0-9_-]{8,}\b/g, "[redacted]")
    .replace(/Bearer\s+[A-Za-z0-9._~+/-]+=*/gi, "Bearer [redacted]")
    .replace(/((?:api[_-]?key|key|access[_-]?token|authorization|x-goog-api-key)\s*[:=]\s*)[^\s,;"'}]+/gi, "$1[redacted]")
    .replace(/[\u0000-\u001f\u007f]+/g, " ")
    .trim()
    .slice(0, MAX_PROVIDER_ERROR_CHARS);
}

async function readProviderErrorBody(response) {
  if (!response.body) return "";
  const reader = response.body.getReader();
  const chunks = [];
  let totalBytes = 0;

  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      totalBytes += part.value.byteLength;
      if (totalBytes > MAX_PROVIDER_ERROR_BYTES) {
        await reader.cancel();
        return "";
      }
      chunks.push(part.value);
    }
  } catch {
    try {
      await reader.cancel();
    } catch {
      // Ignore cleanup failures while handling an upstream error.
    }
    return "";
  }

  const bytes = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(bytes);
}

async function providerErrorDiagnostics(response) {
  const text = await readProviderErrorBody(response);
  let providerError = {};
  try {
    const parsed = JSON.parse(text);
    if (parsed && parsed.error && typeof parsed.error === "object" && !Array.isArray(parsed.error)) {
      providerError = parsed.error;
    }
  } catch {
    // Non-JSON and truncated upstream bodies are deliberately not returned.
  }

  const rawCode = providerError.status ?? providerError.code;
  const upstreamCode = rawCode === undefined || rawCode === null
    ? null
    : String(rawCode).replace(/[^A-Za-z0-9_.-]/g, "").slice(0, 64) || null;
  const rawRetryAfter = response.headers.get("retry-after");
  const retryAfter = rawRetryAfter && retryAfterMilliseconds(rawRetryAfter) !== null
    ? rawRetryAfter.trim()
    : null;
  const requestId = response.headers.get("x-request-id");

  return {
    code: upstreamCode,
    message: typeof providerError.message === "string"
      ? sanitizeUpstreamMessage(providerError.message) || null
      : null,
    retryAfter,
    requestId: requestId && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(requestId) ? requestId : null
  };
}

function isDailyQuotaExhausted(response, diagnostics) {
  if (response.status !== 429 || diagnostics.code !== "RESOURCE_EXHAUSTED") return false;
  return typeof diagnostics.message === "string" && /(?:requests?\s+per\s+day|per\s+day\s+limit|daily\s+(?:request\s+)?(?:quota|limit)|day\s+limit\s+exceeded)/i.test(diagnostics.message);
}

async function fetchProviderWithRetry(
  provider,
  apiKey,
  messages,
  outputTokens,
  timeoutMs,
  maximumTotalMs
) {
  const maxAttempts = provider.provider === "gemini" ? 3 : 1;
  const startedAt = Date.now();
  let attempts = 0;
  let lastAttemptMs = 0;
  let lastFailureCode = "NETWORK_ERROR";

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    attempts = attempt;
    const attemptStartedAt = Date.now();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    let response;

    try {
      response = await fetchProvider(provider, apiKey, messages, outputTokens, controller.signal);
    } catch {
      lastFailureCode = controller.signal.aborted ? "TIMEOUT" : "NETWORK_ERROR";
    } finally {
      clearTimeout(timeout);
      lastAttemptMs = Date.now() - attemptStartedAt;
    }

    const elapsedMs = Date.now() - startedAt;
    const backoffMs = 1_000 * (2 ** (attempt - 1)) + Math.floor(Math.random() * 251);

    if (response) {
      if (!RETRYABLE_UPSTREAM_STATUSES.has(response.status)) {
        return { response, attempts, elapsedMs, lastAttemptMs };
      }

      let diagnostics;
      if (response.status === 429) {
        diagnostics = await providerErrorDiagnostics(response);
        if (isDailyQuotaExhausted(response, diagnostics)) {
          return { response, attempts, elapsedMs, lastAttemptMs, diagnostics };
        }
      }

      if (attempt === maxAttempts) {
        return { response, attempts, elapsedMs, lastAttemptMs, diagnostics };
      }

      const retryAfterMs = retryAfterMilliseconds(
        diagnostics ? diagnostics.retryAfter : response.headers.get("retry-after")
      );
      if (retryAfterMs !== null && retryAfterMs > MAX_RETRY_DELAY_MS) {
        return { response, attempts, elapsedMs, lastAttemptMs, diagnostics };
      }

      const delayMs = retryAfterMs === null ? backoffMs : Math.max(backoffMs, retryAfterMs);
      if (elapsedMs + delayMs > maximumTotalMs) {
        return { response, attempts, elapsedMs, lastAttemptMs, diagnostics };
      }

      try {
        await response.body?.cancel();
      } catch {
        // Ignore cleanup errors; the next attempt is still safe to make.
      }
      await new Promise(resolve => setTimeout(resolve, delayMs));
      continue;
    }

    if (attempt === maxAttempts || elapsedMs + backoffMs > maximumTotalMs) {
      throw new UpstreamRequestError("The upstream request failed.", {
        code: lastFailureCode,
        attempts,
        elapsedMs,
        lastAttemptMs
      });
    }
    await new Promise(resolve => setTimeout(resolve, backoffMs));
  }

  throw new UpstreamRequestError("The upstream request failed.", {
    code: lastFailureCode,
    attempts,
    elapsedMs: Date.now() - startedAt,
    lastAttemptMs
  });
}

async function handleChatCompletion(request, env) {
  const contentType = request.headers.get("content-type") || "";
  if (contentType.split(";")[0].trim().toLowerCase() !== "application/json") {
    throw new RequestError(415, "Content-Type must be application/json.");
  }

  const maximumBodyBytes = intSetting(env.MAX_BODY_BYTES, DEFAULT_MAX_BODY_BYTES, 1_024, 131_072);
  const bodyBytes = await readBoundedBody(request, maximumBodyBytes);
  const payload = decodeJson(bodyBytes);

  let models;
  try {
    models = getModelConfigurations(env);
  } catch {
    return jsonResponse({ error: { message: "The model service is not configured." } }, 503, request, env);
  }

  const defaultModel = validModelName(env.DEEPSEEK_MODEL, DEEPSEEK_DEFAULT_MODEL);
  const maximumOutputTokens = intSetting(env.MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS, 1, 65_536);
  const { model, messages, outputTokens } = validatePayload(payload, models, defaultModel, maximumOutputTokens);
  const apiKey = env[model.keyName];
  if (typeof apiKey !== "string" || !apiKey.trim()) {
    return jsonResponse({ error: { message: "The selected model key is not configured." } }, 503, request, env);
  }

  const upstreamTimeoutMs = intSetting(
    env.UPSTREAM_TIMEOUT_MS,
    DEFAULT_UPSTREAM_TIMEOUT_MS,
    1_000,
    60_000
  );
  const maximumTotalMs = Math.max(upstreamTimeoutMs, intSetting(
    env.MAX_UPSTREAM_TOTAL_MS,
    DEFAULT_MAX_UPSTREAM_TOTAL_MS,
    1_000,
    120_000
  ));
  const upstreamStartedAt = Date.now();
  let providerResult;
  try {
    providerResult = await fetchProviderWithRetry(
      model,
      apiKey.trim(),
      messages,
      outputTokens,
      upstreamTimeoutMs,
      maximumTotalMs
    );
  } catch (error) {
    if (error instanceof UpstreamRequestError) {
      const timedOut = error.details.code === "TIMEOUT";
      return jsonResponse(
        {
          error: {
            message: timedOut
              ? "The model provider request timed out."
              : "The model provider could not be reached.",
            provider: model.provider,
            upstream_code: error.details.code,
            attempts: error.details.attempts,
            elapsed_ms: Date.now() - upstreamStartedAt,
            last_attempt_ms: error.details.lastAttemptMs
          }
        },
        timedOut ? 504 : 502,
        request,
        env
      );
    }
    return jsonResponse(
      {
        error: {
          message: "The model provider could not be reached.",
          provider: model.provider,
          upstream_code: "NETWORK_ERROR",
          elapsed_ms: Date.now() - upstreamStartedAt
        }
      },
      502,
      request,
      env
    );
  }

  const providerResponse = providerResult.response;
  if (!providerResponse.ok) {
    const diagnostics = providerResult.diagnostics ?? (await providerErrorDiagnostics(providerResponse));
    return jsonResponse(
      {
        error: {
          message: "The model provider rejected the request.",
          provider: model.provider,
          upstream_status: providerResponse.status,
          upstream_code: diagnostics.code,
          upstream_message: diagnostics.message,
          retry_after: diagnostics.retryAfter,
          upstream_request_id: diagnostics.requestId,
          attempts: providerResult.attempts,
          elapsed_ms: Date.now() - upstreamStartedAt,
          last_attempt_ms: providerResult.lastAttemptMs
        }
      },
      502,
      request,
      env
    );
  }

  let responseBody;
  try {
    responseBody = await providerResponse.json();
  } catch {
    return jsonResponse(
      {
        error: {
          message: "The model provider returned an invalid response.",
          provider: model.provider,
          attempts: providerResult.attempts,
          elapsed_ms: Date.now() - upstreamStartedAt
        }
      },
      502,
      request,
      env
    );
  }

  if (!responseBody || typeof responseBody !== "object" || Array.isArray(responseBody)) {
    return jsonResponse(
      {
        error: {
          message: "The model provider returned an invalid response.",
          provider: model.provider,
          attempts: providerResult.attempts,
          elapsed_ms: Date.now() - upstreamStartedAt
        }
      },
      502,
      request,
      env
    );
  }

  if (model.provider === "gemini") {
    return jsonResponse(toChatCompletion(responseBody, model.model), 200, request, env);
  }

  return jsonResponse(responseBody, 200, request, env);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      const headers = corsHeaders(request, env);
      headers.set("access-control-max-age", "86400");
      return new Response(null, { status: 204, headers });
    }

    if (url.pathname === "/health" && request.method === "GET") {
      return jsonResponse({ ok: true }, 200, request, env);
    }

    if (url.pathname !== CHAT_COMPLETIONS_PATH) {
      return jsonResponse({ error: { message: "Not found." } }, 404, request, env);
    }

    if (request.method !== "POST") {
      return jsonResponse(
        { error: { message: "Method not allowed." } },
        405,
        request,
        env,
        { allow: "POST, OPTIONS" }
      );
    }

    try {
      return await handleChatCompletion(request, env);
    } catch (error) {
      if (error instanceof RequestError) {
        return jsonResponse({ error: { message: error.message } }, error.status, request, env);
      }
      return jsonResponse({ error: { message: "Internal server error." } }, 500, request, env);
    }
  }
};
