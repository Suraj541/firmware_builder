"use client";

import { espManifest } from "@/lib/manifest";
import { useBuild, useEspWebTools } from "@/lib/useBuild";
import type { Board } from "@/types/catalog";
import { useEffect, useMemo } from "react";

export function BuildPanel({
  board,
  payload,
  blockedReason,
}: {
  board: Board | null;
  payload: { board_id: string; features: string[]; config: Record<string, string | number> };
  blockedReason: string | null;
}) {
  const { phase, build } = useBuild();
  const espLoaded = useEspWebTools();

  const manifestHref = useMemo(() => {
    if (phase.kind !== "done" || !board) return null;
    return URL.createObjectURL(
      new Blob(
        [
          espManifest(
            board,
            phase.result.bin_url,
            `${board.name} custom firmware`,
            `build-${phase.result.job_id}`,
          ),
        ],
        { type: "application/manifest+json" },
      ),
    );
  }, [phase, board]);

  useEffect(() => {
    if (!manifestHref) return;
    return () => URL.revokeObjectURL(manifestHref);
  }, [manifestHref]);

  const building = phase.kind === "building";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={() => build(payload)}
          disabled={building || blockedReason !== null}
          aria-busy={building}
          className="inline-flex items-center gap-2 rounded-lg bg-sky-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-sky-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-500 disabled:cursor-not-allowed disabled:bg-zinc-400 dark:disabled:bg-zinc-700"
        >
          {building && <Spinner />}
          {building ? "Compiling firmware…" : "Build Firmware"}
        </button>
        {blockedReason && (
          <p className="text-xs text-red-600 dark:text-red-400">{blockedReason}</p>
        )}
      </div>

      {phase.kind === "error" && (
        <pre
          role="alert"
          className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-300"
        >
          {phase.message}
        </pre>
      )}

      {phase.kind === "done" && (
        <BuildResultView
          result={phase.result}
          board={board}
          manifestHref={manifestHref}
          espLoaded={espLoaded}
        />
      )}
    </div>
  );
}

function BuildResultView({
  result,
  board,
  manifestHref,
  espLoaded,
}: {
  result: { job_id: string; bin_url: string; board: string; features: string[]; partition: string };
  board: Board | null;
  manifestHref: string | null;
  espLoaded: boolean;
}) {
  return (
    <div className="space-y-4 rounded-xl border border-emerald-300 bg-emerald-50/60 p-4 dark:border-emerald-800 dark:bg-emerald-950/30">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-zinc-600 dark:text-zinc-300">
        <span className="font-semibold text-emerald-800 dark:text-emerald-300">
          Build complete
        </span>
        <span className="font-mono">{result.board}</span>
        <span className="font-mono">{result.partition}</span>
        <span className="font-mono">{result.features.join(" · ")}</span>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <a
          href={result.bin_url}
          download={`${result.board}-${result.job_id}.bin`}
          className="inline-flex items-center gap-2 rounded-lg border border-zinc-300 bg-white px-4 py-2 text-sm font-medium text-zinc-800 shadow-sm transition hover:bg-zinc-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-500 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
        >
          Download .bin
        </a>
        {manifestHref &&
          (espLoaded ? (
            <esp-web-install-button manifest={manifestHref} />
          ) : (
            <span className="text-xs text-zinc-500 dark:text-zinc-400">
              Loading installer…
            </span>
          ))}
      </div>

      <p className="text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
        Plug in your {board?.name ?? "board"} with a data-capable USB cable, then
        click <strong>Connect</strong>. Flashing needs Chrome or Edge on{" "}
        <span className="font-mono">localhost</span> or HTTPS. Hold{" "}
        <strong>BOOT</strong> if the serial port is not detected.
      </p>
    </div>
  );
}

function Spinner() {
  return (
    <svg className="size-4 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle
        className="opacity-25"
        cx="12"
        cy="12"
        r="10"
        stroke="currentColor"
        strokeWidth="4"
      />
      <path
        className="opacity-90"
        fill="currentColor"
        d="M4 12a8 8 0 0 1 8-8v4a4 4 0 0 0-4 4H4z"
      />
    </svg>
  );
}
