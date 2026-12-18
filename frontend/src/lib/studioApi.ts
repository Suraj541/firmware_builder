"use client";

import type { AiSettings } from "@/lib/aiSettings";
import { validateSettings } from "@/lib/aiSettings";
import { extractBackendError } from "@/lib/backendErrors";
import { API_ORIGIN } from "@/lib/useBuild";

export { extractBackendError };

export type StudioStageId =
  | "discover"
  | "merge"
  | "compile"
  | "boot"
  | "flash"
  | "validate";

export type StudioStageStatus =
  | "pending"
  | "running"
  | "success"
  | "error"
  | "skipped"
  | "warning";

export interface M5BurnerItem {
  fid: string;
  name: string;
  author: string;
  category: string;
  description: string;
  github?: string;
  downloads: number;
  likes: number | null;
  tags: string[];
  version?: string;
  matched_terms?: string[];
  board_match?: boolean;
  source?: string;
}

export interface M5BurnerSearchResponse {
  source: "live" | "cache";
  query: string;
  board_id: string | null;
  preferred_categories: string[];
  total_matches: number;
  items: M5BurnerItem[];
}

export interface BackendStage {
  id: StudioStageId;
  name: string;
  status: StudioStageStatus;
  summary: string;
  log: string[];
  stage?: number;
}

export interface ModuleSourceFile {
  id?: string;
  path: string;
  content: string;
}

export interface ForgeLiveInfo {
  slug: string;
  filename: string;
  github_url?: string;
  lib_deps?: string[];
}

export interface ForgedModuleMeta {
  slug: string;
  feature_id: string;
  name: string;
  flag: string;
  filename: string;
  module_relpath: string;
  namespace: string;
  init_fn: string;
  tick_fn: string;
  code: string;
  lib_deps: string[];
  description: string;
  github_url: string;
  github_reference?: Record<string, unknown>;
  github_files?: string[];
  attempts?: number;
  repair_logs?: string[];
  ai_used?: boolean;
}

export interface DiscoverMergeResult {
  job_id: string;
  board_id: string;
  board_name: string;
  chip_family: string;
  features: string[];
  partition: string;
  ota_capable: boolean;
  manifest_url: string;
  bin_url: string;
  full_image_url: string;
  source_zip_url: string;
  size_bytes?: number;
  uart_log: string;
  references: M5BurnerItem[];
  forged_module?: ForgedModuleMeta | null;
  forged_modules?: ForgedModuleMeta[];
  repair_logs?: string[];
  source_preview: {
    platformio_ini: string;
    user_config_h: string;
    main_cpp: string;
    modules?: Array<string | ModuleSourceFile>;
    module_files?: ModuleSourceFile[];
  };
  synthesized: {
    requested_functions: string[];
    selected_features: string[];
    partition: string;
    ai_used: boolean;
    summary: string;
    config: Record<string, unknown>;
  };
  simulation: {
    status: string;
    summary: string;
    machine: string;
    checks: Array<{ name: string; status: string; detail?: string }>;
    uart_log: string;
  };
  stages: BackendStage[];
}

export interface AiDiscoverMergePayload {
  board_id: string;
  requested_functions: string[];
  features: string[];
  config: Record<string, string | number | boolean | null>;
  custom_rule_prompt?: string;
}

export interface AiForgeModulePayload {
  board_id: string;
  requested_function: string;
  features: string[];
  config: Record<string, string | number | boolean | null>;
  custom_rule_prompt?: string;
  max_retries?: number;
}

export interface SplitFunctionForgeSpec {
  slug: string;
  requested_function: string;
  github_url: string;
  source_firmware_name: string;
  description: string;
  suggested_lib_deps: string[];
}

export interface SplitFunctionItem {
  func_id: string;
  source_fid: string;
  source_firmware_name: string;
  source_author: string;
  source_github: string;
  downloads: number;
  function_name: string;
  category: string;
  description: string;
  estimated_flash_kb: number;
  mapped_module_id: string | null;
  mapped_flag?: string | null;
  forge_spec: SplitFunctionForgeSpec | null;
  board_compatible: boolean;
  incompatible_reason?: string | null;
}

export interface SplitFirmwareGroup {
  fid: string;
  name: string;
  author: string;
  category: string;
  description: string;
  github: string;
  downloads: number;
  likes: number | null;
  version: string;
  functions: SplitFunctionItem[];
}

export interface SplitFunctionsResponse {
  board_id: string | null;
  source: "live" | "cache";
  ai_enriched: boolean;
  ai_note: string;
  firmwares: SplitFirmwareGroup[];
  total_functions: number;
}

export interface MergeSelectedFunctionsPayload {
  board_id: string;
  selected_functions: SplitFunctionItem[];
  features: string[];
  config: Record<string, string | number | boolean | null>;
  custom_rule_prompt?: string;
  max_retries?: number;
}

