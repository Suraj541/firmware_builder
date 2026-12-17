"use client";

import { useEffect, useRef } from "react";
import { SilkLabel } from "@/components/ui";
import type { ConsoleLine } from "@/lib/pipeline";

export function ConsoleLog({ lines }: { lines: ConsoleLine[] }) {
  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [lines.length]);

  return (
    <div className="overflow-hidden rounded-lg border border-bench-700 bg-bench-950/80">
      <div className="flex items-center justify-between border-b border-bench-700 px-3 py-1.5">
        <SilkLabel>Console</SilkLabel>
        <span className="font-mono text-[10px] text-ink-faint">
          {lines.length} line{lines.length === 1 ? "" : "s"}
        </span>
      </div>
      <div
        ref={logRef}
        role="log"
        aria-live="polite"
        aria-label="Build console output"
        className="console-fade h-52 overflow-y-auto px-3 py-2 font-mono text-[11px] leading-relaxed"
      >
        {lines.length === 0 ? (
          <p className="text-ink-faint">
            No output yet. Configure a board and press Build &amp; Simulate.
          </p>
        ) : (
          lines.map((line, index) => (
            <div key={index} className="flex gap-2">
              <span className="w-8 shrink-0 select-none text-right text-ink-faint">
                {String(line.at).padStart(5, " ")}
              </span>
              <span
                className={`w-14 shrink-0 select-none ${
                  line.level === "error"
                    ? "text-flare"
                    : line.level === "warn"
                      ? "text-amber"
                      : line.level === "ok"
                        ? "text-phosphor-soft"
                        : "text-ink-faint"
                }`}
              >
                {line.stage}
              </span>
              <span
                className={`min-w-0 break-words ${
                  line.level === "error"
                    ? "text-flare"
                    : line.level === "warn"
                      ? "text-amber"
                      : "text-ink-dim"
                }`}
              >
                {line.text}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
