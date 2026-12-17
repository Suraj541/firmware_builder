"use client";

import { PIN_FIELDS, boardPins, featureForPinKey, pinOptions } from "@/lib/pins";
import type { Board, Catalog } from "@/types/catalog";

export function PinAssignments({
  catalog,
  board,
  enabled,
  pins,
  taken,
  onChange,
}: {
  catalog: Catalog;
  board: Board;
  enabled: readonly string[];
  pins: Record<string, number>;
  /** pin -> feature name already assigned to it (excluding the current row) */
  taken: (key: string) => Map<number, string>;
  onChange: (key: string, pin: number) => void;
}) {
  const keys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);

  const blocked = [
    ...new Set([
      ...board.blocked_strapping_gpio,
      ...board.input_only_gpio,
    ]),
  ].sort((a, b) => a - b);

  return (
    <div className="space-y-4">
      <p className="text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
        {boardPins(board).length} pins documented on {board.name}.{" "}
        {blocked.length > 0 && (
          <>
            <span className="font-mono">
              GPIO{blocked.join(", ")}
            </span>{" "}
            are excluded (strapping / input-only).
          </>
        )}
      </p>
      {keys.length === 0 ? (
        <p className="rounded-lg border border-dashed border-zinc-300 px-4 py-6 text-center text-sm text-zinc-500 dark:border-zinc-700 dark:text-zinc-400">
          Enable DHT22, Relay, or OLED to assign GPIO pins.
        </p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {keys.map((key) => {
            const feature = featureForPinKey(catalog, key);
            if (!feature) return null;
            const options = pinOptions(board, feature, taken(key));
            const label = key.replace(/_/g, " ").toUpperCase();
            return (
              <li key={key}>
                <label
                  htmlFor={`pin-${key}`}
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-zinc-500 dark:text-zinc-400"
                >
                  {label}
                </label>
                <select
                  id={`pin-${key}`}
                  value={pins[key] ?? ""}
                  onChange={(event) => onChange(key, Number(event.target.value))}
                  className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-mono text-sm text-zinc-900 shadow-sm focus:border-sky-500 focus:outline-2 focus:outline-offset-0 focus:outline-sky-500 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
                >
                  {options.map((option) => (
                    <option
                      key={option.pin}
                      value={option.pin}
                      disabled={option.disabled}
                    >
                      GPIO{option.pin}
                      {option.reason ? ` — ${option.reason}` : ""}
                    </option>
                  ))}
                </select>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