export interface SaveCustomModulePayload {
  slug: string;
  name: string;
  category?: string;
  flag?: string;
  description?: string;
  github_url?: string;
  lib_deps: string[];
  code: string;
}

export function aiHeadersFromSettings(
  settings: AiSettings | null,
): Record<string, string> {
  if (!settings || !validateSettings(settings).ok) {
    return {};
  }
  const headers: Record<string, string> = {
    "X-AI-Provider": settings.provider,
    "X-AI-Base-Url": settings.baseUrl.trim(),
    "X-AI-Model": settings.model.trim(),
  };
  if (settings.apiKey.trim()) {
    headers["X-AI-Api-Key"] = settings.apiKey.trim();
  }
  return headers;
}

export async function searchM5Burner(
  params: {
    q?: string;
    board?: string;
    category?: string;
    limit?: number;
    strictBoard?: boolean;
    sortBy?: "rank" | "downloads";
  },
  signal?: AbortSignal,
): Promise<M5BurnerSearchResponse> {
  const qs = new URLSearchParams();
  if (params.q) qs.set("q", params.q);
  if (params.board) qs.set("board", params.board);
  if (params.category && params.category !== "All") {
    qs.set("category", params.category);
  }
  if (params.limit) qs.set("limit", String(params.limit));
  if (params.strictBoard !== undefined) {
    qs.set("strict_board", params.strictBoard ? "true" : "false");
  }
  if (params.sortBy) qs.set("sort_by", params.sortBy);

  const res = await fetch(`${API_ORIGIN}/api/m5burner/search?${qs.toString()}`, {
    signal,
    cache: "no-store",
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(
      typeof body?.detail === "string"
        ? body.detail
        : `M5Burner catalog search failed (HTTP ${res.status})`,
    );
  }
  return body as M5BurnerSearchResponse;
}

export interface StreamCallbacks {
  onJobId?: (jobId: string) => void;
  onStage?: (stage: BackendStage & { stage: number }) => void;
  onDiscovery?: (references: M5BurnerItem[]) => void;
  onSynthesis?: (data: { features: string[]; partition: string }) => void;
  onForgeModule?: (data: ForgeLiveInfo) => void;
  onForgeHeal?: (data: { attempt: number; note: string; slug: string }) => void;
  onUartLine?: (line: string) => void;
}

export async function cancelBuildJob(jobId: string): Promise<{ cancelled: boolean }> {
  const trimmed = jobId.trim();
  if (!trimmed) return { cancelled: false };
  try {
    const res = await fetch(
      `${API_ORIGIN}/api/build/${encodeURIComponent(trimmed)}/cancel`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      },
    );
    return { cancelled: res.ok };
  } catch {
    return { cancelled: false };
  }
}

async function _streamPipeline(
  url: string,
  payload: unknown,
  aiSettings: AiSettings | null,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<DiscoverMergeResult> {
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/x-ndjson",
      ...aiHeadersFromSettings(aiSettings),
    },
    body: JSON.stringify(payload),
    signal,
  });

  const headerJobId = res.headers.get("x-job-id");
  if (headerJobId && headerJobId.trim()) {
    callbacks.onJobId?.(headerJobId.trim());
  }

  if (!res.ok) {
    const errBody = await res.json().catch(() => null);
    throw new Error(
      extractBackendError(
        errBody?.detail ?? errBody,
        errBody?.missing_fields,
        errBody?.invalid_fields ?? errBody?.fields,
      ) ?? `HTTP ${res.status}`,
    );
  }

  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json") || !res.body) {
    const jsonRes = (await res.json()) as DiscoverMergeResult;
    if (jsonRes?.job_id) callbacks.onJobId?.(jsonRes.job_id);
    return jsonRes;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResult: DiscoverMergeResult | null = null;

  const emitChunkLines = (raw: unknown) => {
    if (typeof raw !== "string") return;
    for (const ln of raw.split(/\r?\n/)) {
      if (ln.trim().length > 0) callbacks.onUartLine?.(ln.replace(/\r$/, ""));
    }
  };

  const handleLine = (line: string) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    let event: Record<string, unknown>;
    try {
      event = JSON.parse(trimmed) as Record<string, unknown>;
    } catch {
      return;
    }
    if (typeof event.job_id === "string" && event.job_id.trim()) {
      callbacks.onJobId?.(event.job_id.trim());
    }
    const kind = event.type;
    if (kind === "stage") {
      callbacks.onStage?.(event as unknown as BackendStage & { stage: number });
    } else if (kind === "discovery") {
      callbacks.onDiscovery?.((event.references as M5BurnerItem[]) ?? []);
    } else if (kind === "synthesis") {
      callbacks.onSynthesis?.({
        features: (event.features as string[]) ?? [],
        partition: String(event.partition ?? ""),
      });
    } else if (kind === "forge_module") {
      callbacks.onForgeModule?.({
        slug: String(event.slug ?? ""),
        filename: String(event.filename ?? ""),
        github_url: typeof event.github_url === "string" ? event.github_url : "",
        lib_deps: Array.isArray(event.lib_deps)
          ? event.lib_deps.map(String)
          : [],
      });
    } else if (kind === "forge_heal") {
      callbacks.onForgeHeal?.({
        attempt: Number(event.attempt ?? 1),
        note: String(event.note ?? ""),
        slug: String(event.slug ?? ""),
      });
    } else if (
      kind === "uart" ||
      kind === "stdout" ||
      kind === "pio_stdout" ||
      kind === "pio" ||
      kind === "log" ||
      kind === "compile_log"
    ) {
      emitChunkLines(event.line);
      emitChunkLines(event.text);
      emitChunkLines(event.stdout);
      emitChunkLines(event.chunk);
      emitChunkLines(event.message);
      if (Array.isArray(event.lines)) {
        for (const item of event.lines) emitChunkLines(item);
      }
    } else if (kind === "error") {
      const msg =
        extractBackendError(
          event.detail ?? event,
          event.missing_fields,
          event.invalid_fields ?? event.fields,
        ) ?? "AI pipeline failed";
      throw new Error(msg);
    } else if (kind === "complete") {
      finalResult = event.payload as DiscoverMergeResult;
      if (finalResult?.job_id) callbacks.onJobId?.(finalResult.job_id);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let nl = buffer.indexOf("\n");
    while (nl !== -1) {
      handleLine(buffer.slice(0, nl));
      buffer = buffer.slice(nl + 1);
      nl = buffer.indexOf("\n");
    }
  }
  if (buffer.trim()) handleLine(buffer);

  if (!finalResult) {
    throw new Error("Build stream ended before releasing firmware artifacts.");
  }
  return finalResult;
}

