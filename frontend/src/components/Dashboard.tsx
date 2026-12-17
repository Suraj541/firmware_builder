"use client";

import { BoardPicker } from "@/components/BoardPicker";
import { BuildPanel } from "@/components/BuildPanel";
import { Card } from "@/components/Card";
import { ConfigFields } from "@/components/ConfigFields";
import { FeatureList } from "@/components/FeatureList";
import { PinAssignments } from "@/components/PinAssignments";
import { buildPayload } from "@/lib/payload";
import {
  ALL_PIN_KEYS,
  enableFeature,
  featureForPinKey,
  reconcilePins,
  requiredBy,
} from "@/lib/pins";
import { useBuild } from "@/lib/useBuild";
import { validateValue } from "@/lib/validate";
import type { Catalog } from "@/types/catalog";
import { useMemo, useState } from "react";

export function Dashboard({ catalog }: { catalog: Catalog }) {
  const boardIds = Object.keys(catalog.boards);
  const [boardId, setBoardId] = useState(boardIds[0] ?? "esp32dev");
  const [enabled, setEnabled] = useState<string[]>([]);
  const [config, setConfig] = useState<Record<string, string>>({});
  const [pins, setPins] = useState<Record<string, number>>({});
  const { phase, build, reset } = useBuild();

  const board = catalog.boards[boardId] ?? null;

  // Pins are derived, so they can never hold a stale/duplicate/blocked value.
  const resolvedPins = useMemo(
    () => (board ? reconcilePins(catalog, board, enabled, pins) : {}),
    [catalog, board, enabled, pins],
  );

  const requiredFields = useMemo(
    () =>
      enabled
        .flatMap(
          (fid) =>
            catalog.features.find((f) => f.id === fid)?.config_fields ?? [],
        )
        // GPIO keys are assigned by dropdowns, not typed into Configuration.
        .filter((key) => !ALL_PIN_KEYS.has(key)),
    [catalog, enabled],
  );

  const fieldErrors = useMemo(
    () =>
      Object.fromEntries(
        requiredFields.map((key) => [
          key,
          validateValue(key, config[key] ?? "") ?? "",
        ]),
      ),
    [requiredFields, config],
  );

  function changeBoard(next: string) {
    setBoardId(next);
    setPins({});
    reset();
  }

  function toggleFeature(id: string, checked: boolean) {
    setEnabled((current) =>
      checked ? enableFeature(catalog, current, id) : current.filter((f) => f !== id),
    );
    reset();
  }

  function changePin(key: string, pin: number) {
    setPins({ ...resolvedPins, [key]: pin });
    reset();
  }

  function changeConfig(key: string, value: string) {
    setConfig((current) => ({ ...current, [key]: value }));
    reset();
  }

  const invalidFields = requiredFields.filter((key) => fieldErrors[key]);
  const blockedReason = !board
    ? "Select a board to continue."
    : invalidFields.length > 0
      ? `Fill in valid values for: ${invalidFields.join(", ")}`
      : null;

  const payload = useMemo(
    () => buildPayload(catalog, boardId, enabled, config, resolvedPins),
    [catalog, boardId, enabled, config, resolvedPins],
  );

  return (
    <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:px-6 sm:py-12">
      <header className="mb-8">
        <p className="text-xs font-semibold uppercase tracking-widest text-sky-600 dark:text-sky-400">
          ESP firmware builder
        </p>
        <h1 className="mt-1 text-3xl font-semibold tracking-tight text-zinc-900 sm:text-4xl dark:text-zinc-50">
          Compose your firmware, flash it from the browser
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">
          Pick a board, toggle modules, assign safe GPIO pins, and compile. The
          backend validates the same rules again before it builds.
        </p>
      </header>

      <div className="space-y-6">
        <Card step="1" title="Target board">
          <BoardPicker boards={catalog.boards} value={boardId} onChange={changeBoard} />
        </Card>

        <Card
          step="2"
          title="Features"
          aside={
            <span className="text-xs text-zinc-500 dark:text-zinc-400">
              {enabled.length} of {catalog.features.length} enabled
            </span>
          }
        >
          <FeatureList
            catalog={catalog}
            enabled={enabled}
            requiredBy={(id) => requiredBy(catalog, enabled, id)}
            onToggle={toggleFeature}
          />
        </Card>

        <Card step="3" title="GPIO assignments">
          {board && (
            <PinAssignments
              catalog={catalog}
              board={board}
              enabled={enabled}
              pins={resolvedPins}
              taken={(key) => {
                const map = new Map<number, string>();
                for (const [other, pin] of Object.entries(resolvedPins)) {
                  if (other === key) continue;
                  const owner = featureForPinKey(catalog, other);
                  if (owner) map.set(pin, owner.name);
                }
                return map;
              }}
              onChange={changePin}
            />
          )}
        </Card>

        <Card step="4" title="Configuration">
          <ConfigFields
            catalog={catalog}
            enabled={enabled}
            values={config}
            errors={fieldErrors}
            onChange={changeConfig}
          />
        </Card>

        <Card step="5" title="Build &amp; flash">
          <BuildPanel
            board={board}
            phase={phase}
            blockedReason={blockedReason}
            onBuild={() => build(payload)}
          />
        </Card>
      </div>

      <footer className="mt-10 border-t border-zinc-200 pt-4 text-xs text-zinc-500 dark:border-zinc-800 dark:text-zinc-400">
        Catalog {catalog.$schema_version ? `v${catalog.$schema_version}` : ""} ·{" "}
        {Object.keys(catalog.boards).length} boards · {catalog.features.length}{" "}
        features · backend{" "}
        <span className="font-mono">http://localhost:8000/api/build</span>
      </footer>
    </main>
  );
}
