"use client";

import { Led, Meter } from "@/components/ui";
import { BUILD_STAGES } from "@/lib/pipeline";
import type { PipelineState, StageId } from "@/lib/pipeline";

const LED: Record<string, "idle" | "ok" | "run" | "warn" | "bad"> = {
  pending: "idle",
  running: "run",
  success: "ok",
  warning: "warn",
  error: "bad",
  skipped: "idle",
};

export function StageRail({ stages }: { stages: PipelineState }) {
  return (
    <ol className="grid gap-2">
      {BUILD_STAGES.map((stage, index) => {
        const state = stages[stage.id as StageId];
        const active = state.status === "running";
        return (
          <li
            key={stage.id}
            className={`relative overflow-hidden rounded-lg border px-3 py-2.5 transition-colors ${
              active
                ? "border-phosphor/40 bg-phosphor/[0.04]"
                : state.status === "error"
                  ? "border-flare/30 bg-flare/[0.03]"
                  : "border-bench-700 bg-bench-850/60"
            }`}
          >
            <div className="flex items-center gap-2.5">
              <span className="font-mono text-[10px] text-ink-faint">
                0{index + 1}
              </span>
              <Led
                tone={LED[state.status] ?? "idle"}
                pulse={active}
                label={`${stage.label}: ${state.status}`}
              />
              <span
                className={`text-sm font-medium ${
                  state.status === "pending" ? "text-ink-faint" : "text-ink"
                }`}
              >
                {stage.label}
              </span>
              <span className="ml-auto hidden max-w-[45%] truncate text-right font-mono text-[10px] text-ink-faint sm:block">
                {state.summary ?? stage.detail}
              </span>
            </div>
            {active && (
              <div className="mt-2 pl-[3.1rem]">
                <Meter value={state.progress} label={`${stage.label} progress`} />
              </div>
            )}
            {active && (
              <span className="sweep pointer-events-none absolute inset-x-0 bottom-0 h-px" />
            )}
          </li>
        );
      })}
    </ol>
  );
}
