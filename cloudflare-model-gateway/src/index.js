import { DurableObject } from "cloudflare:workers";

const CHAT_COMPLETIONS_PATH = "/v1/chat/completions";
const DEFAULT_UPSTREAM_URL = "https://api.deepseek.com/chat/completions";
const DEFAULT_MODEL = "deepseek-flash";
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

function internalJson(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store"
    }
  });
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

function validatePayload(payload, model, maximumOutputTokens) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new RequestError(400, "The request body must be a JSON object.");
  }

  const allowedKeys = new Set(["messages", "model", "max_tokens"]);
  if (Object.keys(payload).some((key) => !allowedKeys.has(key))) {
    throw new RequestError(400, "Only messages, model, and max_tokens are accepted.");
  }

  if (payload.model !== undefined && payload.model !== model) {
    throw new RequestError(400, "This Worker uses a fixed model configured by its owner.");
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

  return { messages, outputTokens };
}

function upstreamConfiguration(env) {
  const model = typeof env.MODEL === "string" && env.MODEL.trim() ? env.MODEL.trim() : DEFAULT_MODEL;
  const provider = typeof env.PROVIDER === "string" && env.PROVIDER.trim()
    ? env.PROVIDER.trim().toLowerCase()
    : "deepseek";
  const rawUrl = typeof env.UPSTREAM_URL === "string" && env.UPSTREAM_URL.trim()
    ? env.UPSTREAM_URL.trim()
    : DEFAULT_UPSTREAM_URL;

  let endpoint;
  try {
    endpoint = new URL(rawUrl);
  } catch {
    throw new Error("Invalid upstream configuration.");
  }

  if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) {
    throw new Error("Invalid upstream configuration.");
  }

  return { model, provider, endpoint: endpoint.toString() };
}

async function callLimiter(stub, path, payload) {
  const response = await stub.fetch(new Request("https://usage-limiter.internal" + path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload)
  }));
  if (!response.ok) throw new Error("Usage limiter unavailable.");
  return response.json();
}

function retryAfterSeconds(boundaryMilliseconds) {
  const remainder = Date.now() % boundaryMilliseconds;
  return Math.max(1, Math.ceil((boundaryMilliseconds - remainder) / 1000));
}

