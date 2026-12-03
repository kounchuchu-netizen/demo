const CHAT_COMPLETIONS_PATH = "/v1/chat/completions";
const DEEPSEEK_DEFAULT_MODEL = "deepseek-flash";
const GEMINI_DEFAULT_MODEL = "gemini-4-hydrogen";
const DEFAULT_MAX_BODY_BYTES = 32_768;
const DEFAULT_MAX_OUTPUT_TOKENS = 8_192;
const MAX_MESSAGES = 32;
const MAX_MESSAGE_CHARS = 12_000;
const MAX_TOTAL_MESSAGE_CHARS = 20_000;

class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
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

async function fetchProvider(provider, apiKey, messages, outputTokens) {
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
    headers: {
      "content-type": "application/json",
      "x-goog-api-key": apiKey
    },
    body: JSON.stringify(makeGeminiRequest(messages, outputTokens))
  });
}

async function fetchProviderWithRetry(provider, apiKey, messages, outputTokens) {
  const maxAttempts = provider.provider === "gemini" ? 3 : 1;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    let response;
    try {
      response = await fetchProvider(provider, apiKey, messages, outputTokens);
    } catch (error) {
      if (attempt === maxAttempts - 1) throw error;
    }

    if (response) {
      if (response.status < 500 || attempt === maxAttempts - 1) return response;
      try {
        await response.body?.cancel();
      } catch {
        // Ignore cleanup errors; the next attempt is still safe to make.
      }
    }

    const delayMs = 1_000 * (2 ** attempt) + Math.floor(Math.random() * 251);
    await new Promise(resolve => setTimeout(resolve, delayMs));
  }

  throw new Error("Provider retry attempts exhausted.");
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

  let providerResponse;
  try {
    providerResponse = await fetchProviderWithRetry(model, apiKey.trim(), messages, outputTokens);
  } catch {
    return jsonResponse(
      { error: { message: "The model provider could not be reached." } },
      502,
      request,
      env
    );
  }

  if (!providerResponse.ok) {
    return jsonResponse(
      {
        error: {
          message: "The model provider rejected the request.",
          upstream_status: providerResponse.status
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
    return jsonResponse({ error: { message: "The model provider returned an invalid response." } }, 502, request, env);
  }

  if (!responseBody || typeof responseBody !== "object" || Array.isArray(responseBody)) {
    return jsonResponse({ error: { message: "The model provider returned an invalid response." } }, 502, request, env);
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
