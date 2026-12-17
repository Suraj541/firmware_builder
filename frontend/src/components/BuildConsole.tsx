"use client";

import { ConsoleLog } from "@/components/ConsoleLog";
import { FlashStage } from "@/components/FlashStage";
import { StageRail } from "@/components/StageRail";
import type { ConsoleLine, PipelineState, StageId } from "@/lib/pipeline";
import type { BootReport } from "@/lib/bootSim";
import type { BuildResult } from "@/lib/useBuild";
import type { Board } from "@/types/catalog";

/**
 * The Build & Simulation Console.
 *
 * Stages 1-3 are driven by usePipeline (validation, the real compile, the boot
 * model). Stage 4 is the real <esp-web-install-button>: its "state-changed"
 * event is wired so the console reflects true Web Serial flashing.
 */
export function BuildConsole({
  board,
  stages,
  lines,
  result,
  boot,
  readyToFlash,
  running,
  onFlashState,
}: {
  board: Board | null;
  stages: PipelineState;
  lines: ConsoleLine[];
  result: BuildResult | null;
  boot: BootReport | null;
  running: boolean;
  readyToFlash: boolean;
  onFlashState: (status: PipelineState[StageId]["status"], summary: string) => void;
}) {
  return (
    <div className="space-y-3">
      <StageRail stages={stages} />

      <FlashStage
        board={board}
        result={result}
        stageStatus={stages.flash.status}
        summary={stages.flash.summary}
        readyToFlash={readyToFlash}
        running={running}
        onFlashState={onFlashState}
      />

      <ConsoleLog lines={lines} />

      {boot && boot.warnings.length > 0 && (
        <div className="rounded-lg border border-amber/30 bg-amber/[0.04] px-3 py-2 text-[11px] text-amber">
          {boot.warnings.map((warning) => (
            <p key={warning}>⚠ {warning}</p>
          ))}
        </div>
      )}
    </div>
  );
}
