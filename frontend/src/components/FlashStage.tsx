"use client";

import { useEffect, useRef } from "react";
import { Chip, SilkLabel } from "@/components/ui";
import { flashLayout, hex } from "@/lib/pipeline";
import type { PipelineState, StageId } from "@/lib/pipeline";
import { API_ORIGIN, useEspWebTools } from "@/lib/useBuild";
import type { BuildResult } from "@/lib/useBuild";
import type { Board } from "@/types/catalog";

type FlashState = {
  state: "initializing" | "preparing" | "erasing" | "writing" | "finished" | "error";
  message?: string;
  details?: { percentage?: number };
};

const STATUS_TEXT: Record<FlashState["state"], string> = {
  initializing: "Opening serial port…",
  preparing: "Preparing image…",
  erasing: "Erasing flash…",
  writing: "Writing firmware…",
  finished: "Flash complete — board is rebooting",
  error: "Flash failed",
};

/**
 * Stage 4. This is the only stage that touches real hardware: the custom element
 * from esp-web-tools drives Web Serial, and its "state-changed" event is mapped
 * onto the console stage so progress is genuine rather than simulated.
 */
export function FlashStage({
  board,
  result,
  stageStatus,
  summary,
  readyToFlash,
  running,
  onFlashState,
}: {
  board: Board | null;
  result: BuildResult | null;
  stageStatus: PipelineState[StageId]["status"];
  summary?: string;
  readyToFlash: boolean;
  running: boolean;
  onFlashState: (status: PipelineState[StageId]["status"], summary: string) => void;
}) {
  const espLoaded = useEspWebTools();
  const containerRef = useRef<HTMLDivElement>(null);

  // Bridge the custom element's event to the pipeline state. The listener is
  // attached to the element itself because the event does not bubble out of
  // every esp-web-tools version.
  useEffect(() => {
    const element = containerRef.current?.querySelector("esp-web-install-button");
    if (!element) return;
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<FlashState>).detail;
      if (!detail?.state) return;
      const label = STATUS_TEXT[detail.state] ?? detail.state;
      const pct =
        detail.state === "writing" && typeof detail.details?.percentage === "number"
          ? ` ${Math.round(detail.details.percentage)}%`
          : "";
      if (detail.state === "error") {
        onFlashState("error", detail.message ? `Flash failed: ${detail.message}` : "Flash failed");
      } else if (detail.state === "finished") {
        onFlashState("success", "Flashed and rebooted");
      } else {
        onFlashState("running", `${label}${pct}`);
      }
    };
    element.addEventListener("state-changed", handler);
    return () => element.removeEventListener("state-changed", handler);
  }, [espLoaded, onFlashState]);

  if (!result || !board) {
    return (
      <div className="rounded-lg border border-dashed border-bench-600 px-3 py-4 text-center">
        <SilkLabel>Stage 04 — Flash</SilkLabel>
        <p className="mt-1.5 text-xs text-ink-faint">
          {running
            ? "Waiting for the build to finish…"
            : "Compile first, then flash the generated .bin over USB."}
        </p>
      </div>
    );
  }

  const manifestUrl = new URL(result.manifest_url, API_ORIGIN).toString();
  const binUrl = new URL(result.bin_url, API_ORIGIN).toString();
  const layout = flashLayout(board);
  const done = stageStatus === "success";

  return (
    <div
      className={`rounded-lg border px-3 py-3 ${
        done ? "border-phosphor/40 bg-phosphor/[0.04]" : "border-bench-700 bg-bench-850/60"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <SilkLabel>Stage 04 — Flash .bin via USB</SilkLabel>
        <Chip tone={done ? "ok" : "neutral"}>{summary ?? "ready"}</Chip>
        <span className="ml-auto font-mono text-[10px] text-ink-faint">
          {board.chip_family} · {board.flash_size_mb ?? "?"} MB
        </span>
      </div>

      {/* Real flash layout, mirrored from the backend manifest contract. */}
      <ul className="mt-2.5 grid gap-1 sm:grid-cols-2">
        {layout.map((part) => (
          <li
            key={part.name}
            className="flex items-baseline gap-2 font-mono text-[10px] text-ink-faint"
          >
            <span className="w-12 shrink-0 text-phosphor-soft">{hex(part.offset)}</span>
            <span className="truncate text-ink-dim">{part.name}</span>
            <span className="ml-auto hidden truncate text-ink-faint sm:block">
              {part.note}
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <div ref={containerRef} className="esp-flash">
          {espLoaded && readyToFlash ? (
            <esp-web-install-button manifest={manifestUrl} />
          ) : (
            <button type="button" className="btn-primary" disabled>
              {espLoaded ? "Compile to enable flashing" : "Loading installer…"}
            </button>
          )}
        </div>
        <a href={binUrl} download={`${result.board_id}-${result.job_id}.bin`} className="btn-ghost">
          Download .bin
        </a>
      </div>

      <p className="mt-2.5 text-[11px] leading-relaxed text-ink-faint">
        Requires Chrome or Edge on{" "}
        <span className="font-mono">localhost</span> or HTTPS. Use a data-capable
        USB cable; hold <strong className="text-ink-dim">BOOT</strong> if the port
        is not detected.
      </p>
    </div>
  );
}
