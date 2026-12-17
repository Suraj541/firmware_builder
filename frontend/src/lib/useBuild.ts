"use client";

import { useEffect, useRef, useState } from "react";

export const API_ORIGIN = "http://localhost:8000";
export const BUILD_API = `${API_ORIGIN}/api/build`;

export interface BuildRequestPayload {
  board_id: string;
  features: string[];
  config: Record<string, string | number>;
}

/** Backend response; manifest_url/bin_url are paths relative to API_ORIGIN. */
export interface BuildResult {
  job_id: string;
  board_id: string;
  features: string[];
  partition: string;
  manifest_url: string;
  bin_url: string;
}

export type BuildPhase =
  | { kind: "idle" }
  | { kind: "building" }
  | { kind: "done"; result: BuildResult }
  | { kind: "error"; message: string };

/** POST the selection to the FastAPI compiler and track progress. */
export function useBuild() {
  const [phase, setPhase] = useState<BuildPhase>({ kind: "idle" });
  const inFlight = useRef(false);

  // A changed selection makes a stale result misleading -> back to idle.
  function reset() {
    if (!inFlight.current) setPhase({ kind: "idle" });
  }

  async function build(payload: BuildRequestPayload) {
    if (inFlight.current) return;
    inFlight.current = true;
    setPhase({ kind: "building" });
    try {
      const response = await fetch(BUILD_API, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(formatError(body?.detail) ?? `HTTP ${response.status}`);
      }
      setPhase({ kind: "done", result: body as BuildResult });
    } catch (error) {
      setPhase({ kind: "error", message: describeError(error) });
    } finally {
      inFlight.current = false;
    }
  }

  return { phase, build, reset };
}

function describeError(error: unknown): string {
  if (error instanceof TypeError) {
    // fetch() rejects with TypeError when the backend is down / CORS-blocked.
    return "Build service unreachable. Is the backend running on http://localhost:8000?";
  }
  return error instanceof Error ? error.message : "Build failed";
}

function formatError(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI request-validation errors.
    return detail
      .map((item) =>
        typeof item?.msg === "string" ? item.msg : JSON.stringify(item),
      )
      .join("\n");
  }
  if (detail && typeof detail === "object") {
    const { error, fields, log_tail, ...rest } = detail as Record<string, unknown>;
    const lines: string[] = [];
    if (typeof error === "string") lines.push(error);
    if (fields && typeof fields === "object") {
      for (const [field, message] of Object.entries(
        fields as Record<string, unknown>,
      )) {
        lines.push(`• ${field}: ${String(message)}`);
      }
    }
    const leftovers = Object.entries(rest);
    if (leftovers.length) {
      lines.push(leftovers.map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(" · "));
    }
    if (typeof log_tail === "string" && log_tail) lines.push("", log_tail);
    return lines.join("\n") || JSON.stringify(detail);
  }
  return null;
}

/** Load the esp-web-tools custom element in the browser only. */
export function useEspWebTools(): boolean {
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let alive = true;
    import("esp-web-tools").then(() => {
      if (alive) setLoaded(true);
    });
    return () => {
      alive = false;
    };
  }, []);
  return loaded;
}
