"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";
import { bootSequence } from "@/lib/bootSim";
import type { BootReport } from "@/lib/bootSim";
import { detectPinConflicts, detectPinWarnings } from "@/lib/conflicts";
import { BUILD_STAGES, initialPipeline, resolvePartition } from "@/lib/pipeline";
import type {
  ConsoleLine,
  PipelineState,
  StageId,
  StageState,
} from "@/lib/pipeline";
import { ALL_PIN_KEYS } from "@/lib/pins";
import { API_ORIGIN, BUILD_API } from "@/lib/useBuild";
import type { BuildRequestPayload, BuildResult } from "@/lib/useBuild";
import { validateValue } from "@/lib/validate";
import type { Board, Catalog } from "@/types/catalog";

export interface PipelineContext {
  catalog: Catalog;
  board: Board | null;
  enabled: readonly string[];
  config: Readonly<Record<string, string>>;
  pins: Readonly<Record<string, number>>;
}

interface PipelineStateShape {
  stages: PipelineState;
  lines: ConsoleLine[];
  /** Set once stage 2 returns; feeds <esp-web-install-button>. */
  result: BuildResult | null;
  boot: BootReport | null;
  /** True while any of stages 1-3 is running. */
  running: boolean;
  /** True when stages 1-3 finished and the manifest is ready to flash. */
  readyToFlash: boolean;
  startedAt: number | null;
}

type Action =
  | { type: "reset" }
  | { type: "run/start"; startedAt: number }
  | { type: "stage"; id: StageId; patch: Partial<StageState> }
  | { type: "log"; line: ConsoleLine }
  | { type: "result"; result: BuildResult }
  | { type: "boot"; boot: BootReport }
  | { type: "run/end"; ok: boolean };

const INITIAL: PipelineStateShape = {
  stages: initialPipeline(),
  lines: [],
  result: null,
  boot: null,
  running: false,
  readyToFlash: false,
  startedAt: null,
};

function reducer(state: PipelineStateShape, action: Action): PipelineStateShape {
  switch (action.type) {
    case "reset":
      return { ...INITIAL };
    case "run/start":
      return { ...INITIAL, running: true, startedAt: action.startedAt };
    case "stage":
      return {
        ...state,
        stages: {
          ...state.stages,
          [action.id]: { ...state.stages[action.id], ...action.patch },
        },
      };
    case "log":
      return { ...state, lines: [...state.lines, action.line] };
    case "result":
      return { ...state, result: action.result };
    case "boot":
      return { ...state, boot: action.boot };
    case "run/end":
      return { ...state, running: false, readyToFlash: action.ok };
    default:
      return state;
  }
}

/** Wall-clock ms since the run began, for the console gutter. */
function stamp(startedAt: number | null): number {
  return startedAt === null ? 0 : Date.now() - startedAt;
}

function formatError(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (typeof item?.msg === "string" ? item.msg : JSON.stringify(item)))
      .join("\n");
  }
  if (detail && typeof detail === "object") {
    const { error, fields, log_tail, ...rest } = detail as Record<string, unknown>;
    const out: string[] = [];
    if (typeof error === "string") out.push(error);
    if (fields && typeof fields === "object") {
      for (const [k, v] of Object.entries(fields as Record<string, unknown>)) {
        out.push(`• ${k}: ${String(v)}`);
      }
    }
    if (typeof log_tail === "string" && log_tail.trim()) {
      out.push("", log_tail.trim());
    }
    if (!out.length) out.push(JSON.stringify(rest));
    return out.join("\n");
  }
  return fallback;
}

/**
 * Drives stages 1 → 3 of the console. Stage 4 (flash) is driven by the user
 * clicking <esp-web-install-button>; its state is owned by BuildConsole.
 *
 * Stage 1 is a local pre-flight that mirrors the backend's rules; stage 2 is
 * the real network compile; stage 3 is the boot model in lib/bootSim.ts.
 */
