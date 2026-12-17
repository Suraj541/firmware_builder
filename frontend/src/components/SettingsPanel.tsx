"use client";

import { useMemo } from "react";
import { Led, SilkLabel } from "@/components/ui";
import { ALL_PIN_KEYS } from "@/lib/pins";
import { CONFIG_FIELDS, validateValue } from "@/lib/validate";
import type { Catalog } from "@/types/catalog";

/**
 * Non-GPIO configuration (SSID, passwords, broker host, OTA hostname…).
 * Errors appear per field, and the summary line doubles as the pre-build gate
 * indicator so the user knows why the Build button may be disabled.
 */
export function SettingsPanel({
  catalog,
  enabled,
  values,
  onChange,
}: {
  catalog: Catalog;
  enabled: readonly string[];
  values: Readonly<Record<string, string>>;
  onChange: (key: string, value: string) => void;
}) {
  const fields = useMemo(
    () =>
      catalog.features
        .filter((feature) => enabled.includes(feature.id))
        .flatMap((feature) => feature.config_fields ?? [])
        .filter((key) => !ALL_PIN_KEYS.has(key)),
    [catalog, enabled],
  );

  const errors = useMemo(() => {
    const map = new Map<string, string>();
    for (const key of fields) {
      const value = values[key] ?? "";
      const error = value === "" ? null : validateValue(key, value);
      if (error) map.set(key, error);
    }
    return map;
  }, [fields, values]);

  if (fields.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-bench-600 px-4 py-5 text-center text-xs leading-relaxed text-ink-faint">
        No settings required for this selection.
      </p>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-1.5">
        <SilkLabel>
          {fields.length} field{fields.length === 1 ? "" : "s"}
        </SilkLabel>
        <span className="ml-auto flex items-center gap-1.5 text-[11px]">
          <Led
            tone={errors.size ? "bad" : "ok"}
            label={errors.size ? "invalid values" : "values valid"}
          />
          <span className={errors.size ? "text-flare" : "text-phosphor"}>
            {errors.size ? `${errors.size} invalid` : "all valid"}
          </span>
        </span>
      </div>

      <ul className="grid gap-3.5 sm:grid-cols-2">
        {fields.map((key) => {
          const rule = CONFIG_FIELDS[key] ?? {
            label: key,
            kind: "text" as const,
            placeholder: "",
          };
          const value = values[key] ?? "";
          const error = errors.get(key);
          return (
            <li key={key}>
              <label htmlFor={`config-${key}`} className="label-silk mb-1 block">
                {rule.label}
              </label>
              <input
                id={`config-${key}`}
                type={rule.kind === "password" ? "password" : "text"}
                value={value}
                placeholder={rule.placeholder}
                autoComplete={rule.autoComplete ?? "off"}
                spellCheck={false}
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? `config-error-${key}` : undefined}
                onChange={(event) => onChange(key, event.target.value)}
                className={`field ${error ? "[border-color:var(--color-flare)]" : ""}`}
              />
              {error ? (
                <p
                  id={`config-error-${key}`}
                  role="alert"
                  className="mt-1 text-[11px] text-flare"
                >
                  {error}
                </p>
              ) : rule.hint ? (
                <p className="mt-1 text-[11px] text-ink-faint">{rule.hint}</p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
