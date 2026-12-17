"use client";

import { useMemo, useState } from "react";
import { AiSettingsDrawer } from "@/components/AiSettingsDrawer";
import { BoardSelect } from "@/components/BoardSelect";
import { BuildConsole } from "@/components/BuildConsole";
import { ConsoleLog } from "@/components/ConsoleLog";
import { FeatureCatalog } from "@/components/FeatureCatalog";
import { GpioPanel } from "@/components/GpioPanel";
import { SettingsPanel } from "@/components/SettingsPanel";
import { StageRail } from "@/components/StageRail";
import { Led, SilkLabel } from "@/components/ui";
import { detectPinConflicts } from "@/lib/conflicts";
import { buildPayload } from "@/lib/payload";
import { ALL_PIN_KEYS, assignPins, enableFeature } from "@/lib/pins";
import { resolvePartition } from "@/lib/pipeline";
import { useAiSettings } from "@/lib/useAiSettings";
import { usePipeline } from "@/lib/usePipeline";
import { validateValue } from "@/lib/validate";
import type { Catalog } from "@/types/catalog";

type Tab = "catalog" | "pins" | "settings" | "console";

export function Launcher({ catalog }: { catalog: Catalog }) {
  const boardIds = Object.keys(catalog.boards);
  const [boardId, setBoardId] = useState(boardIds[0] ?? "esp32dev");
  const [enabled, setEnabled] = useState<string[]>([]);
  const [config, setConfig] = useState<Record<string, string>>({});
  const [pins, setPins] = useState<Record<string, number>>({});
  const [tab, setTab] = useState<Tab>("catalog");
  const [drawerOpen, setDrawerOpen] = useState(false);

  const ai = useAiSettings();
  const { state, start, reset, reportFlash } = usePipeline();

  const board = catalog.boards[boardId] ?? null;

  // Pins are derived: unset keys get defaults, but explicit user choices are
  // preserved so a collision is shown as a live alert instead of being hidden.
  const resolvedPins = useMemo(
    () => (board ? assignPins(catalog, board, enabled, pins) : {}),
    [catalog, board, enabled, pins],
  );

  const conflicts = useMemo(
    () => (board ? detectPinConflicts(catalog, board, enabled, resolvedPins) : []),
    [catalog, board, enabled, resolvedPins],
  );

  const missingFields = useMemo(
    () =>
      enabled
        .flatMap((fid) => catalog.features.find((f) => f.id === fid)?.config_fields ?? [])
        .filter((key) => !ALL_PIN_KEYS.has(key))
        .filter((key) => {
          const value = config[key] ?? "";
          return value === "" || validateValue(key, value) !== null;
        }),
    [catalog, enabled, config],
  );

  const partition = useMemo(
    () => resolvePartition(catalog, enabled),
    [catalog, enabled],
  );

  const blockedReason = !board
    ? "Select a board to continue."
    : conflicts.length > 0
      ? `${conflicts.length} GPIO conflict(s) must be resolved.`
      : missingFields.length > 0
        ? `Complete: ${missingFields.join(", ")}`
        : null;

  function changeBoard(next: string) {
    setBoardId(next);
    setPins({});
    reset();
  }

  function toggleFeature(id: string, next: boolean) {
    setEnabled((current) =>
      next ? enableFeature(catalog, current, id) : current.filter((f) => f !== id),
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

  function runBuild() {
    setTab("console");
    const payload = buildPayload(catalog, boardId, enabled, config, resolvedPins);
    void start({ catalog, board, enabled, config, pins: resolvedPins }, payload);
  }

  const tabs: { id: Tab; label: string; badge?: string }[] = [
    {
      id: "catalog",
      label: "Catalog",
      badge: `${enabled.length}/${catalog.features.length}`,
    },
    { id: "pins", label: "GPIO", badge: `${Object.keys(resolvedPins).length}` },
    {
      id: "settings",
      label: "Settings",
      badge: missingFields.length ? `${missingFields.length}!` : undefined,
    },
    { id: "console", label: "Console", badge: state.running ? "…" : undefined },
  ];

  return (
    <>
      <div className="relative z-10 mx-auto w-full max-w-6xl px-4 pb-16 pt-6 sm:px-6">
        <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
          <div>
            <SilkLabel>ESP firmware builder · Windows-native, no Docker</SilkLabel>
            <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-ink sm:text-[1.75rem]">
              Firmware &amp; Feature Catalog
            </h1>
            <p className="mt-1 max-w-xl text-xs leading-relaxed text-ink-dim">
              Compose a build from catalog modules, assign safe GPIOs, compile with
              PlatformIO, then flash the .bin straight from the browser.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <span className="hidden items-center gap-1.5 rounded-md border border-bench-700 px-2 py-1 sm:flex">
              <Led tone={ai.settings?.apiKey ? "ok" : "idle"} label="AI settings" />
              <span className="font-mono text-[10px] text-ink-faint">
                {ai.settings?.provider ?? "AI"}
              </span>
            </span>
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              aria-label="AI provider settings"
              title="AI provider settings"
              className="flex items-center gap-2 rounded-md border border-bench-600 px-3 py-2 text-sm text-ink-dim transition hover:border-phosphor/50 hover:text-ink"
            >
              <span aria-hidden="true" className="text-base leading-none">
                ⚙️
              </span>
              <span className="hidden sm:inline">AI Settings</span>
            </button>
          </div>
        </header>

        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <div className="panel panel-inset min-w-0 p-4 sm:p-5">
            <BoardSelect boards={catalog.boards} value={boardId} onChange={changeBoard} />

            <nav
              className="mt-4 flex gap-1 border-b border-bench-700 pb-px"
              aria-label="Builder sections"
            >
              {tabs.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  aria-current={tab === item.id ? "page" : undefined}
                  className={`-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs transition ${
                    tab === item.id
                      ? "border-phosphor text-ink"
                      : "border-transparent text-ink-faint hover:text-ink-dim"
                  }`}
                >
                  {item.label}
                  {item.badge && (
                    <span className="rounded bg-bench-800 px-1 font-mono text-[10px] text-ink-faint">
                      {item.badge}
                    </span>
                  )}
                </button>
              ))}
            </nav>

            <div className="mt-4">
              {tab === "catalog" && (
                <FeatureCatalog
                  catalog={catalog}
                  enabled={enabled}
                  onToggle={toggleFeature}
                />
              )}
              {tab === "pins" &&
                (board ? (
                  <GpioPanel
                    catalog={catalog}
                    board={board}
                    enabled={enabled}
                    pins={resolvedPins}
                    onChange={changePin}
                  />
                ) : null)}
              {tab === "settings" && (
                <SettingsPanel
                  catalog={catalog}
                  enabled={enabled}
                  values={config}
                  onChange={changeConfig}
                />
              )}
              {tab === "console" && (
                <div className="space-y-4">
                  <StageRail stages={state.stages} />
                  <ConsoleLog lines={state.lines} />
                </div>
              )}
            </div>
          </div>

          <aside className="space-y-4">
            <div className="panel panel-inset p-4">
              <SilkLabel>Build summary</SilkLabel>
              <dl className="mt-2 space-y-1.5 font-mono text-[11px]">
                <Row label="board" value={board?.board_id ?? "—"} />
                <Row label="chip" value={board?.chip_family ?? "—"} />
                <Row
                  label="features"
                  value={enabled.length ? enabled.join(", ") : "base only"}
                />
                <Row label="partition" value={partition.file} />
                <Row
                  label="ota"
                  value={partition.otaCapable ? "capable" : "single slot"}
                  tone={partition.otaCapable ? "ok" : "dim"}
                />
                <Row label="pins" value={`${Object.keys(resolvedPins).length} assigned`} />
              </dl>

              <button
                type="button"
                onClick={runBuild}
                disabled={state.running || blockedReason !== null}
                aria-busy={state.running}
                className="btn-primary mt-4 w-full"
              >
                {state.running ? "Building…" : "Build & Simulate"}
              </button>

              {blockedReason && (
                <p className="mt-2 text-[11px] leading-relaxed text-amber">
                  {blockedReason}
                </p>
              )}
              {!blockedReason && enabled.length === 0 && (
                <p className="mt-2 text-[11px] text-ink-faint">
                  No modules selected — this builds the bare Arduino core.
                </p>
              )}
            </div>

            <div className="panel panel-inset p-4">
              <SilkLabel>Flash &amp; console</SilkLabel>
              <div className="mt-2">
                <BuildConsole
                  board={board}
                  stages={state.stages}
                  lines={state.lines}
                  result={state.result}
                  boot={state.boot}
                  running={state.running}
                  readyToFlash={state.readyToFlash}
                  onFlashState={reportFlash}
                />
              </div>
            </div>
          </aside>
        </div>
      </div>

      <AiSettingsDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        settings={ai.settings}
        onSave={ai.save}
        onClear={ai.clear}
      />
    </>
  );
}

function Row({
  label,
  value,
  tone = "dim",
}: {
  label: string;
  value: string;
  tone?: "dim" | "ok";
}) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="shrink-0 text-ink-faint">{label}</dt>
      <dd
        className={`truncate text-right ${tone === "ok" ? "text-phosphor" : "text-ink-dim"}`}
        title={value}
      >
        {value}
      </dd>
    </div>
  );
}


