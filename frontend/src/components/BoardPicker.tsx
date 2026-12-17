"use client";

import type { Board } from "@/types/catalog";

export function BoardPicker({
  boards,
  value,
  onChange,
}: {
  boards: Record<string, Board>;
  value: string;
  onChange: (boardId: string) => void;
}) {
  return (
    <div role="radiogroup" aria-label="ESP board" className="grid gap-3 sm:grid-cols-2">
      {Object.entries(boards).map(([id, board]) => {
        const selected = id === value;
        return (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onChange(id)}
            className={`rounded-xl border p-4 text-left transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-500 ${
              selected
                ? "border-sky-500 bg-sky-50 ring-1 ring-sky-500 dark:bg-sky-950/40"
                : "border-zinc-200 hover:border-zinc-300 dark:border-zinc-800 dark:hover:border-zinc-700"
            }`}
          >
            <span className="flex items-center justify-between gap-2">
              <span className="font-medium text-zinc-900 dark:text-zinc-50">
                {board.name}
              </span>
              <span className="rounded-md bg-zinc-100 px-2 py-0.5 font-mono text-xs text-zinc-600 dark:bg-zinc-900 dark:text-zinc-400">
                {board.chip_family}
              </span>
            </span>
            <span className="mt-1 block font-mono text-xs text-zinc-500 dark:text-zinc-400">
              {id} · {board.flash_size_mb ?? "?"} MB flash · {board.safe_gpio.length} safe GPIO
            </span>
          </button>
        );
      })}
    </div>
  );
}