async function handleChatCompletion(request, env) {
  const contentType = request.headers.get("content-type") || "";
  if (contentType.split(";")[0].trim().toLowerCase() !== "application/json") {
    throw new RequestError(415, "Content-Type must be application/json.");
  }

  const maximumBodyBytes = intSetting(env.MAX_BODY_BYTES, 32_768, 1_024, 65_536);
  const bodyBytes = await readBoundedBody(request, maximumBodyBytes);
  const payload = decodeJson(bodyBytes);

  let upstream;
  try {
    upstream = upstreamConfiguration(env);
  } catch {
    return jsonResponse({ error: { message: "The model service is not configured." } }, 503, request, env);
  }

  const { messages, outputTokens } = validatePayload(
    payload,
    upstream.model,
    intSetting(env.MAX_OUTPUT_TOKENS, 512, 1, 4_096)
  );

  if (typeof env.MODEL_API_KEY !== "string" || !env.MODEL_API_KEY.trim()) {
    return jsonResponse({ error: { message: "The model service is not configured." } }, 503, request, env);
  }

  const limiterNamespace = env.LIMITER;
  if (!limiterNamespace) {
    return jsonResponse({ error: { message: "Usage controls are not configured." } }, 503, request, env);
  }

  const limiter = limiterNamespace.get(limiterNamespace.idFromName("global"));
  const reservationUnits = bodyBytes.byteLength + outputTokens + 256;
  let reservation;
  try {
    reservation = await callLimiter(limiter, "/reserve", { tokenUnits: reservationUnits });
  } catch {
    return jsonResponse({ error: { message: "Usage controls are temporarily unavailable." } }, 503, request, env);
  }

  if (!reservation || !reservation.ok) {
    const retryAfter = reservation && Number.isSafeInteger(reservation.retryAfterSeconds)
      ? reservation.retryAfterSeconds
      : 3600;
    return jsonResponse(
      { error: { message: "The shared usage limit has been reached. Try again later." } },
      429,
      request,
      env,
      { "retry-after": retryAfter }
    );
  }

  const providerBody = {
    model: upstream.model,
    messages,
    max_tokens: outputTokens,
    stream: false
  };
  if (upstream.provider === "deepseek") {
    providerBody.thinking = { type: "disabled" };
  }

  let providerResponse;
  try {
    providerResponse = await fetch(upstream.endpoint, {
      method: "POST",
      redirect: "manual",
      headers: {
        "content-type": "application/json",
        "authorization": "Bearer " + env.MODEL_API_KEY
      },
      body: JSON.stringify(providerBody)
    });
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

  let completion;
  try {
    completion = await providerResponse.json();
  } catch {
    return jsonResponse({ error: { message: "The model provider returned an invalid response." } }, 502, request, env);
  }

  if (!completion || typeof completion !== "object" || Array.isArray(completion)) {
    return jsonResponse({ error: { message: "The model provider returned an invalid response." } }, 502, request, env);
  }

  const actualTokenUnits = completion.usage && completion.usage.total_tokens;
  if (Number.isSafeInteger(actualTokenUnits) && actualTokenUnits >= 0) {
    try {
      await callLimiter(limiter, "/settle", {
        day: reservation.day,
        reservedUnits: reservationUnits,
        actualUnits: actualTokenUnits
      });
    } catch {
      // A missed settlement keeps the conservative reservation until the UTC day resets.
    }
  }

  return jsonResponse(completion, 200, request, env);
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

export class UsageLimiter extends DurableObject {
  async fetch(request) {
    if (request.method !== "POST") return internalJson({ error: "Method not allowed." }, 405);

    const url = new URL(request.url);
    let payload;
    try {
      payload = await request.json();
    } catch {
      return internalJson({ error: "Invalid internal request." }, 400);
    }

    if (url.pathname === "/reserve") {
      if (!payload || !Number.isSafeInteger(payload.tokenUnits) || payload.tokenUnits < 1) {
        return internalJson({ error: "Invalid quota reservation." }, 400);
      }
      return internalJson(this.reserve(payload.tokenUnits));
    }

    if (url.pathname === "/settle") {
      if (
        !payload ||
        typeof payload.day !== "string" ||
        !Number.isSafeInteger(payload.reservedUnits) ||
        payload.reservedUnits < 1 ||
        !Number.isSafeInteger(payload.actualUnits) ||
        payload.actualUnits < 0
      ) {
        return internalJson({ error: "Invalid quota settlement." }, 400);
      }
      return internalJson(this.settle(payload.day, payload.reservedUnits, payload.actualUnits));
    }

    return internalJson({ error: "Not found." }, 404);
  }

  reserve(tokenUnits) {
    const now = Date.now();
    const day = new Date(now).toISOString().slice(0, 10);
    const hour = new Date(now).toISOString().slice(0, 13);
    const maximumDailyRequests = intSetting(this.env.MAX_DAILY_REQUESTS, 30, 1, 1_000);
    const maximumHourlyRequests = intSetting(this.env.MAX_HOURLY_REQUESTS, 10, 1, 100);
    const maximumDailyTokenUnits = intSetting(this.env.MAX_DAILY_TOKEN_UNITS, 100_000, 1, 10_000_000);

    return this.ctx.storage.transactionSync(() => {
      let state = this.ctx.storage.kv.get("usage-state");
      if (!state || typeof state !== "object" || state.day !== day) {
        state = {
          day,
          dailyRequests: 0,
          usedTokenUnits: 0,
          reservedTokenUnits: 0,
          hour,
          hourlyRequests: 0
        };
      } else if (state.hour !== hour) {
        state.hour = hour;
        state.hourlyRequests = 0;
      }

      if (state.dailyRequests >= maximumDailyRequests) {
        this.ctx.storage.kv.put("usage-state", state);
        return {
          ok: false,
          reason: "daily_request_limit",
          retryAfterSeconds: retryAfterSeconds(86_400_000)
        };
      }

      if (state.hourlyRequests >= maximumHourlyRequests) {
        this.ctx.storage.kv.put("usage-state", state);
        return {
          ok: false,
          reason: "hourly_request_limit",
          retryAfterSeconds: retryAfterSeconds(3_600_000)
        };
      }

      if (state.usedTokenUnits + state.reservedTokenUnits + tokenUnits > maximumDailyTokenUnits) {
        this.ctx.storage.kv.put("usage-state", state);
        return {
          ok: false,
          reason: "daily_token_limit",
          retryAfterSeconds: retryAfterSeconds(86_400_000)
        };
      }

      state.dailyRequests += 1;
      state.hourlyRequests += 1;
      state.reservedTokenUnits += tokenUnits;
      this.ctx.storage.kv.put("usage-state", state);
      return { ok: true, day, tokenUnits };
    });
  }

  settle(day, reservedUnits, actualUnits) {
    const currentDay = new Date().toISOString().slice(0, 10);
    if (day !== currentDay) return { ok: true, ignored: true };

    return this.ctx.storage.transactionSync(() => {
      const state = this.ctx.storage.kv.get("usage-state");
      if (!state || state.day !== day) return { ok: true, ignored: true };

      state.reservedTokenUnits = Math.max(0, state.reservedTokenUnits - reservedUnits);
      state.usedTokenUnits += actualUnits;
      this.ctx.storage.kv.put("usage-state", state);
      return { ok: true };
    });
  }
}
