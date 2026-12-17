"use client";

import { ALL_PIN_KEYS } from "@/lib/pins";
import { CONFIG_FIELDS, validateValue } from "@/lib/validate";
import type { Catalog } from "@/types/catalog";

export function ConfigFields({
  catalog,
  enabled,
  values,
  errors,
  onChange,
}: {
  catalog: Catalog;
  enabled: readonly string[];
  values: Record<string, string>;
  errors: Record<string, string>;
  onChange: (key: string, value: string) => void;
}) {
  const fields = catalog.features
    .filter((feature) => enabled.includes(feature.id))
    .flatMap((feature) => feature.config_fields ?? [])
    .filter((key) => !ALL_PIN_KEYS.has(key));

  if (fields.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-zinc-300 px-4 py-6 text-center text-sm text-zinc-500 dark:border-zinc-700 dark:text-zinc-400">
        No settings needed for this selection.
      </p>
    );
  }

  return (
    <ul className="grid gap-4 sm:grid-cols-2">
      {fields.map((key) => {
        const rule = CONFIG_FIELDS[key] ?? {
          label: key,
          kind: "text" as const,
          placeholder: "",
        };
        const value = values[key] ?? "";
        const error = errors[key] ?? (value ? validateValue(key, value) : null);
        return (
          <li key={key}>
            <label
              htmlFor={`config-${key}`}
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-zinc-500 dark:text-zinc-400"
            >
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
              aria-describedby={error ? `error-${key}` : undefined}
              onChange={(event) => onChange(key, event.target.value)}
              className={`w-full rounded-lg border bg-white px-3 py-2 text-sm text-zinc-900 shadow-sm focus:outline-2 focus:outline-offset-0 dark:bg-zinc-900 dark:text-zinc-100 ${
                error
                  ? "border-red-400 focus:outline-red-500"
                  : "border-zinc-300 focus:border-sky-500 focus:outline-sky-500 dark:border-zinc-700"
              }`}
            />
            {error ? (
              <p
                id={`error-${key}`}
                className="mt-1 text-xs text-red-600 dark:text-red-400"
              >
                {error}
              </p>
            ) : (
              rule.hint && (
                <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                  {rule.hint}
                </p>
              )
            )}
          </li>
        );
      })}
    </ul>
  );
}
