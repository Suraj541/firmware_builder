"use client";

import { useMemo } from "react";
import { Chip, Led, SilkLabel } from "@/components/ui";
import { detectPinConflicts, detectPinWarnings, pinKeyLabel } from "@/lib/conflicts";
import type { PinConflict } from "@/lib/conflicts";
import { PIN_FIELDS, featureForPinKey, pinOptions } from "@/lib/pins";
import type { Board, Catalog } from "@/types/catalog";

/**
 * GPIO assignment with live safety alerts.
 *
 * Every dropdown lists the full pin set with unsafe choices disabled and labelled
 * (strapping, input-only, or already used), and the alert strip recomputes from
 * the current selection on every change — so a conflict shows the moment it
 * exists, not only when the build is attempted.
 */
export function GpioPanel({
  catalog,
  board,
  enabled,
  pins,
  onChange,
}: {
  catalog: Catalog;
  board: Board;
  enabled: readonly string[];
  pins: Readonly<Record<string, number>>;
  onChange: (key: string, pin: number) => void;
}) {
  const keys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);

  const conflicts = useMemo(
    () => detectPinConflicts(catalog, board, enabled, pins),
    [catalog, board, enabled, pins],
  );
  const warnings = useMemo(
    () => detectPinWarnings(catalog, board, enabled, pins),
    [catalog, board, enabled, pins],
  );
  const byKey = useMemo(() => {
    const map = new Map<string, PinConflict[]>();
    for (const conflict of [...conflicts, ...warnings]) {
      for (const key of conflict.keys) {
        const list = map.get(key) ?? [];
        list.push(conflict);
        map.set(key, list);
      }
    }
    return map;
  }, [conflicts, warnings]);

  if (keys.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-bench-600 px-4 py-5 text-center text-xs leading-relaxed text-ink-faint">
        Enable a module that drives a pin (DHT22, Relay, or OLED) to assign GPIOs.
        <br />
        Wi-Fi, MQTT and OTA need no pin configuration.
      </p>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5">
        <Chip>{board.safe_gpio.length} safe</Chip>
        {board.input_only_gpio.length > 0 && (
          <Chip tone="warn">{board.input_only_gpio.length} input-only</Chip>
        )}
        <Chip tone="bad">{board.blocked_strapping_gpio.length} strapping</Chip>
        <SilkLabel className="ml-auto">
          {keys.length} assignment{keys.length === 1 ? "" : "s"}
        </SilkLabel>
      </div>

      <ul className="grid gap-3 sm:grid-cols-2">
        {keys.map((key) => {
          const feature = featureForPinKey(catalog, key);
          if (!feature) return null;
          const options = pinOptions(board, feature);
          const rowConflicts = byKey.get(key) ?? [];
          const hasError = rowConflicts.some((c) => c.severity === "error");
          const current = pins[key];
          return (
            <li key={key}>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label htmlFor={`pin-${key}`} className="label-silk">
                  {pinKeyLabel(key)}
                </label>
                <span className="font-mono text-[10px] text-ink-faint">
                  {feature.module ?? feature.id}
                </span>
              </div>
              <select
                id={`pin-${key}`}
                value={current ?? ""}
                aria-invalid={hasError ? true : undefined}
                aria-describedby={rowConflicts.length ? `pin-alert-${key}` : undefined}
                onChange={(event) => onChange(key, Number(event.target.value))}
                className={`field font-mono ${
                  hasError ? "[border-color:var(--color-flare)]" : ""
                }`}
              >
                {(current === undefined || !options.some((o) => o.pin === current)) && (
                  <option value={current ?? ""} disabled>
                    {current === undefined ? "Select a pin…" : `GPIO${current} (unavailable)`}
                  </option>
                )}
                {options.map((option) => (
                  <option key={option.pin} value={option.pin} disabled={option.disabled}>
                    GPIO{option.pin}
                    {option.reason ? ` — ${option.reason}` : ""}
                  </option>
                ))}
              </select>
              {rowConflicts.length > 0 && (
                <ul id={`pin-alert-${key}`} className="mt-1.5 space-y-1">
                  {rowConflicts.map((conflict, index) => (
                    <li
                      key={index}
                      className={`flex items-start gap-1.5 text-[11px] leading-snug ${
                        conflict.severity === "error" ? "text-flare" : "text-amber"
                      }`}
                    >
                      <Led
                        tone={conflict.severity === "error" ? "bad" : "warn"}
                        label={conflict.severity}
                      />
                      <span>{conflict.message}</span>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>

      {conflicts.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-flare/40 bg-flare/[0.05] px-3 py-2 text-[11px] leading-relaxed text-flare"
        >
          <p className="font-medium">
            {conflicts.length} pin conflict{conflicts.length === 1 ? "" : "s"} — the
            build will be blocked until resolved.
          </p>
        </div>
      )}
    </div>
  );
}