export function usePipeline() {
  const [state, dispatch] = useReducer(reducer, INITIAL);
  const runIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  // A new run or an unmount cancels an in-flight fetch.
  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  const reset = useCallback(() => {
    abortRef.current?.abort();
    dispatch({ type: "reset" });
  }, []);

  /** Stage 4 feedback: the flash button reports its own progress. */
  const reportFlash = useCallback(
    (status: StageState["status"], summary: string) => {
      dispatch({
        type: "stage",
        id: "flash",
        patch: { status, summary, progress: status === "success" ? 1 : 0 },
      });
    },
    [],
  );

  const start = useCallback(
    async (ctx: PipelineContext, payload: BuildRequestPayload) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const startedAt = Date.now();
      runIdRef.current += 1;
      const myRun = runIdRef.current;
      dispatch({ type: "run/start", startedAt });

      const log = (stage: StageId, level: ConsoleLine["level"], text: string) => {
        if (runIdRef.current !== myRun) return;
        dispatch({ type: "log", line: { stage, level, text, at: stamp(startedAt) } });
      };

      // ---------- Stage 1: AI Rule Validation (local pre-flight) ----------
      const t1 = Date.now();
      dispatch({
        type: "stage",
        id: "validate",
        patch: { status: "running", progress: 0.15, startedAt: Date.now() },
      });
      log("validate", "info", "Checking selection against features_catalog.jsonâ€¦");

      if (!ctx.board) {
        dispatch({
          type: "stage",
          id: "validate",
          patch: {
            status: "error",
            progress: 1,
            summary: "No board selected",
            endedAt: Date.now(),
          },
        });
        log("validate", "error", "No board selected.");
        dispatch({ type: "run/end", ok: false });
        return;
      }

      const board = ctx.board;
      const problems: string[] = [];

      // Required non-GPIO config fields.
      const requiredFields = ctx.enabled
        .flatMap(
          (fid) => ctx.catalog.features.find((f) => f.id === fid)?.config_fields ?? [],
        )
        .filter((key) => !ALL_PIN_KEYS.has(key));
      for (const key of requiredFields) {
        const error = validateValue(key, ctx.config[key] ?? "");
        if (error) problems.push(`${key}: ${error}`);
      }

      // GPIO safety: strapping, input-only, duplicates.
      for (const conflict of detectPinConflicts(ctx.catalog, board, ctx.enabled, ctx.pins)) {
        problems.push(conflict.message);
      }

      // Dependency closure (the backend re-checks this server-side).
      for (const fid of ctx.enabled) {
        const deps = ctx.catalog.features.find((f) => f.id === fid)?.requires ?? [];
        for (const dep of deps) {
          if (!ctx.enabled.includes(dep)) {
            problems.push(`${fid} requires ${dep}, which is not enabled.`);
          }
        }
      }

      const partition = resolvePartition(ctx.catalog, ctx.enabled);
      log(
        "validate",
        "info",
        `Board ${board.board_id} (${board.chip_family}, ${board.flash_size_mb ?? "?"} MB). ` +
          `${ctx.enabled.length} feature(s) enabled.`,
      );
      log(
        "validate",
        "info",
        `Partition rule â†’ ${partition.file} (${partition.otaCapable ? "OTA-capable" : "single slot"}).`,
      );

      for (const warning of detectPinWarnings(ctx.catalog, board, ctx.enabled, ctx.pins)) {
        log("validate", "warn", warning.message);
      }

      // Small deliberate pause so the stage is legible; cancelled if the user
      // changes the selection mid-run.
      await new Promise((resolve) => setTimeout(resolve, 220));
      if (runIdRef.current !== myRun) return;

      if (problems.length > 0) {
        for (const problem of problems) log("validate", "error", problem);
        dispatch({
          type: "stage",
          id: "validate",
          patch: {
            status: "error",
            progress: 1,
            summary: `${problems.length} rule violation(s)`,
            endedAt: Date.now(),
          },
        });
        dispatch({ type: "run/end", ok: false });
        return;
      }

      dispatch({
        type: "stage",
        id: "validate",
        patch: {
          status: "success",
          progress: 1,
          summary: `${ctx.enabled.length} feature(s), 0 conflicts Â· ${Date.now() - t1} ms`,
          endedAt: Date.now(),
        },
      });
      log("validate", "ok", "All catalog, GPIO, and dependency rules passed.");

      // ---------- Stage 2: C++ Feature Merge & Compile (real) ----------
      dispatch({
        type: "stage",
        id: "compile",
        patch: { status: "running", progress: 0.05, startedAt: Date.now() },
      });
      log("compile", "info", `POST ${BUILD_API}`);
      log("compile", "info", "Merging *_mod.h modules and rendering user_config.hâ€¦");

      // A build can legitimately take minutes (cold toolchain download), so the
      // bar creeps toward 0.9 on a timer instead of stalling at 0.
      const tick = setInterval(() => {
        if (runIdRef.current !== myRun) return;
        dispatch({
          type: "stage",
          id: "compile",
          patch: { progress: 0.05 + Math.min(0.85, (Date.now() - t1) / 240_000) },
        });
      }, 900);

      try {
        const response = await fetch(BUILD_API, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal: controller.signal,
        });
        const body = await response.json().catch(() => null);
        if (runIdRef.current !== myRun) return;

        if (!response.ok) {
          const message = formatError(body?.detail, `HTTP ${response.status}`);
          for (const line of message.split("\n").slice(0, 14)) {
            if (line.trim()) log("compile", "error", line.trim());
          }
          dispatch({
            type: "stage",
            id: "compile",
            patch: {
              status: "error",
              progress: 1,
              summary: `Build failed (HTTP ${response.status})`,
              endedAt: Date.now(),
            },
          });
          dispatch({ type: "run/end", ok: false });
          return;
        }

        const result = body as BuildResult;
        dispatch({ type: "result", result });
        dispatch({
          type: "stage",
          id: "compile",
          patch: {
            status: "success",
            progress: 1,
            summary: `${result.partition} Â· job ${result.job_id.slice(0, 8)}`,
            endedAt: Date.now(),
          },
        });
        log(
          "compile",
          "ok",
          `firmware.bin ready â€” features [${result.features.join(", ") || "base"}], partition ${result.partition}.`,
        );
        log("compile", "info", `Manifest ${API_ORIGIN}${result.manifest_url}`);

        // ---------- Stage 3: Simulated Environment Boot Test ----------
        dispatch({
          type: "stage",
          id: "boot",
          patch: { status: "running", progress: 0.2, startedAt: Date.now() },
        });
        log("boot", "info", "Booting the merged configuration in the modelâ€¦");

        const boot = bootSequence(ctx.catalog, board, ctx.enabled);
        for (const step of boot.steps) {
          await new Promise((resolve) => setTimeout(resolve, 90));
          if (runIdRef.current !== myRun) return;
          log(
            "boot",
            step.level,
            `${step.call} â€” ${step.detail}${step.heap ? ` (+${step.heap} B)` : ""}`,
          );
        }

        for (const warning of boot.warnings) log("boot", "warn", warning);
        for (const error of boot.errors) log("boot", "error", error);

        const pct = Math.min(
          100,
          Math.round((boot.heapUsed / boot.heapTotal) * 100),
        );
        log(
          "boot",
          boot.ok ? "ok" : "error",
          `Estimated heap use ${pct}% (${boot.heapUsed.toLocaleString()} / ${boot.heapTotal.toLocaleString()} B).`,
        );

        dispatch({ type: "boot", boot });
        dispatch({
          type: "stage",
          id: "boot",
          patch: {
            status: boot.ok ? (boot.warnings.length ? "warning" : "success") : "error",
            progress: 1,
            summary: boot.ok
              ? `Booted Â· ${pct}% heap${boot.warnings.length ? ` Â· ${boot.warnings.length} warning(s)` : ""}`
              : `${boot.errors.length} boot error(s)`,
            endedAt: Date.now(),
          },
        });

        if (boot.ok) {
          dispatch({
            type: "stage",
            id: "flash",
            patch: {
              status: "pending",
              progress: 0,
              summary: "Waiting for a USB device",
            },
          });
          log(
            "flash",
            "info",
            "Plug in the board and press Connect to flash over Web Serial.",
          );
        }
        dispatch({ type: "run/end", ok: boot.ok });
      } catch (error) {
        if (runIdRef.current !== myRun) return;
        if (error instanceof DOMException && error.name === "AbortError") return;
        const message =
          error instanceof TypeError
            ? "Build service unreachable. Is the backend running on http://localhost:8000?"
            : error instanceof Error
              ? error.message
              : "Build failed";
        log("compile", "error", message);
        dispatch({
          type: "stage",
          id: "compile",
          patch: {
            status: "error",
            progress: 1,
            summary: "Build service unreachable",
            endedAt: Date.now(),
          },
        });
        dispatch({ type: "run/end", ok: false });
      } finally {
        clearInterval(tick);
      }
    },
    [],
  );

  return { state, start, reset, reportFlash };
}

export { BUILD_STAGES };
