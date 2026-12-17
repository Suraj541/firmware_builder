"use client";

import { useMemo, useState } from "react";
import { FeatureTile, impliedBy } from "@/components/FeatureTile";
import { FEATURE_CATEGORIES } from "@/types/catalog";
import type { Catalog, Feature, FeatureCategory } from "@/types/catalog";

/** Case-insensitive match across the fields a user would actually search. */
function matches(feature: Feature, query: string): boolean {
  if (!query) return true;
  const haystack =
    `${feature.name} ${feature.id} ${feature.flag} ${feature.notes ?? ""}`.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((token) => haystack.includes(token));
}

export function FeatureCatalog({
  catalog,
  enabled,
  onToggle,
}: {
  catalog: Catalog;
  enabled: readonly string[];
  onToggle: (id: string, next: boolean) => void;
}) {
  const [category, setCategory] = useState<FeatureCategory>("All");
  const [query, setQuery] = useState("");

  // Counts per tab, so an empty category is obvious before clicking it.
  const counts = useMemo(() => {
    const map = new Map<string, number>();
    for (const feature of catalog.features) {
      map.set("All", (map.get("All") ?? 0) + 1);
      const key = feature.category ?? "System";
      map.set(key, (map.get(key) ?? 0) + 1);
    }
    return map;
  }, [catalog]);

  const visible = useMemo(
    () =>
      catalog.features.filter(
        (feature) =>
          (category === "All" || (feature.category ?? "System") === category) &&
          matches(feature, query),
      ),
    [catalog, category, query],
  );

  return (
    <div className="space-y-4">
      <div className="relative">
        <svg
          viewBox="0 0 20 20"
          aria-hidden="true"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
        >
          <circle cx="8.5" cy="8.5" r="5.25" />
          <path d="M12.5 12.5L17 17" strokeLinecap="round" />
        </svg>
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search features, flags, modules…"
          aria-label="Search features"
          className="field pl-9"
        />
      </div>

      <div
        role="tablist"
        aria-label="Feature categories"
        className="-mx-1 flex gap-1 overflow-x-auto px-1 pb-1"
      >
        {FEATURE_CATEGORIES.map((tab) => {
          const selected = tab === category;
          return (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => setCategory(tab)}
              className={`shrink-0 rounded-md border px-2.5 py-1.5 text-xs transition ${
                selected
                  ? "border-phosphor/50 bg-phosphor/10 text-phosphor"
                  : "border-bench-700 text-ink-faint hover:border-bench-600 hover:text-ink-dim"
              }`}
            >
              {tab}
              <span className="ml-1.5 font-mono text-[10px] opacity-70">
                {counts.get(tab) ?? 0}
              </span>
            </button>
          );
        })}
      </div>

      {visible.length === 0 ? (
        <p className="rounded-lg border border-dashed border-bench-600 px-4 py-8 text-center text-sm text-ink-faint">
          No feature matches {query ? `“${query}”` : "this category"}.
        </p>
      ) : (
        <ul className="grid gap-2.5 sm:grid-cols-2">
          {visible.map((feature) => (
            <FeatureTile
              key={feature.id}
              catalog={catalog}
              feature={feature}
              checked={enabled.includes(feature.id)}
              lockedBy={impliedBy(catalog, enabled, feature.id)}
              onToggle={onToggle}
            />
          ))}
        </ul>
      )}
    </div>
  );
}
