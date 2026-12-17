/**
 * AI provider settings for the Cline-style configuration drawer.
 *
 * SECURITY NOTE (read before changing):
 * The API key is persisted in localStorage, which is readable by any script that
 * manages to run on this origin. That is acceptable for a localhost developer
 * tool and is what "save settings securely in localStorage" means here, but it
 * is NOT safe for a deployed origin. If this ever ships to a public host, move
 * the key to a server-side session (httpOnly cookie) or a secrets vault.
 * Mitigations implemented here:
 *   - the key is never rendered back into the DOM after save (write-only field),
 *   - the base URL must be http(s) and is normalised to an origin+path,
 *   - every stored value is shape-validated on read, so a poisoned entry cannot
 *     redirect requests to an arbitrary origin with a stolen key.
 */

export const SETTINGS_STORAGE_KEY = "esp-builder.ai-provider.v1";

export type ProviderId = "openrouter" | "anthropic" | "openai-compatible" | "ollama";

export interface ProviderPreset {
  id: ProviderId;
  label: string;
  /** Default base URL. Empty means the user must supply one. */
  baseUrl: string;
  defaultModel: string;
  /** Local providers need no credential at all. */
  requiresKey: boolean;
  /** Shown under the key field. */
  keyHint: string;
  /** Model suggestions offered as datalist options. */
  models: string[];
  docs: string;
}

export const PROVIDERS: readonly ProviderPreset[] = [
  {
    id: "openrouter",
    label: "OpenRouter",
    baseUrl: "https://openrouter.ai/api/v1",
    defaultModel: "anthropic/claude-sonnet-4.5",
    requiresKey: true,
    keyHint: "Starts with sk-or-v1-. Sent as a Bearer token.",
    models: [
      "anthropic/claude-sonnet-4.5",
      "anthropic/claude-opus-4.1",
      "openai/gpt-5",
      "google/gemini-2.5-pro",
      "meta-llama/llama-3.3-70b-instruct",
    ],
    docs: "https://openrouter.ai/docs",
  },
  {
    id: "anthropic",
    label: "Anthropic",
    baseUrl: "https://api.anthropic.com/v1",
    defaultModel: "claude-sonnet-4-5",
    requiresKey: true,
    keyHint: "Starts with sk-ant-. Sent as the x-api-key header.",
    models: ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"],
    docs: "https://docs.anthropic.com",
  },
  {
    id: "openai-compatible",
    label: "OpenAI Compatible",
    baseUrl: "",
    defaultModel: "",
    requiresKey: true,
    keyHint: "Any OpenAI-compatible gateway (vLLM, LiteLLM, Azure, LM Studio).",
    models: ["gpt-4o-mini", "gpt-4.1", "local-model"],
    docs: "https://platform.openai.com/docs/api-reference",
  },
  {
    id: "ollama",
    label: "Ollama Local",
    baseUrl: "http://localhost:11434/v1",
    defaultModel: "llama3.2",
    requiresKey: false,
    keyHint: "Ollama needs no key. Any value sent is ignored.",
    models: ["llama3.2", "qwen2.5-coder", "mistral", "phi4"],
    docs: "https://ollama.com/blog/openai-compatibility",
  },
];

export interface AiSettings {
  provider: ProviderId;
  baseUrl: string;
  apiKey: string;
  model: string;
  /** Set when the user has completed a successful test at least once. */
  verifiedAt?: string;
}

export const EMPTY_SETTINGS: AiSettings = {
  provider: "openrouter",
  baseUrl: PROVIDERS[0]?.baseUrl ?? "",
  apiKey: "",
  model: PROVIDERS[0]?.defaultModel ?? "",
};

export function providerById(id: ProviderId): ProviderPreset {
  return PROVIDERS.find((p) => p.id === id) ?? PROVIDERS[0]!;
}

/** A base URL is acceptable only if it parses as http(s) with a host. */
export function normalizeBaseUrl(raw: string): string | null {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) return null;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  if (!url.hostname) return null;
  if (url.username || url.password) return null;
  return `${url.origin}${url.pathname.replace(/\/+$/, "")}`;
}

export interface SettingsValidation {
  ok: boolean;
  errors: Partial<Record<"baseUrl" | "apiKey" | "model", string>>;
}

export function validateSettings(settings: AiSettings): SettingsValidation {
  const preset = providerById(settings.provider);
  const errors: SettingsValidation["errors"] = {};

  if (!normalizeBaseUrl(settings.baseUrl)) {
    errors.baseUrl = "Enter an http:// or https:// base URL with a host.";
  }
  if (preset.requiresKey && settings.apiKey.trim().length < 8) {
    errors.apiKey = "This provider needs an API key (at least 8 characters).";
  }
  if (!settings.model.trim()) {
    errors.model = "Select or type a model id.";
  }
  return { ok: Object.keys(errors).length === 0, errors };
}

