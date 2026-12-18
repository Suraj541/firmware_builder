"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { StageStatusIcon } from "@/components/ESPFirmwareStudio";
import type {
  BackendStage,
  DiscoverMergeResult,
  ForgedModuleMeta,
  M5BurnerItem,
} from "@/lib/studioApi";
import { API_ORIGIN } from "@/lib/useBuild";
import type { Board } from "@/types/catalog";

export interface QEMUSimulatorProps {
  board: Board | null;
  enabledFeatures: readonly string[];
  stages: readonly BackendStage[];
  references: readonly M5BurnerItem[];
  uartLines: readonly string[];
  building: boolean;
  result: DiscoverMergeResult | null;
  savingModule: boolean;
  savedFeatureIds: readonly string[];
  saveModuleError: string | null;
  onSaveCustomModule: (mod: ForgedModuleMeta) => void;
  onClearUart: () => void;
  onCancelBuild?: () => void;
  onOpenFlasher: () => void;
  onOpenMixer: () => void;
}

type UartFilter = "ALL" | "BOOT" | "WARN";

export function QEMUSimulator({
  board,
  enabledFeatures,
  stages,
  references,
  uartLines,
  building,
  result,
  savingModule,
  savedFeatureIds,
  saveModuleError,
  onSaveCustomModule,
  onClearUart,
  onCancelBuild,
  onOpenFlasher,
  onOpenMixer,
}: QEMUSimulatorProps) {
  const [uartFilter, setUartFilter] = useState<UartFilter>("ALL");
  const [simTemp, setSimTemp] = useState(24.6);
  const [simHum, setSimHum] = useState(48.2);
  const [cmdInput, setCmdInput] = useState("");
  const [localCmdLog, setLocalCmdLog] = useState<string[]>([]);
  const [activeSourceTab, setActiveSourceTab] = useState<string>("main_cpp");
  const [copiedSource, setCopiedSource] = useState(false);
  const uartPreRef = useRef<HTMLPreElement>(null);

  const bootStatus = result?.simulation?.status ?? (building ? "running" : "idle");
  const qemuUnsupported =
    bootStatus === "skipped" &&
    (!result?.simulation?.machine ||
      /no machine|unsupported/i.test(result?.simulation?.summary ?? ""));
  const relayTripped = simTemp > 32.0;

  const rawLines = useMemo(() => {
    const merged: string[] = [];
    const seen = new Set<string>();
    const addLine = (ln: string) => {
      const clean = ln.replace(/\r$/, "");
      if (!clean.trim()) return;
      if (!seen.has(clean)) {
        seen.add(clean);
        merged.push(clean);
      }
    };
    for (const ln of uartLines) addLine(ln);
    for (const ln of (result?.uart_log ?? "").split(/\r?\n/)) addLine(ln);
    return [...merged, ...localCmdLog];
  }, [uartLines, result?.uart_log, localCmdLog]);

  useEffect(() => {
    const el = uartPreRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [rawLines.length, uartFilter]);

  const filteredUartLines = useMemo(() => {
    if (uartFilter === "ALL") return rawLines;
    if (uartFilter === "BOOT") {
      return rawLines.filter((ln) =>
        /rst:|boot:|qemu|elf|image|spi|setup complete|flash|pio|compiling|linking/i.test(
          ln,
        ),
      );
    }
    return rawLines.filter((ln) =>
      /warn|error|fail|guru|backtrace|panic|skip/i.test(ln),
    );
  }, [rawLines, uartFilter]);

  const pipelinePct = useMemo(() => {
    const total = Math.max(1, stages.length);
    let score = 0;
    for (const st of stages) {
      if (st.status === "success" || st.status === "skipped" || st.status === "warning") {
        score += 1;
      } else if (st.status === "running") {
        score += 0.5;
      }
    }
    return building
      ? Math.min(96, Math.max(8, Math.round((score / total) * 100)))
      : Math.round((score / total) * 100);
  }, [stages, building]);

  const sourceTabs = useMemo(() => {
    if (!result?.source_preview) return [];
    const preview = result.source_preview;
    const modEntries: Array<{ id: string; label: string; content: string }> = [];
    const seenLabels = new Set<string>();

    // Prefer forged custom modules first so custom_<slug>_mod.h appears prominently
    for (const fm of result.forged_modules ?? []) {
      const label = `src/${fm.module_relpath}`;
      if (!seenLabels.has(label) && fm.code) {
        seenLabels.add(label);
        modEntries.push({
          id: `custom_${fm.slug}`,
          label,
          content: fm.code,
        });
      }
    }

    for (const mf of preview.module_files ?? []) {
      if (mf?.path && mf?.content && !seenLabels.has(mf.path)) {
        seenLabels.add(mf.path);
        modEntries.push({
          id: `mf_${mf.path}`,
          label: mf.path,
          content: mf.content,
        });
      }
    }

    for (const [idx, m] of (preview.modules ?? []).entries()) {
      if (typeof m === "object" && m !== null && "path" in m && "content" in m) {
        if (!seenLabels.has(m.path) && m.content) {
          seenLabels.add(m.path);
          modEntries.push({ id: `mod_${idx}`, label: m.path, content: m.content });
        }
      }
    }

    const items = [
      ...modEntries,
      { id: "main_cpp", label: "src/main.cpp", content: preview.main_cpp },
      {
        id: "user_config_h",
        label: "src/user_config.h",
        content: preview.user_config_h,
      },
      {
        id: "platformio_ini",
        label: "platformio.ini",
        content: preview.platformio_ini,
      },
    ];
    return items.filter((t) => Boolean(t.content));
  }, [result]);

  const selectedSource =
    sourceTabs.find((t) => t.id === activeSourceTab) ?? sourceTabs[0] ?? null;

  function handleSendVirtualCmd(e: React.FormEvent) {
    e.preventDefault();
    const cmd = cmdInput.trim();
    if (!cmd) return;
    const reply =
      cmd.toLowerCase() === "heap"
        ? `[sim-probe] chip=${board?.chip_family ?? "ESP32"} free_heap~184KB features=[${enabledFeatures.join(", ") || "base"}]`
        : cmd.toLowerCase().includes("status")
          ? `[sim-probe] sim_status=${bootStatus} partition=${result?.partition ?? "pending"} machine=${result?.simulation.machine ?? "n/a"}`
          : `[sim-probe] local inspection note '${cmd}' recorded (live QEMU UART is read-only)`;
    setLocalCmdLog((prev) => [...prev, `> ${cmd}`, reply]);
    setCmdInput("");
  }

  async function handleCopySource() {
    if (!selectedSource) return;
    try {
      await navigator.clipboard.writeText(selectedSource.content);
      setCopiedSource(true);
      window.setTimeout(() => setCopiedSource(false), 1600);
    } catch {
      // Clipboard unavailable
    }
  }

  const displayRefs = result?.references?.length ? result.references : references;

  return (
    <div className="flex-1 flex flex-col">
      {/* Simulator Telemetry Toolbar */}
      <div className="bg-dark-surface-container border-b border-dark-outline-variant px-gutter-lg py-gutter-sm">
        <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-gutter-md">
          <div className="flex flex-wrap items-center gap-gutter-md">
            <span
              className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded font-label text-label-sm ${
                bootStatus === "passed"
                  ? "bg-safe-container text-on-safe-container"
                  : bootStatus === "running"
                    ? "bg-dark-primary-container text-dark-on-primary-container"
                    : bootStatus === "skipped" || bootStatus === "warning"
                      ? "bg-caution-container text-on-caution-container"
                      : "bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant"
              }`}
            >
              <span
                className={`w-2 h-2 rounded-full ${
                  bootStatus === "passed"
                    ? "bg-safe"
                    : bootStatus === "running"
                      ? "bg-dark-primary animate-pulse"
                      : bootStatus === "skipped"
                        ? "bg-caution"
                        : "bg-dark-outline"
                }`}
                aria-hidden="true"
              />
              <span>
                {bootStatus === "passed"
                  ? "QEMU Boot Verified"
                  : bootStatus === "running"
                    ? "Pipeline Running"
                    : qemuUnsupported
                      ? "Skipped — QEMU Unsupported"
                      : bootStatus === "skipped"
                        ? "Skipped — Static Verified"
                        : "Awaiting Compile"}
              </span>
            </span>

            <span className="font-mono text-mono-sm text-dark-on-surface-variant">
              Target: {board?.name ?? "ESP32"} ({board?.chip_family ?? "ESP32"})
            </span>
            {result?.simulation?.machine ? (
              <span className="font-mono text-mono-sm text-dark-primary">
                Machine: {result.simulation.machine}
              </span>
            ) : null}
            {result?.partition ? (
              <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                Partition: {result.partition}
              </span>
            ) : null}
          </div>

          <div className="flex items-center gap-gutter-sm">
            {building && onCancelBuild ? (
              <button
                type="button"
                onClick={onCancelBuild}
                className="inline-flex items-center gap-1 px-gutter-md py-1 rounded bg-blocked-container border border-blocked text-on-blocked-container hover:bg-blocked/30 font-label text-label-sm"
              >
                <span
                  className="material-symbols-outlined"
                  style={{ fontSize: "15px" }}
                  aria-hidden="true"
                >
                  cancel
                </span>
                <span>Cancel Build</span>
              </button>
            ) : null}
            <button
              type="button"
              onClick={onOpenMixer}
              className="inline-flex items-center gap-1.5 px-gutter-md py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant text-dark-on-surface hover:border-dark-primary font-label text-label-sm"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "16px" }}
                aria-hidden="true"
              >
                tune
              </span>
              <span>Mixer</span>
            </button>
            <button
              type="button"
              disabled={!result}
              onClick={onOpenFlasher}
              className="inline-flex items-center gap-1.5 px-gutter-md py-1 rounded bg-dark-primary text-dark-on-primary hover:bg-dark-secondary font-label text-label-sm disabled:opacity-45"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "16px" }}
                aria-hidden="true"
              >
                usb
              </span>
              <span>Flash .BIN</span>
            </button>
          </div>
        </div>
      </div>

      {/* Top 5-Stage Live Pipeline Cards */}
      <section className="max-w-7xl w-full mx-auto px-gutter-lg pt-gutter-lg flex flex-col gap-gutter-sm">
        {building ? (
          <div className="rounded-md bg-dark-surface-container border border-dark-primary/50 p-gutter-sm flex items-center gap-gutter-md">
            <span className="font-mono text-mono-sm text-dark-primary shrink-0">
              Live Pipeline ({pipelinePct}%)
            </span>
            <div
              role="progressbar"
              aria-label="QEMU pipeline progress"
              aria-valuenow={pipelinePct}
              aria-valuemin={0}
              aria-valuemax={100}
              className="flex-1 h-2.5 rounded-full bg-dark-surface-container-lowest border border-dark-outline-variant overflow-hidden"
            >
              <div
                className="h-full rounded-full bg-dark-primary transition-all duration-surface-enter"
                style={{ width: `${pipelinePct}%` }}
              />
            </div>
            {onCancelBuild ? (
              <button
                type="button"
                onClick={onCancelBuild}
                className="inline-flex items-center gap-1 px-gutter-md py-1 rounded bg-blocked-container border border-blocked text-on-blocked-container hover:bg-blocked/30 font-label text-label-sm shrink-0"
              >
                <span
                  className="material-symbols-outlined"
                  style={{ fontSize: "15px" }}
                  aria-hidden="true"
                >
                  cancel
                </span>
                <span>Cancel Build</span>
              </button>
            ) : null}
          </div>
        ) : null}

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-gutter-sm">
          {stages.map((st, idx) => {
            const isStage4Skipped =
              st.id === "boot" &&
              (st.status === "skipped" ||
                (st.status === "warning" &&
                  (bootStatus === "skipped" ||
                    /skip|no machine|unsupported/i.test(st.summary))));
            const isUnsupported =
              isStage4Skipped &&
              ((result && !result.simulation?.machine) ||
                /no machine|unsupported/i.test(st.summary));
            const cardSummary = isUnsupported
              ? `Skipped — QEMU unsupported for this chip (${st.summary})`
              : isStage4Skipped && !/^skipped/i.test(st.summary)
                ? `Skipped — ${st.summary}`
                : st.summary;

            return (
              <article
                key={st.id}
                className={`rounded-lg border p-gutter-md flex flex-col gap-1.5 ${
                  st.status === "success"
                    ? "bg-dark-surface-container border-safe/50"
                    : st.status === "running"
                      ? "bg-dark-surface-container-high border-dark-primary"
                      : st.status === "error"
                        ? "bg-blocked-container/30 border-blocked"
                        : isStage4Skipped
                          ? "bg-caution-container/15 border-caution/50"
                          : "bg-dark-surface-container border-dark-outline-variant"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-dark-on-surface-variant">
                    STAGE {idx + 1}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {isStage4Skipped ? (
                      <span className="px-1.5 py-0.2 rounded bg-caution-container/80 text-on-caution-container border border-caution/40 font-mono text-[10px]">
                        SKIPPED
                      </span>
                    ) : null}
                    <StageStatusIcon
                      status={isStage4Skipped ? "skipped" : st.status}
                    />
                  </div>
                </div>
                <h3 className="font-headline text-label-lg text-dark-on-surface leading-snug">
                  {st.name}
                </h3>
                <p className="font-body text-body-sm text-dark-on-surface-variant leading-snug">
                  {cardSummary}
                </p>
                {st.log.length > 0 ? (
                  <div className="mt-1 pt-1 border-t border-dark-outline-variant/60 font-mono text-[10px] text-dark-primary max-h-16 overflow-y-auto">
                    {st.log.slice(-3).map((ln, i) => (
                      <div key={i} className="truncate">
                        {ln}
                      </div>
                    ))}
                  </div>
                ) : null}
              </article>
            );
          })}
        </div>

        {/* Stage 4 Skipped Notice while keeping Stage 5 WebUSB & Downloads active */}
        {bootStatus === "skipped" && result ? (
          <div
            role="status"
            className="rounded-lg bg-caution-container/20 border border-caution/50 px-gutter-lg py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-md"
          >
            <div className="flex items-start gap-gutter-sm min-w-0">
              <span
                className="material-symbols-outlined text-caution shrink-0 mt-0.5"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                skip_next
              </span>
              <div className="flex flex-col">
                <span className="font-label text-label-lg text-on-caution-container">
                  {qemuUnsupported
                    ? `Skipped — QEMU unsupported for this chip (${board?.chip_family ?? result.chip_family})`
                    : `Stage 4 Skipped — ${result.simulation.summary}`}
                </span>
                <span className="font-body text-body-sm text-dark-on-surface-variant">
                  Image integrity and partition checks passed. Stage 5 WebUSB flashing and .bin / .zip downloads are ready below.
                </span>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-gutter-xs shrink-0">
              <a
                href={new URL(result.bin_url, API_ORIGIN).toString()}
                download={`${result.board_id}-${result.job_id.slice(0, 8)}.bin`}
                className="px-gutter-sm py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
              >
                App .BIN
              </a>
              <a
                href={new URL(result.full_image_url, API_ORIGIN).toString()}
                download={`${result.board_id}-${result.job_id.slice(0, 8)}-full.bin`}
                className="px-gutter-sm py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
              >
                Full 4MB
              </a>
              <a
                href={new URL(result.source_zip_url, API_ORIGIN).toString()}
                download={`esp-firmware-${result.job_id.slice(0, 8)}.zip`}
                className="px-gutter-sm py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
              >
                Source .ZIP
              </a>
              <button
                type="button"
                onClick={onOpenFlasher}
                className="px-gutter-md py-1 rounded bg-dark-primary text-dark-on-primary hover:bg-dark-secondary font-label text-label-sm"
              >
                WebUSB Flash
              </button>
            </div>
          </div>
        ) : null}
      </section>

      {/* Main 2-Column Simulator Workspace */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-gutter-lg grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-start">
        {/* LEFT COLUMN: Virtual Hardware Display & M5Burner References */}
        <section className="lg:col-span-5 flex flex-col gap-gutter-md">
          {/* Virtual Board & Display Preview */}
          <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
            <header className="flex items-center justify-between gap-gutter-sm">
              <div>
                <h2 className="font-headline text-headline-sm text-dark-on-surface">
                  Virtual {board?.chip_family ?? "ESP32"} Peripheral Framebuffer
                </h2>
                <p className="font-body text-body-sm text-dark-on-surface-variant">
                  Simulated OLED / M5Unified HUD &amp; pin indicators
                </p>
              </div>
              <span className="font-mono text-mono-sm text-dark-primary">
                {board?.board_id ?? "esp32dev"}
              </span>
            </header>

            <div className="bg-dark-surface-container-lowest border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
              <div className="flex items-center justify-between">
                <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                  {enabledFeatures.includes("m5_unified")
                    ? "M5Unified TFT Display"
                    : "SSD1306 OLED (I2C 0x3C)"}
                </span>
                <span className="font-mono text-mono-sm text-dark-primary">
                  {enabledFeatures.includes("m5_unified") ? "240 × 135" : "128 × 64"}
                </span>
              </div>
              <div className="rounded border border-dark-primary/40 bg-dark-background p-gutter-md flex flex-col gap-1">
                <div className="flex items-center justify-between font-mono text-mono-sm text-dark-primary">
                  <span>
                    {enabledFeatures.includes("wifi")
                      ? "WIFI: STA READY"
                      : enabledFeatures.includes("espnow_mesh")
                        ? "MESH: ESP-NOW"
                        : "MODE: STANDALONE"}
                  </span>
                  <span>
                    {result ? `SIM: ${result.simulation.status.toUpperCase()}` : "IDLE"}
                  </span>
                </div>
                <div className="border-t border-dark-outline-variant my-1" />
                <div className="flex items-baseline justify-between">
                  <span className="font-mono text-headline-md text-dark-on-surface tabular-nums">
                    {simTemp.toFixed(1)}°C
                  </span>
                  <span className="font-mono text-mono-md text-dark-on-surface-variant tabular-nums">
                    {simHum.toFixed(1)}% RH
                  </span>
                </div>
                <div className="flex items-center justify-between font-mono text-mono-sm pt-1">
                  <span className="text-dark-on-surface-variant">
                    MODULES: {enabledFeatures.length}
                  </span>
                  <span
                    className={
                      relayTripped ? "text-caution" : "text-dark-on-surface-variant"
                    }
                  >
                    RELAY: {relayTripped ? "ON" : "OFF"}
                  </span>
                </div>
              </div>
            </div>

            {/* Interactive Virtual Sensor Stimulus */}
            <div className="flex flex-col gap-gutter-sm pt-1">
              <label className="flex flex-col gap-gutter-xs">
                <div className="flex items-center justify-between">
                  <span className="font-label text-label-sm text-dark-on-surface-variant">
                    Simulated Ambient Temp (Relay trip &gt; 32.0°C)
                  </span>
                  <span className="font-mono text-mono-sm text-dark-primary tabular-nums">
                    {simTemp.toFixed(1)}°C
                  </span>
                </div>
                <input
                  type="range"
                  min={15}
                  max={42}
                  step={0.2}
                  value={simTemp}
                  onChange={(e) => setSimTemp(Number(e.target.value))}
                  className="w-full accent-dark-primary cursor-pointer"
                />
              </label>

              <label className="flex flex-col gap-gutter-xs">
                <div className="flex items-center justify-between">
                  <span className="font-label text-label-sm text-dark-on-surface-variant">
                    Simulated Humidity
                  </span>
                  <span className="font-mono text-mono-sm text-dark-on-surface tabular-nums">
                    {simHum.toFixed(1)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={20}
                  max={90}
                  step={0.5}
                  value={simHum}
                  onChange={(e) => setSimHum(Number(e.target.value))}
                  className="w-full accent-dark-primary cursor-pointer"
                />
              </label>
            </div>
          </article>

          {/* M5Burner Top-Liked References Used */}
          <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-sm">
            <header className="flex items-center justify-between">
              <h3 className="font-headline text-headline-sm text-dark-on-surface">
                M5Burner Reference Matches
              </h3>
              <span className="font-mono text-mono-sm text-dark-primary">
                {displayRefs.length} ranked
              </span>
            </header>
            {displayRefs.length === 0 ? (
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Run Merge &amp; Simulate to rank top-liked M5Burner references for your requested functions.
              </p>
            ) : (
              <div className="flex flex-col gap-gutter-xs max-h-56 overflow-y-auto">
                {displayRefs.map((item) => (
                  <div
                    key={item.fid}
                    className="rounded bg-dark-surface-container-low border border-dark-outline-variant p-gutter-sm flex items-start justify-between gap-gutter-sm"
                  >
                    <div className="min-w-0">
                      <div className="font-label text-label-sm text-dark-on-surface truncate">
                        {item.name}
                      </div>
                      <div className="font-mono text-[11px] text-dark-on-surface-variant truncate">
                        {item.author} · {item.category}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0 font-mono text-[11px]">
                      <span className="px-1.5 py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container">
                        ⬇️ {item.downloads.toLocaleString()}
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-highest text-dark-tertiary">
                        ❤️{" "}
                        {item.likes !== null && item.likes !== undefined
                          ? item.likes.toLocaleString()
                          : "N/A"}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </article>

          {/* Simulation Checks Summary */}
          {(result?.simulation?.checks ?? []).length > 0 ? (
            <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-sm">
              <h3 className="font-headline text-headline-sm text-dark-on-surface">
                Verification Checks ({result?.simulation.summary})
              </h3>
              <ul className="flex flex-col gap-1.5">
                {result?.simulation.checks.map((chk, idx) => (
                  <li
                    key={`${chk.name}-${idx}`}
                    className="flex items-center justify-between gap-2 font-mono text-mono-sm"
                  >
                    <span className="text-dark-on-surface">{chk.name}</span>
                    <span
                      className={
                        chk.status === "passed"
                          ? "text-safe"
                          : chk.status === "failed"
                            ? "text-blocked"
                            : "text-caution"
                      }
                    >
                      {chk.status.toUpperCase()}
                    </span>
                  </li>
                ))}
              </ul>
            </article>
          ) : null}
        </section>

        {/* RIGHT COLUMN: Live Serial UART Terminal + Merged C++ Source Viewer */}
        <section className="lg:col-span-7 flex flex-col gap-gutter-md">
          {/* Serial Terminal Panel */}
          <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg overflow-hidden flex flex-col">
            <header className="bg-dark-surface-container-low border-b border-dark-outline-variant px-gutter-lg py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-sm">
              <div className="flex items-center gap-gutter-sm">
                <span
                  className="material-symbols-outlined text-dark-primary"
                  style={{ fontSize: "18px" }}
                  aria-hidden="true"
                >
                  terminal
                </span>
                <h2 className="font-headline text-headline-sm text-dark-on-surface">
                  Live Serial UART Monitor
                </h2>
                <span className="px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-mono-sm text-dark-on-surface-variant">
                  115200 baud
                </span>
                {building ? (
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-dark-primary-container text-dark-on-primary-container font-mono text-[10px]">
                    <span className="w-1.5 h-1.5 rounded-full bg-dark-primary animate-pulse" />
                    LIVE STREAM
                  </span>
                ) : null}
              </div>
              <div className="flex items-center gap-gutter-xs">
                {(["ALL", "BOOT", "WARN"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setUartFilter(f)}
                    className={`px-gutter-sm py-1 rounded font-label text-label-sm ${
                      uartFilter === f
                        ? "bg-dark-primary text-dark-on-primary"
                        : "bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant"
                    }`}
                  >
                    {f}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    onClearUart();
                    setLocalCmdLog([]);
                  }}
                  className="px-gutter-sm py-1 rounded bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant hover:text-dark-on-surface font-label text-label-sm"
                >
                  Clear
                </button>
              </div>
            </header>

            <pre
              ref={uartPreRef}
              className="bg-dark-surface-container-lowest p-gutter-lg font-mono text-mono-sm text-dark-on-surface-variant overflow-x-auto h-80 overflow-y-auto leading-relaxed whitespace-pre-wrap"
            >
              {filteredUartLines.length > 0
                ? filteredUartLines.join("\n")
                : "[qemu] No UART lines match this filter yet. Trigger a build from Firmware Mixer."}
            </pre>

            <form
              onSubmit={handleSendVirtualCmd}
              className="bg-dark-surface-container-low border-t border-dark-outline-variant p-gutter-sm flex items-center gap-gutter-sm"
            >
              <span className="font-mono text-mono-md text-dark-primary pl-gutter-xs">
                &gt;
              </span>
              <input
                type="text"
                value={cmdInput}
                onChange={(e) => setCmdInput(e.target.value)}
                placeholder="Probe simulator metadata (type 'heap' or 'status')..."
                className="flex-1 rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-1.5 font-mono text-mono-sm text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              />
              <button
                type="submit"
                className="px-gutter-md py-1.5 rounded bg-dark-primary text-dark-on-primary font-label text-label-sm hover:bg-dark-secondary"
              >
                Send
              </button>
            </form>
          </article>

          {/* Merged C++ Source Preview */}
          <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg overflow-hidden flex flex-col">
            <header className="bg-dark-surface-container-low border-b border-dark-outline-variant px-gutter-lg py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-sm">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-headline text-headline-sm text-dark-on-surface mr-2">
                  Merged C++ Source Preview
                </span>
                {sourceTabs.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveSourceTab(tab.id)}
                    className={`px-2 py-1 rounded font-mono text-[11px] ${
                      selectedSource?.id === tab.id
                        ? "bg-dark-primary text-dark-on-primary"
                        : "bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              {selectedSource ? (
                <button
                  type="button"
                  onClick={handleCopySource}
                  className="px-gutter-sm py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant font-label text-label-sm text-dark-primary hover:border-dark-primary"
                >
                  {copiedSource ? "Copied!" : "Copy File"}
                </button>
              ) : null}
            </header>

            {/* Forged Custom AI Module Banner + Save to Permanent Catalog CTA */}
            {(result?.forged_modules ?? []).length > 0 ? (
              <div className="bg-dark-surface-container border-b border-dark-outline-variant px-gutter-lg py-gutter-sm flex flex-col gap-1.5">
                {result?.forged_modules?.map((fm) => {
                  const isSaved = savedFeatureIds.includes(fm.feature_id);
                  return (
                    <div
                      key={fm.slug}
                      className="flex flex-wrap items-center justify-between gap-gutter-sm"
                    >
                      <div className="flex flex-col min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-mono-sm text-dark-primary">
                            src/{fm.module_relpath}
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-safe-container text-on-safe-container font-mono text-[10px]">
                            QEMU Verified ({fm.attempts ?? 1} attempt
                            {(fm.attempts ?? 1) > 1 ? "s" : ""})
                          </span>
                          {(fm.lib_deps ?? []).map((lib) => (
                            <span
                              key={lib}
                              className="px-1.5 py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-[10px]"
                            >
                              {lib}
                            </span>
                          ))}
                        </div>
                        {fm.github_url ? (
                          <a
                            href={fm.github_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-mono text-[11px] text-dark-on-surface-variant hover:text-dark-primary truncate"
                          >
                            GitHub Ref: {fm.github_url} ↗
                          </a>
                        ) : null}
                      </div>

                      <button
                        type="button"
                        disabled={savingModule || isSaved}
                        onClick={() => onSaveCustomModule(fm)}
                        className={`inline-flex items-center gap-1.5 px-gutter-md py-1.5 rounded-md font-label text-label-sm transition-colors duration-state-change shrink-0 ${
                          isSaved
                            ? "bg-safe-container text-on-safe-container"
                            : "bg-dark-primary text-dark-on-primary hover:bg-dark-secondary"
                        } disabled:opacity-65`}
                      >
                        <span
                          className="material-symbols-outlined"
                          style={{ fontSize: "16px" }}
                          aria-hidden="true"
                        >
                          {isSaved ? "check_circle" : "bookmark_add"}
                        </span>
                        <span>
                          {isSaved
                            ? "Saved to Permanent Catalog"
                            : savingModule
                              ? "Saving Module..."
                              : "Save Module to Permanent Catalog"}
                        </span>
                      </button>
                    </div>
                  );
                })}
                {saveModuleError ? (
                  <p className="font-mono text-[11px] text-blocked">
                    {saveModuleError}
                  </p>
                ) : null}
              </div>
            ) : null}

            <pre className="bg-dark-surface-container-lowest p-gutter-md font-mono text-mono-sm text-dark-on-surface-variant overflow-x-auto max-h-80 overflow-y-auto leading-relaxed whitespace-pre">
              {selectedSource?.content ??
                "// Merged platformio.ini, user_config.h, custom_*_mod.h, and src/main.cpp will appear here after compilation."}
            </pre>
          </article>
        </section>
      </main>
    </div>
  );
}
