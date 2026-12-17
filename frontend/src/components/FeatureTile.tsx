"use client";

import { Chip } from "@/components/ui";
import { PIN_FIELDS } from "@/lib/pins";
import type { Catalog, Feature } from "@/types/catalog";

/** Feature ids that are on only because something else requires them. */
export function impliedBy(
  catalog: Catalog,
  enabled: readonly string[],
  id: string,
): string[] {
  return enabled.filter(
    (fid) =>
      fid !== id &&
      (catalog.features.find((f) => f.id === fid)?.requires ?? []).includes(id),
  );
}

export function FeatureTile({
  catalog,
  feature,
  checked,
  lockedBy,
  onToggle,
}: {
  catalog: Catalog;
  feature: Feature;
  checked: boolean;
  lockedBy: string[];
  onToggle: (id: string, next: boolean) => void;
}) {
  const locked = lockedBy.length > 0;
  const pinCount = (PIN_FIELDS[feature.id] ?? []).length;
  const requires = feature.requires ?? [];
  const nameOf = (id: string) =>
    catalog.features.find((f) => f.id === id)?.name ?? id;

  return (
    <li>
      <label
        className={`group relative flex h-full cursor-pointer flex-col gap-2 rounded-lg border p-3 transition ${
          checked
            ? "border-phosphor/50 bg-phosphor/[0.055]"
            : "border-bench-700 bg-bench-850/40 hover:border-bench-600 hover:bg-bench-850/70"
        } ${locked ? "cursor-not-allowed" : ""}`}
      >
        <div className="flex items-start gap-2.5">
          <input
            type="checkbox"
            className="peer sr-only"
            checked={checked}
            disabled={locked}
            onChange={(event) => onToggle(feature.id, event.target.checked)}
            aria-describedby={`feature-hint-${feature.id}`}
          />
          {/* Custom switch so the tile reads as an app-launcher toggle. */}
          <span
            aria-hidden="true"
            className={`mt-0.5 grid size-4 shrink-0 place-items-center rounded border transition peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-phosphor ${
              checked
                ? "border-phosphor bg-phosphor text-bench-950"
                : "border-bench-500 bg-bench-900 text-transparent"
            }`}
          >
            <svg viewBox="0 0 12 12" className="size-3" fill="none" stroke="currentColor" strokeWidth="2.2">
              <path d="M2.5 6.2l2.3 2.3L9.5 3.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>

          <span className="min-w-0 flex-1">
            <span className="flex items-baseline gap-2">
              <span
                className={`text-sm font-medium leading-snug ${
                  checked ? "text-ink" : "text-ink-dim group-hover:text-ink"
                }`}
              >
                {feature.name}
              </span>
              {locked && <Chip tone="warn">required</Chip>}
            </span>
            <span
              id={`feature-hint-${feature.id}`}
              className="mt-1 block text-[11px] leading-relaxed text-ink-faint"
            >
              {locked
                ? `Kept on by ${lockedBy.map(nameOf).join(", ")}`
                : requires.length
                  ? `Pulls in ${requires.map(nameOf).join(" + ")}`
                  : (feature.notes ?? feature.flag)}
            </span>
          </span>
        </div>

        <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-1">
          <Chip>{feature.module ?? feature.flag}</Chip>
          {pinCount > 0 && (
            <Chip tone={checked ? "accent" : "neutral"}>
              {pinCount} GPIO
            </Chip>
          )}
          {feature.partition_requirement && <Chip tone="warn">2-slot</Chip>}
          {feature.lib_deps?.length ? <Chip>{feature.lib_deps.length} lib</Chip> : null}
        </div>
      </label>
    </li>
  );
}