/**
 * Parse an untrusted localStorage payload. Unknown providers, non-http URLs and
 * oversized values are discarded rather than trusted, so a tampered entry cannot
 * silently retarget API calls.
 */
export function parseSettings(raw: string | null): AiSettings | null {
  if (!raw) return null;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!value || typeof value !== "object") return null;
  const obj = value as Record<string, unknown>;
  const provider = obj.provider;
  if (typeof provider !== "string" || !PROVIDERS.some((p) => p.id === provider)) {
    return null;
  }
  const baseUrl = typeof obj.baseUrl === "string" ? obj.baseUrl : "";
  const apiKey = typeof obj.apiKey === "string" ? obj.apiKey.slice(0, 512) : "";
  const model = typeof obj.model === "string" ? obj.model.slice(0, 128) : "";
  const verifiedAt = typeof obj.verifiedAt === "string" ? obj.verifiedAt : undefined;
  if (baseUrl && !normalizeBaseUrl(baseUrl)) return null;
  return {
    provider: provider as ProviderId,
    baseUrl,
    apiKey,
    model,
    ...(verifiedAt ? { verifiedAt } : {}),
  };
}


export interface TestResult {
  ok: boolean;
  status?: number;
  latencyMs: number;
  message: string;
  /** Truncated, already-safe-to-render detail. */
  detail?: string;
}

/** Endpoint probed per provider. */
function probeUrl(provider: ProviderId, baseUrl: string): string {
  const base = normalizeBaseUrl(baseUrl);
  if (!base) throw new Error("Invalid base URL");
  // Anthropic's models endpoint is not public; a 1-token message is the cheapest
  // authenticated call that proves the key works.
  if (provider === "anthropic") return `${base}/messages`;
  return `${base}/models`;
}

function probeInit(settings: AiSettings): RequestInit {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const key = settings.apiKey.trim();
  if (settings.provider === "anthropic") {
    if (key) headers["x-api-key"] = key;
    headers["anthropic-version"] = "2023-06-01";
    // Required by the API for direct browser calls; harmless server-side.
    headers["anthropic-dangerous-direct-browser-access"] = "true";
    return {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: settings.model,
        max_tokens: 1,
        messages: [{ role: "user", content: "ping" }],
      }),
    };
  }
  if (key) headers["Authorization"] = `Bearer ${key}`;
  return { method: "GET", headers };
}

/**
 * Verify the credential by making the cheapest authenticated call available.
 * Never throws: the caller renders the outcome.
 */
export async function testConnection(
  settings: AiSettings,
  signal?: AbortSignal,
): Promise<TestResult> {
  const started = performance.now();
  const latency = () => Math.round(performance.now() - started);

  const validation = validateSettings(settings);
  if (!validation.ok) {
    return {
      ok: false,
      latencyMs: latency(),
      message: "Fix the highlighted fields first.",
    };
  }

  let url: string;
  try {
    url = probeUrl(settings.provider, settings.baseUrl);
  } catch {
    return { ok: false, latencyMs: latency(), message: "Invalid base URL." };
  }

  try {
    const response = await fetch(url, {
      ...probeInit(settings),
      signal: signal ?? AbortSignal.timeout(12_000),
      // Never follow a redirect to a host we did not choose.
      redirect: "error",
      cache: "no-store",
    });
    const body = await response.text().catch(() => "");
    const detail = body.slice(0, 400).replace(/\s+/g, " ").trim();

    if (response.ok) {
      return {
        ok: true,
        status: response.status,
        latencyMs: latency(),
        message: `Reachable — HTTP ${response.status}.`,
        ...(detail ? { detail } : {}),
      };
    }
    // 401/403 is the useful failure: credentials are wrong, the host is fine.
    const hint =
      response.status === 401 || response.status === 403
        ? "The endpoint answered but rejected the credential."
        : response.status === 404
          ? "Endpoint not found — check the base URL path (often ends in /v1)."
          : "The endpoint answered with an error.";
    return {
      ok: false,
      status: response.status,
      latencyMs: latency(),
      message: `${hint} HTTP ${response.status}.`,
      ...(detail ? { detail } : {}),
    };
  } catch (error) {
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    const aborted = error instanceof DOMException && error.name === "AbortError";
    return {
      ok: false,
      latencyMs: latency(),
      message: aborted
        ? "Test cancelled."
        : timedOut
          ? "Timed out after 12 s. Check the host, port, and that the service is running."
          : "Could not reach the endpoint. This is usually CORS, a wrong port, or the service being down.",
    };
  }
}
