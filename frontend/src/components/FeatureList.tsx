"use client";

import type { Catalog, Feature } from "@/types/catalog";

export function FeatureList({
  catalog,
  enabled,
  requiredBy,
  onToggle,
}: {
  catalog: Catalog;
  enabled: readonly string[];
  requiredBy: (featureId: string) => string[];
  onToggle: (featureId: string, checked: boolean) => void;
}) {
  return (
    <ul className="grid gap-2 sm:grid-cols-2">
      {catalog.features.map((feature) => {
        const checked = enabled.includes(feature.id);
        const lockedBy = checked ? requiredBy(feature.id) : [];
        const locked = lockedBy.length > 0;
        return (
          <li key={feature.id}>
            <label
              className={`flex h-full cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${
                checked
                  ? "border-emerald-500/60 bg-emerald-50/60 dark:bg-emerald-950/30"
                  : "border-zinc-200 hover:border-zinc-300 dark:border-zinc-800 dark:hover:border-zinc-700"
              } ${locked ? "cursor-not-allowed" : ""}`}
            >
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-emerald-600"
                checked={checked}
                disabled={locked}
                onChange={(event) => onToggle(feature.id, event.target.checked)}
              />
              <span className="min-w-0">
                <span className="block text-sm font-medium text-zinc-900 dark:text-zinc-50">
                  {feature.name}
                </span>
                <FeatureHint
                  feature={feature}
                  catalog={catalog}
                  lockedBy={lockedBy}
                />
              </span>
            </label>
          </li>
        );
      })}
    </ul>
  );
}

function FeatureHint({
  feature,
  catalog,
  lockedBy,
}: {
  feature: Feature;
  catalog: Catalog;
  lockedBy: string[];
}) {
  const nameOf = (id: string) =>
    catalog.features.find((f) => f.id === id)?.name ?? id;
  const lines: string[] = [];

  if (feature.requires?.length) {
    lines.push(`Requires ${feature.requires.map(nameOf).join(" + ")}`);
  }
  if (lockedBy.length) {
    lines.push(`Required by ${lockedBy.map(nameOf).join(", ")}`);
  } else if (feature.optional_config_fields?.length) {
    lines.push("Optional settings use firmware defaults");
  }
  if (!lines.length) return null;

  return (
    <span className="mt-0.5 block text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
      {lines.join(" · ")}
    </span>
  );
}