export function streamAiDiscoverAndMerge(
  payload: AiDiscoverMergePayload,
  aiSettings: AiSettings | null,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<DiscoverMergeResult> {
  return _streamPipeline(
    `${API_ORIGIN}/api/ai-discover-and-merge?stream=1`,
    payload,
    aiSettings,
    callbacks,
    signal,
  );
}

export function streamAiForgeModule(
  payload: AiForgeModulePayload,
  aiSettings: AiSettings | null,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<DiscoverMergeResult> {
  return _streamPipeline(
    `${API_ORIGIN}/api/ai-forge-module?stream=1`,
    payload,
    aiSettings,
    callbacks,
    signal,
  );
}

export async function splitM5BurnerFunctions(
  payload: {
    firmware_ids?: string[];
    firmwares?: M5BurnerItem[];
    board_id?: string | null;
  },
  aiSettings: AiSettings | null,
  signal?: AbortSignal,
): Promise<SplitFunctionsResponse> {
  const res = await fetch(`${API_ORIGIN}/api/m5burner/split-functions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...aiHeadersFromSettings(aiSettings),
    },
    body: JSON.stringify(payload),
    signal,
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(
      extractBackendError(body?.detail ?? body) ??
        `M5Burner function split failed (HTTP ${res.status})`,
    );
  }
  return body as SplitFunctionsResponse;
}

export function streamMergeSelectedFunctions(
  payload: MergeSelectedFunctionsPayload,
  aiSettings: AiSettings | null,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<DiscoverMergeResult> {
  return _streamPipeline(
    `${API_ORIGIN}/api/m5burner/merge-selected-functions?stream=1`,
    payload,
    aiSettings,
    callbacks,
    signal,
  );
}

export async function saveCustomModule(
  payload: SaveCustomModulePayload,
  signal?: AbortSignal,
): Promise<{
  saved: boolean;
  feature_id: string;
  flag: string;
  module_path: string;
  github_url: string;
}> {
  const res = await fetch(`${API_ORIGIN}/api/catalog/save-custom-module`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(extractBackendError(body?.detail) ?? `HTTP ${res.status}`);
  }
  return body;
}

export const INITIAL_5_STAGES: BackendStage[] = [
  {
    stage: 1,
    id: "discover",
    name: "1. M5Burner Likes/Downloads Discovery",
    status: "pending",
    summary: "Waiting to query top-liked community firmwares",
    log: [],
  },
  {
    stage: 2,
    id: "merge",
    name: "2. AI C++ Function Merge",
    status: "pending",
    summary: "Map requested functions to #ifdef modules & safe GPIOs",
    log: [],
  },
  {
    stage: 3,
    id: "compile",
    name: "3. PlatformIO Compile",
    status: "pending",
    summary: "Compile merged C++ project to firmware.bin",
    log: [],
  },
  {
    stage: 4,
    id: "boot",
    name: "4. QEMU Simulation Boot Test",
    status: "pending",
    summary: "Boot 4MB qemu_flash.bin & scan serial UART",
    log: [],
  },
  {
    stage: 5,
    id: "flash",
    name: "5. Ready to Flash",
    status: "pending",
    summary: "Expose .bin, 4MB full image, .zip & WebUSB manifest",
    log: [],
  },
];
