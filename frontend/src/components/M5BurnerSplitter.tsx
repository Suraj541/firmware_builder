"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { StageStatusIcon } from "@/components/ESPFirmwareStudio";
import { detectPinConflicts } from "@/lib/conflicts";
import {
  estimateFlashBytes,
  getFlashUsageStatus,
  partitionCapacityBytes,
  resolveEffectivePartition,
} from "@/lib/payload";
import {
  assignPins,
  canSharePin,
  enableFeature,
  featureById,
  featureForPinKey,
  filterCompatibleFeatures,
  pinOptions,
} from "@/lib/pins";
import type {
  BackendStage,
  DiscoverMergeResult,
  M5BurnerItem,
  SplitFirmwareGroup,
  SplitFunctionItem,
} from "@/lib/studioApi";
import { searchM5Burner, splitM5BurnerFunctions } from "@/lib/studioApi";
import type { AiSettings } from "@/lib/aiSettings";
import { API_ORIGIN } from "@/lib/useBuild";
import type { Board, Catalog } from "@/types/catalog";

const MAX_SELECTED_FIRMWARES = 5;

function shortRepoLabel(url: string): string {
  const m = url.match(/github\.com\/([^/]+\/[^/]+)/i);
  return m ? m[1] : url;
}

export interface M5BurnerSplitterProps {
  catalog: Catalog;
  board: Board | null;
  aiSettings: AiSettings | null;
  selectedFirmwares: M5BurnerItem[];
  onChangeSelectedFirmwares: (next: M5BurnerItem[]) => void;
  pickedFunctions: SplitFunctionItem[];
  onChangePickedFunctions: (next: SplitFunctionItem[]) => void;
  pins: Record<string, number | null>;
  config: Record<string, string>;
  customRulePrompt: string;
  stages: readonly BackendStage[];
  uartLines: readonly string[];
  building: boolean;
  errorMessage: string | null;
  result: DiscoverMergeResult | null;
  onChangePin: (key: string, pin: number | null) => void;
  onChangeConfig: (key: string, value: string) => void;
  onChangeCustomRulePrompt: (value: string) => void;
  onMergeAndSimulate: (
    picked: SplitFunctionItem[],
    resolvedPins: Record<string, number>,
    catalogFeatures: string[],
  ) => void;
  onCancelBuild: () => void;
  onOpenSimulator: () => void;
  onOpenFlasher: () => void;
}

export function M5BurnerSplitter({
  catalog,
  board,
  aiSettings,
  selectedFirmwares,
  onChangeSelectedFirmwares,
  pickedFunctions,
  onChangePickedFunctions,
  pins,
  config,
  customRulePrompt,
  stages,
  uartLines,
  building,
  errorMessage,
  result,
  onChangePin,
  onChangeConfig,
  onChangeCustomRulePrompt,
  onMergeAndSimulate,
  onCancelBuild,
  onOpenSimulator,
  onOpenFlasher,
}: M5BurnerSplitterProps) {
  const [fwQuery, setFwQuery] = useState("");
  const [strictBoardOnly, setStrictBoardOnly] = useState(false);
  const [catalogState, setCatalogState] = useState<{
    items: M5BurnerItem[];
    source: "live" | "cache";
    total: number;
    loading: boolean;
    error: string | null;
  }>({
    items: [],
    source: "cache",
    total: 0,
    loading: true,
    error: null,
  });

  const [splitState, setSplitState] = useState<{
    groups: SplitFirmwareGroup[];
    aiEnriched: boolean;
    aiNote: string;
    loading: boolean;
    error: string | null;
  }>({
    groups: [],
    aiEnriched: false,
    aiNote: "",
    loading: false,
    error: null,
  });

  const [collapsedFids, setCollapsedFids] = useState<Record<string, boolean>>({});
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [terminalOpen, setTerminalOpen] = useState(false);
  const pickedRef = useRef(pickedFunctions);
  pickedRef.current = pickedFunctions;
  const onChangePickedRef = useRef(onChangePickedFunctions);
  onChangePickedRef.current = onChangePickedFunctions;

  // Fetch M5Burner firmwares sorted by downloads for Pane 1
  useEffect(() => {
    const controller = new AbortController();
    setCatalogState((prev) => ({ ...prev, loading: true, error: null }));

    const timer = window.setTimeout(async () => {
      try {
        const res = await searchM5Burner(
          {
            q: fwQuery.trim(),
            board: board?.board_id,
            limit: 80,
            strictBoard: strictBoardOnly,
            sortBy: "downloads",
          },
          controller.signal,
        );
        setCatalogState({
          items: res.items,
          source: res.source,
          total: res.total_matches,
          loading: false,
          error: null,
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setCatalogState((prev) => ({
          ...prev,
          loading: false,
          error: (err as Error).message || "Unable to fetch M5Burner catalog",
        }));
      }
    }, 150);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [fwQuery, board?.board_id, strictBoardOnly]);

  // Split selected firmwares into granular sub-functions automatically whenever selection or board changes
  useEffect(() => {
    if (selectedFirmwares.length === 0) {
      setSplitState({
        groups: [],
        aiEnriched: false,
        aiNote: "",
        loading: false,
        error: null,
      });
      return;
    }

    const controller = new AbortController();
    setSplitState((prev) => ({ ...prev, loading: true, error: null }));

    splitM5BurnerFunctions(
      {
        firmwares: selectedFirmwares,
        board_id: board?.board_id ?? null,
      },
      aiSettings,
      controller.signal,
    )
      .then((res) => {
        setSplitState({
          groups: res.firmwares,
          aiEnriched: res.ai_enriched,
          aiNote: res.ai_note,
          loading: false,
          error: null,
        });
        // Keep pickedFunctions synced with refreshed compatibility/metadata
        const byFuncId = new Map<string, SplitFunctionItem>();
        for (const grp of res.firmwares) {
          for (const fn of grp.functions) {
            byFuncId.set(fn.func_id, fn);
          }
        }
        const currentPicked = pickedRef.current;
        const refreshed = currentPicked
          .map((old) => byFuncId.get(old.func_id))
          .filter(
            (fn): fn is SplitFunctionItem =>
              fn !== undefined && fn.board_compatible !== false,
          );
        if (
          refreshed.length !== currentPicked.length ||
          refreshed.some((fn, idx) => fn !== currentPicked[idx])
        ) {
          onChangePickedRef.current(refreshed);
        }
      })
      .catch((err) => {
        if ((err as Error).name === "AbortError") return;
        setSplitState((prev) => ({
          ...prev,
          loading: false,
          error: (err as Error).message || "Failed to split firmware functions",
        }));
      });

    return () => controller.abort();
  }, [selectedFirmwares, board?.board_id, aiSettings]);

  const selectedFidSet = useMemo(
    () => new Set(selectedFirmwares.map((f) => f.fid)),
    [selectedFirmwares],
  );

  const pickedIdSet = useMemo(
    () => new Set(pickedFunctions.map((f) => f.func_id)),
    [pickedFunctions],
  );

  // Derive combined catalog #ifdef features (including transitive deps like captive_portal -> wifi)
  const resolvedCatalogFeatures = useMemo(() => {
    let next: string[] = [];
    for (const fn of pickedFunctions) {
      if (fn.mapped_module_id && featureById(catalog, fn.mapped_module_id)) {
        next = enableFeature(catalog, next, fn.mapped_module_id);
      }
    }
    return filterCompatibleFeatures(catalog, board, next);
  }, [pickedFunctions, catalog, board]);

  const numericPins = useMemo(() => {
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(pins)) {
      if (typeof v === "number") out[k] = v;
    }
    return out;
  }, [pins]);

  const resolvedPins = useMemo(
    () =>
      board ? assignPins(catalog, board, resolvedCatalogFeatures, numericPins) : {},
    [catalog, board, resolvedCatalogFeatures, numericPins],
  );

  const conflicts = useMemo(
    () =>
      board
        ? detectPinConflicts(catalog, board, resolvedCatalogFeatures, resolvedPins)
        : [],
    [catalog, board, resolvedCatalogFeatures, resolvedPins],
  );

  const forgedCount = useMemo(
    () => pickedFunctions.filter((fn) => !fn.mapped_module_id).length,
    [pickedFunctions],
  );

  const estimatedBytes = useMemo(() => {
    const forgedExtraBytes = pickedFunctions
      .filter((fn) => !fn.mapped_module_id)
      .reduce((sum, fn) => sum + fn.estimated_flash_kb * 1000, 0);
    return estimateFlashBytes(
      board?.chip_family,
      resolvedCatalogFeatures,
      forgedExtraBytes,
    );
  }, [board?.chip_family, resolvedCatalogFeatures, pickedFunctions]);

  const estBytes = result?.size_bytes ?? estimatedBytes;
  const partition = useMemo(
    () =>
      resolveEffectivePartition(
        catalog,
        resolvedCatalogFeatures,
        estBytes,
        board?.chip_family,
        board?.flash_size_mb,
      ),
    [catalog, resolvedCatalogFeatures, estBytes, board?.chip_family, board?.flash_size_mb],
  );
  const activePartitionFile = result?.partition ?? partition.file;
  const activePartitionCap = useMemo(
    () =>
      partitionCapacityBytes(
        activePartitionFile,
        board?.chip_family,
        board?.flash_size_mb,
      ),
    [activePartitionFile, board?.chip_family, board?.flash_size_mb],
  );
  const flashUsage = useMemo(
    () =>
      getFlashUsageStatus(
        estBytes,
        activePartitionCap,
        activePartitionFile,
        resolvedCatalogFeatures.includes("ota"),
      ),
    [estBytes, activePartitionCap, activePartitionFile, resolvedCatalogFeatures],
  );
  const estKb = Math.round(estBytes / 1024);
  const flashCapKb = Math.round(activePartitionCap / 1024);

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

  const enabledPinKeys = useMemo(
    () => Object.keys(resolvedPins),
    [resolvedPins],
  );

  function toggleFirmwareSelection(fw: M5BurnerItem) {
    if (building) return;
    if (selectedFidSet.has(fw.fid)) {
      onChangeSelectedFirmwares(selectedFirmwares.filter((x) => x.fid !== fw.fid));
      onChangePickedFunctions(
        pickedFunctions.filter((fn) => fn.source_fid !== fw.fid),
      );
      return;
    }
    if (selectedFirmwares.length >= MAX_SELECTED_FIRMWARES) return;
    onChangeSelectedFirmwares([...selectedFirmwares, fw]);
  }

  async function quickPickTrio() {
    if (building) return;
    const picks: M5BurnerItem[] = [];
    const want = ["bruce", "nemo", "pirate"];
    for (const key of want) {
      let hit = catalogState.items.find((it) =>
        it.name.toLowerCase().includes(key),
      );
      if (!hit) {
        try {
          const res = await searchM5Burner({
            q: key,
            board: board?.board_id,
            limit: 3,
            strictBoard: false,
            sortBy: "downloads",
          });
          hit = res.items[0];
        } catch {
          // Ignore fallback lookup failure
        }
      }
      if (hit && !picks.some((p) => p.fid === hit.fid)) {
        picks.push(hit);
      }
    }
    if (picks.length > 0) {
      onChangeSelectedFirmwares(picks.slice(0, MAX_SELECTED_FIRMWARES));
      onChangePickedFunctions([]);
    }
  }

  function toggleSplitFunction(fn: SplitFunctionItem) {
    if (building || fn.board_compatible === false) return;
    if (pickedIdSet.has(fn.func_id)) {
      onChangePickedFunctions(
        pickedFunctions.filter((x) => x.func_id !== fn.func_id),
      );
    } else {
      onChangePickedFunctions([...pickedFunctions, fn]);
    }
  }

  function selectAllInGroup(group: SplitFirmwareGroup) {
    if (building) return;
    const compatible = group.functions.filter((fn) => fn.board_compatible !== false);
    const merged = [...pickedFunctions];
    for (const fn of compatible) {
      if (!pickedIdSet.has(fn.func_id)) {
        merged.push(fn);
      }
    }
    onChangePickedFunctions(merged);
  }

  function clearGroup(group: SplitFirmwareGroup) {
    if (building) return;
    onChangePickedFunctions(
      pickedFunctions.filter((fn) => fn.source_fid !== group.fid),
    );
  }

  const blockedReason = !board
    ? "Select a target board in the header."
    : pickedFunctions.length === 0
      ? "Cherry-pick 1 or more split functions from Pane 2."
      : conflicts.length > 0
        ? `Resolve ${conflicts.length} GPIO conflict(s) before building.`
        : null;

  const visibleUart =
    uartLines.length > 0
      ? uartLines.join("\n")
      : result?.uart_log ||
        "[splitter] Pick functions from 2–5 firmwares, then click Merge Cherry-Picked Functions & Simulate.";

  return (
    <div className="flex-1 max-w-7xl w-full mx-auto p-gutter-lg flex flex-col gap-gutter-lg">
      {/* Top Cross-Firmware Banner */}
      <section className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-md flex flex-wrap items-center justify-between gap-gutter-md">
        <div className="flex items-start gap-gutter-md">
          <div className="w-10 h-10 rounded-md bg-dark-surface-container-low border border-dark-outline-variant flex items-center justify-center text-dark-primary shrink-0">
            <span
              className="material-symbols-outlined"
              style={{ fontSize: "22px" }}
              aria-hidden="true"
            >
              call_split
            </span>
          </div>
          <div>
            <h2 className="font-headline text-headline-md text-dark-on-surface">
              M5Burner Cross-Firmware Feature Splitter
            </h2>
            <p className="font-body text-body-sm text-dark-on-surface-variant">
              Select 2–5 M5Burner firmwares, inspect their split modules &amp; GitHub sources, cherry-pick individual functions across repos, and forge one unified QEMU-verified{" "}
              <code className="font-mono text-dark-primary">.bin</code>.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-gutter-sm">
          {catalogState.items.length > 0 ? (
            <button
              type="button"
              disabled={building}
              onClick={quickPickTrio}
              className="inline-flex items-center gap-1.5 px-gutter-md py-1.5 rounded-md bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary text-dark-primary font-label text-label-sm transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "16px" }}
                aria-hidden="true"
              >
                auto_awesome
              </span>
              <span>Sample Trio: Bruce + NEMO + Bit Pirate</span>
            </button>
          ) : null}
          <span className="px-gutter-sm py-1 rounded bg-dark-surface-container-low border border-dark-outline-variant font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">
            {selectedFirmwares.length}/{MAX_SELECTED_FIRMWARES} firmwares ·{" "}
            <strong className="text-dark-primary">{pickedFunctions.length}</strong>{" "}
            picked
          </span>
        </div>
      </section>

      {/* Main 3-Pane Stitch Workspace */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-start">
        {/* PANE 1: M5Burner Firmware Multi-Selector */}
        <section
          aria-label="M5Burner Firmware Multi-Selector"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          <header className="flex items-center justify-between gap-gutter-sm">
            <div>
              <h3 className="font-headline text-headline-sm text-dark-on-surface">
                1. M5Burner Multi-Selector
              </h3>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Pick 2–5 firmwares (sorted by downloads)
              </p>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="px-2 py-0.5 rounded bg-dark-primary-container text-dark-on-primary-container font-mono text-[11px] tabular-nums">
                {selectedFirmwares.length}/{MAX_SELECTED_FIRMWARES}
              </span>
              {selectedFirmwares.length > 0 ? (
                <button
                  type="button"
                  disabled={building}
                  onClick={() => {
                    if (building) return;
                    onChangeSelectedFirmwares([]);
                    onChangePickedFunctions([]);
                  }}
                  className="px-2 py-0.5 rounded bg-dark-surface-container-low border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface-variant hover:text-dark-on-surface disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  Clear
                </button>
              ) : null}
            </div>
          </header>

          {/* Search Input */}
          <div className="relative flex items-center">
            <span
              aria-hidden="true"
              className="material-symbols-outlined text-dark-on-surface-variant absolute left-3 pointer-events-none"
              style={{ fontSize: "18px" }}
            >
              search
            </span>
            <input
              type="search"
              value={fwQuery}
              onChange={(e) => setFwQuery(e.target.value)}
              placeholder="Search Bruce, NEMO, Marauder, Bit Pirate, GhostESP..."
              className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant pl-9 pr-gutter-md py-gutter-sm font-body text-body-sm text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
            />
          </div>

          {/* Board Filter Pills */}
          <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
            <div className="inline-flex p-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant gap-0.5">
              <button
                type="button"
                onClick={() => setStrictBoardOnly(false)}
                className={`px-2 py-1 rounded font-label text-[11px] transition-colors ${
                  !strictBoardOnly
                    ? "bg-dark-primary text-dark-on-primary"
                    : "text-dark-on-surface-variant hover:text-dark-on-surface"
                }`}
              >
                All Firmwares
              </button>
              <button
                type="button"
                onClick={() => setStrictBoardOnly(true)}
                className={`px-2 py-1 rounded font-label text-[11px] transition-colors ${
                  strictBoardOnly
                    ? "bg-dark-primary text-dark-on-primary"
                    : "text-dark-on-surface-variant hover:text-dark-on-surface"
                }`}
              >
                Target Board Only
              </button>
            </div>
            <span className="font-mono text-[11px] text-dark-on-surface-variant tabular-nums">
              {catalogState.loading
                ? "Loading..."
                : `${catalogState.total} · ${catalogState.source.toUpperCase()}`}
            </span>
          </div>

          {catalogState.error ? (
            <div
              role="alert"
              className="rounded-md bg-blocked-container/40 border border-blocked p-gutter-sm font-body text-body-sm text-on-blocked-container"
            >
              {catalogState.error}
            </div>
          ) : null}

          {/* Scrollable Firmware Checkbox List */}
          <div className="flex flex-col gap-gutter-xs max-h-[600px] overflow-y-auto pr-1">
            {catalogState.loading && catalogState.items.length === 0 ? (
              [0, 1, 2, 3].map((n) => (
                <div
                  key={n}
                  className="h-20 rounded-md bg-dark-surface-container-low border border-dark-outline-variant animate-pulse"
                />
              ))
            ) : catalogState.items.length === 0 ? (
              <p className="p-gutter-md text-center font-body text-body-sm text-dark-on-surface-variant">
                No M5Burner firmwares matched &ldquo;{fwQuery}&rdquo;.
              </p>
            ) : (
              catalogState.items.map((fw) => {
                const checked = selectedFidSet.has(fw.fid);
                const disabled =
                  building ||
                  (!checked && selectedFirmwares.length >= MAX_SELECTED_FIRMWARES);
                return (
                  <label
                    key={fw.fid}
                    className={`rounded-md border p-gutter-sm flex items-start gap-gutter-sm transition-colors duration-state-change ${
                      checked
                        ? "bg-dark-surface-container-high border-dark-primary"
                        : "bg-dark-surface-container-low border-dark-outline-variant hover:border-dark-outline"
                    } ${disabled ? "opacity-55 cursor-not-allowed" : "cursor-pointer"}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={disabled}
                      onChange={() => toggleFirmwareSelection(fw)}
                      className="mt-1 h-4 w-4 rounded accent-dark-primary shrink-0 cursor-pointer"
                    />
                    <div className="min-w-0 flex-1 flex flex-col gap-1">
                      <div className="flex items-start justify-between gap-1.5">
                        <span className="font-label text-label-lg text-dark-on-surface leading-snug truncate">
                          {fw.name}
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-[10px] text-dark-primary uppercase shrink-0">
                          {fw.category}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-dark-on-surface-variant">
                        <span>{fw.author}</span>
                        <span>·</span>
                        <span className="text-dark-primary tabular-nums">
                          ⬇️ {fw.downloads.toLocaleString()}
                        </span>
                        {fw.board_match ? (
                          <span className="px-1.5 py-0.2 rounded bg-safe-container text-on-safe-container text-[10px]">
                            Board Match
                          </span>
                        ) : null}
                      </div>

                      {fw.github ? (
                        <span className="font-mono text-[10px] text-dark-on-surface-variant truncate">
                          github.com/{shortRepoLabel(fw.github)}
                        </span>
                      ) : null}
                    </div>
                  </label>
                );
              })
            )}
          </div>
        </section>

        {/* PANE 2: Split Functions Inspector */}
        <section
          aria-label="Split Functions Inspector"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          <header className="flex items-center justify-between gap-gutter-sm">
            <div>
              <h3 className="font-headline text-headline-sm text-dark-on-surface">
                2. Split Functions Inspector
              </h3>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Cherry-pick granular capabilities per firmware
              </p>
            </div>
            <span
              className={`px-2 py-0.5 rounded font-mono text-[11px] ${
                splitState.aiEnriched
                  ? "bg-safe-container text-on-safe-container"
                  : "bg-dark-surface-container-low border border-dark-outline-variant text-dark-primary"
              }`}
            >
              {splitState.loading
                ? "Splitting..."
                : splitState.aiEnriched
                  ? "AI Enriched"
                  : "Auto-Split"}
            </span>
          </header>

          {splitState.error ? (
            <div
              role="alert"
              className="rounded-md bg-blocked-container/40 border border-blocked p-gutter-sm font-body text-body-sm text-on-blocked-container"
            >
              {splitState.error}
            </div>
          ) : null}

          {selectedFirmwares.length === 0 ? (
            <div className="rounded-md bg-dark-surface-container-low border border-dashed border-dark-outline-variant p-gutter-xl text-center flex flex-col items-center gap-gutter-sm">
              <span
                className="material-symbols-outlined text-dark-primary"
                style={{ fontSize: "28px" }}
                aria-hidden="true"
              >
                call_split
              </span>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Check 2–5 firmwares in Pane 1 (for example Bruce + NEMO + Bit Pirate) to automatically split their features into toggleable functions.
              </p>
            </div>
          ) : splitState.loading && splitState.groups.length === 0 ? (
            <div className="flex flex-col gap-gutter-sm">
              {selectedFirmwares.map((fw) => (
                <div
                  key={fw.fid}
                  className="h-32 rounded-md bg-dark-surface-container-low border border-dark-outline-variant animate-pulse"
                />
              ))}
            </div>
          ) : (
            <div className="flex flex-col gap-gutter-md max-h-[650px] overflow-y-auto pr-1">
              {splitState.groups.map((group) => {
                const expanded = !collapsedFids[group.fid];
                const pickedInGroup = group.functions.filter((fn) =>
                  pickedIdSet.has(fn.func_id),
                ).length;

                return (
                  <article
                    key={group.fid}
                    className="rounded-md bg-dark-surface-container-low border border-dark-outline-variant overflow-hidden"
                  >
                    {/* Card Header */}
                    <div className="p-gutter-sm bg-dark-surface-container-high border-b border-dark-outline-variant flex flex-col gap-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            setCollapsedFids((prev) => ({
                              ...prev,
                              [group.fid]: expanded,
                            }))
                          }
                          className="min-w-0 flex-1 text-left flex items-center gap-1.5"
                        >
                          <span
                            className="material-symbols-outlined text-dark-primary shrink-0"
                            style={{ fontSize: "18px" }}
                            aria-hidden="true"
                          >
                            {expanded ? "expand_less" : "expand_more"}
                          </span>
                          <span className="font-headline text-label-lg text-dark-on-surface truncate">
                            {group.name}
                          </span>
                        </button>
                        <span className="px-1.5 py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-[10px] tabular-nums shrink-0">
                          {pickedInGroup}/{group.functions.length} picked
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-1.5 pl-6">
                        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-dark-on-surface-variant">
                          <span>{group.author}</span>
                          <span>·</span>
                          <span>⬇️ {group.downloads.toLocaleString()}</span>
                          {group.github ? (
                            <a
                              href={group.github}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-primary hover:border-dark-primary"
                            >
                              <span>{shortRepoLabel(group.github)}</span>
                              <span
                                className="material-symbols-outlined"
                                style={{ fontSize: "11px" }}
                                aria-hidden="true"
                              >
                                open_in_new
                              </span>
                            </a>
                          ) : null}
                        </div>

                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            disabled={building}
                            onClick={() => selectAllInGroup(group)}
                            className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant hover:border-dark-primary font-mono text-[10px] text-dark-primary disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            Select All
                          </button>
                          <button
                            type="button"
                            disabled={building}
                            onClick={() => clearGroup(group)}
                            className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant hover:border-dark-outline font-mono text-[10px] text-dark-on-surface-variant disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            Clear
                          </button>
                        </div>
                      </div>
                    </div>

                    {/* Toggleable Split Functions */}
                    {expanded ? (
                      <div className="p-gutter-sm flex flex-col gap-1.5">
                        {group.functions.map((fn) => {
                          const active = pickedIdSet.has(fn.func_id);
                          const incompat = fn.board_compatible === false;
                          return (
                            <button
                              key={fn.func_id}
                              type="button"
                              disabled={building || incompat}
                              onClick={() => toggleSplitFunction(fn)}
                              className={`w-full text-left rounded border p-gutter-xs transition-colors duration-state-change flex items-start justify-between gap-2 ${
                                incompat || building
                                  ? "bg-dark-surface-container-lowest border-dark-outline-variant/50 opacity-55 cursor-not-allowed"
                                  : active
                                    ? "bg-dark-surface-container-high border-dark-primary"
                                    : "bg-dark-surface-container-lowest border-dark-outline-variant hover:border-dark-outline"
                              }`}
                            >
                              <div className="min-w-0 flex-1 flex flex-col gap-0.5">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span
                                    className="material-symbols-outlined shrink-0"
                                    style={{ fontSize: "16px" }}
                                    aria-hidden="true"
                                  >
                                    {active
                                      ? "check_box"
                                      : "check_box_outline_blank"}
                                  </span>
                                  <span className="font-label text-label-sm text-dark-on-surface">
                                    {fn.function_name}
                                  </span>
                                </div>
                                <div className="flex flex-wrap items-center gap-1 pl-5">
                                  <span className="px-1.5 py-0.2 rounded bg-dark-surface-container border border-dark-outline-variant font-mono text-[10px] text-dark-on-surface-variant">
                                    {fn.category}
                                  </span>
                                  <span className="px-1.5 py-0.2 rounded bg-dark-surface-container font-mono text-[10px] text-dark-primary tabular-nums">
                                    +{fn.estimated_flash_kb} KB
                                  </span>
                                  {fn.mapped_module_id ? (
                                    <span className="px-1.5 py-0.2 rounded bg-safe-container/60 text-on-safe-container font-mono text-[10px]">
                                      #ifdef {fn.mapped_module_id}
                                    </span>
                                  ) : (
                                    <span className="px-1.5 py-0.2 rounded bg-dark-primary-container/60 text-dark-on-primary-container font-mono text-[10px]">
                                      AI Forge: {fn.forge_spec?.slug ?? "custom"}
                                    </span>
                                  )}
                                  {incompat && fn.incompatible_reason ? (
                                    <span className="font-mono text-[10px] text-blocked">
                                      {fn.incompatible_reason}
                                    </span>
                                  ) : null}
                                </div>
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {/* PANE 3: Merged Cross-Firmware Recipe & Build Runner */}
        <section
          aria-label="Merged Cross-Firmware Recipe and Build Runner"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          {/* Combined Stack Card */}
          <article className="bg-dark-surface-container-high border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
            <header className="flex items-start justify-between gap-gutter-sm">
              <div>
                <h3 className="font-headline text-headline-sm text-dark-on-surface">
                  3. Merged Cross-Firmware Stack
                </h3>
                <p className="font-body text-body-sm text-dark-on-surface-variant">
                  {board?.chip_family ?? "ESP32"} · {activePartitionFile}
                  {partition.otaCapable ? " (OTA)" : ""}
                  {partition.autoSelectedHugeApp ? " · Auto 3 MB" : ""}
                </p>
              </div>
              <span className="font-mono text-mono-sm text-dark-primary tabular-nums">
                {resolvedCatalogFeatures.length} #ifdef + {forgedCount} forge
              </span>
            </header>

            {pickedFunctions.length === 0 ? (
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Cherry-pick functions across firmwares in Pane 2 to assemble your unified custom build.
              </p>
            ) : (
              <div className="flex flex-col gap-1 max-h-48 overflow-y-auto pr-1">
                {pickedFunctions.map((fn) => (
                  <div
                    key={fn.func_id}
                    className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-2 py-1 flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0 flex flex-col">
                      <span className="font-label text-label-sm text-dark-on-surface truncate">
                        {fn.function_name}
                      </span>
                      <span className="font-mono text-[10px] text-dark-primary truncate">
                        {fn.source_firmware_name} ·{" "}
                        {fn.mapped_module_id
                          ? `module:${fn.mapped_module_id}`
                          : `forge:${fn.forge_spec?.slug ?? "custom"}`}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={building}
                      aria-label={`Remove ${fn.function_name}`}
                      onClick={() => toggleSplitFunction(fn)}
                      className="text-dark-on-surface-variant hover:text-blocked shrink-0 flex items-center disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      <span
                        className="material-symbols-outlined"
                        style={{ fontSize: "16px" }}
                        aria-hidden="true"
                      >
                        close
                      </span>
                    </button>
                  </div>
                ))}
              </div>
            )}

            {/* Flash Footprint */}
            <div className="flex flex-col gap-1.5 pt-gutter-xs border-t border-dark-outline-variant/60">
              <div className="flex items-center justify-between gap-2">
                <span className="font-label text-label-sm text-dark-on-surface-variant">
                  {result?.size_bytes ? "Compiled App Size" : "Estimated Footprint"}
                </span>
                <span
                  className={`font-mono text-mono-sm tabular-nums ${
                    flashUsage.level === "critical"
                      ? "text-blocked"
                      : flashUsage.level === "warning"
                        ? "text-caution"
                        : "text-dark-on-surface"
                  }`}
                >
                  {estKb.toLocaleString()} KB / {flashCapKb.toLocaleString()} KB (
                  {flashUsage.rawPct.toFixed(1)}%)
                </span>
              </div>
              <div className="w-full h-2 rounded-full bg-dark-surface-container-lowest overflow-hidden border border-dark-outline-variant">
                <div
                  className={`h-full rounded-full transition-all duration-state-change ${
                    flashUsage.level === "critical"
                      ? "bg-blocked"
                      : flashUsage.level === "warning"
                        ? "bg-caution"
                        : "bg-dark-primary"
                  }`}
                  style={{ width: `${flashUsage.barPct.toFixed(1)}%` }}
                />
              </div>
              {flashUsage.warningMessage ? (
                <div
                  role="status"
                  className={`rounded px-gutter-sm py-1 border font-mono text-[11px] flex items-start gap-1.5 ${
                    flashUsage.level === "critical"
                      ? "bg-blocked-container/40 border-blocked text-on-blocked-container"
                      : "bg-caution-container/40 border-caution text-on-caution-container"
                  }`}
                >
                  <span
                    className={`material-symbols-outlined shrink-0 ${
                      flashUsage.level === "critical" ? "text-blocked" : "text-caution"
                    }`}
                    style={{ fontSize: "15px" }}
                    aria-hidden="true"
                  >
                    warning
                  </span>
                  <span>{flashUsage.warningMessage}</span>
                </div>
              ) : null}
            </div>
          </article>

          {/* Live GPIO Pin Conflict Banner */}
          {conflicts.length > 0 ? (
            <div
              role="alert"
              className="rounded-md bg-blocked-container/50 border border-blocked p-gutter-sm flex flex-col gap-1"
            >
              <div className="flex items-center gap-1.5 text-on-blocked-container font-label text-label-sm">
                <span
                  className="material-symbols-outlined text-blocked"
                  style={{ fontSize: "16px" }}
                  aria-hidden="true"
                >
                  warning
                </span>
                <span>GPIO Pin Conflict Detected</span>
              </div>
              {conflicts.map((c) => (
                <p
                  key={`${c.kind}-${c.pin}-${c.keys.join(",")}`}
                  className="font-body text-body-sm text-on-blocked-container"
                >
                  {c.message}
                </p>
              ))}
            </div>
          ) : null}

          {/* Live GPIO Pin Assignment Table */}
          <div className="flex flex-col gap-gutter-xs">
            <div className="flex items-center justify-between">
              <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                GPIO Pin Assignment
              </span>
              <span className="font-mono text-[11px] text-safe">
                {conflicts.length === 0 ? "0 conflicts" : `${conflicts.length} conflict(s)`}
              </span>
            </div>
            <div className="rounded-md border border-dark-outline-variant overflow-hidden">
              <table className="w-full text-left border-collapse">
                <thead className="bg-dark-surface-container-lowest border-b border-dark-outline-variant">
                  <tr>
                    <th className="px-gutter-sm py-1 font-label text-[11px] text-dark-on-surface-variant">
                      Role
                    </th>
                    <th className="px-gutter-sm py-1 font-label text-[11px] text-dark-on-surface-variant">
                      GPIO
                    </th>
                    <th className="px-gutter-sm py-1 font-label text-[11px] text-dark-on-surface-variant">
                      Status
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-dark-outline-variant bg-dark-surface-container-low">
                  {enabledPinKeys.length === 0 || !board ? (
                    <tr>
                      <td
                        colSpan={3}
                        className="px-gutter-sm py-gutter-sm font-body text-body-sm text-dark-on-surface-variant"
                      >
                        No external GPIO conflicts (uses built-in peripherals or auto-assigned safe pins).
                      </td>
                    </tr>
                  ) : (
                    enabledPinKeys.map((key) => {
                      const feat = featureForPinKey(catalog, key) ?? {
                        id: key,
                        name: key,
                        flag: key.toUpperCase(),
                        pin_type:
                          key.endsWith("_sda") || key.endsWith("_scl")
                            ? "i2c"
                            : "digital_out",
                      };
                      const currentPin = resolvedPins[key];
                      const hasConflict = conflicts.some((c) =>
                        c.keys.includes(key),
                      );
                      const isInputOnly = board.input_only_gpio.includes(currentPin);
                      const usedElsewhere = new Map<number, string>();
                      for (const [otherKey, otherPin] of Object.entries(resolvedPins)) {
                        if (otherKey !== key && !canSharePin(key, otherKey)) {
                          usedElsewhere.set(
                            otherPin,
                            featureForPinKey(catalog, otherKey)?.name ?? otherKey,
                          );
                        }
                      }
                      const options = pinOptions(board, feat, usedElsewhere, key);

                      return (
                        <tr key={key}>
                          <td className="px-gutter-sm py-1 font-mono text-[11px] text-dark-on-surface">
                            {key}
                          </td>
                          <td className="px-gutter-sm py-1">
                            <select
                              value={currentPin}
                              disabled={building}
                              onChange={(e) =>
                                onChangePin(key, Number(e.target.value))
                              }
                              className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-1.5 py-0.5 font-mono text-[11px] text-dark-on-surface focus:border-dark-primary focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
                            >
                              {options.map((opt) => (
                                <option
                                  key={opt.pin}
                                  value={opt.pin}
                                  disabled={opt.disabled && opt.pin !== currentPin}
                                >
                                  GPIO{opt.pin}
                                  {opt.reason ? ` (${opt.reason})` : ""}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td className="px-gutter-sm py-1">
                            {hasConflict ? (
                              <span className="px-1.5 py-0.5 rounded bg-blocked-container text-on-blocked-container font-mono text-[10px]">
                                Conflict
                              </span>
                            ) : isInputOnly ? (
                              <span className="px-1.5 py-0.5 rounded bg-caution-container text-on-caution-container font-mono text-[10px]">
                                Input-Only
                              </span>
                            ) : (
                              <span className="px-1.5 py-0.5 rounded bg-safe-container text-on-safe-container font-mono text-[10px]">
                                Safe
                              </span>
                            )}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Optional Network & AI Rule Overrides */}
          <div className="rounded-md border border-dark-outline-variant bg-dark-surface-container-low overflow-hidden">
            <button
              type="button"
              onClick={() => setAdvancedOpen((o) => !o)}
              className="w-full px-gutter-sm py-1.5 flex items-center justify-between font-label text-label-sm text-dark-on-surface-variant hover:text-dark-on-surface"
            >
              <span>Optional Network &amp; AI Rule Overrides (auto-filled if empty)</span>
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "16px" }}
                aria-hidden="true"
              >
                {advancedOpen ? "expand_less" : "expand_more"}
              </span>
            </button>
            {advancedOpen ? (
              <div className="p-gutter-sm border-t border-dark-outline-variant flex flex-col gap-gutter-xs">
                <div className="grid grid-cols-2 gap-gutter-xs">
                  <input
                    type="text"
                    disabled={building}
                    value={config.wifi_ssid ?? ""}
                    onChange={(e) => onChangeConfig("wifi_ssid", e.target.value)}
                    placeholder="Wi-Fi SSID (default: ESP-Studio-Lab)"
                    className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-2 py-1 font-mono text-[11px] text-dark-on-surface focus:border-dark-primary focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
                  />
                  <input
                    type="password"
                    disabled={building}
                    value={config.wifi_pass ?? ""}
                    onChange={(e) => onChangeConfig("wifi_pass", e.target.value)}
                    placeholder="Wi-Fi Pass (auto lab default)"
                    className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-2 py-1 font-mono text-[11px] text-dark-on-surface focus:border-dark-primary focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
                  />
                </div>
                <textarea
                  rows={2}
                  disabled={building}
                  value={customRulePrompt}
                  onChange={(e) => onChangeCustomRulePrompt(e.target.value)}
                  placeholder="Optional custom AI integration prompt across picked modules..."
                  className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-2 py-1 font-body text-body-sm text-dark-on-surface focus:border-dark-primary focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
                />
              </div>
            ) : null}
          </div>

          {/* Primary Build CTA */}
          <div className="flex flex-col gap-gutter-xs">
            <button
              type="button"
              disabled={building || Boolean(blockedReason)}
              onClick={() =>
                onMergeAndSimulate(
                  pickedFunctions,
                  resolvedPins,
                  resolvedCatalogFeatures,
                )
              }
              className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <span
                className={`material-symbols-outlined ${building ? "animate-spin" : ""}`}
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                {building ? "progress_activity" : "merge_type"}
              </span>
              <span className="font-label text-label-lg">
                {building
                  ? "Forging, Healing & Compiling..."
                  : "Merge Cherry-Picked Functions & Simulate"}
              </span>
            </button>
            {building ? (
              <div className="rounded-md bg-dark-surface-container-low border border-dark-primary/50 p-gutter-sm flex items-center gap-gutter-sm">
                <span className="font-mono text-[11px] text-dark-primary tabular-nums shrink-0">
                  {pipelinePct}%
                </span>
                <div
                  role="progressbar"
                  aria-label="Splitter build progress"
                  aria-valuenow={pipelinePct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  className="flex-1 h-2 rounded-full bg-dark-surface-container-lowest border border-dark-outline-variant overflow-hidden"
                >
                  <div
                    className="h-full rounded-full bg-dark-primary transition-all duration-surface-enter"
                    style={{ width: `${pipelinePct}%` }}
                  />
                </div>
                <button
                  type="button"
                  onClick={onCancelBuild}
                  className="inline-flex items-center gap-1 px-gutter-sm py-1 rounded-md bg-blocked-container border border-blocked text-on-blocked-container hover:bg-blocked/30 font-label text-label-sm shrink-0"
                >
                  <span
                    className="material-symbols-outlined"
                    style={{ fontSize: "14px" }}
                    aria-hidden="true"
                  >
                    cancel
                  </span>
                  <span>Cancel Build</span>
                </button>
              </div>
            ) : null}
          </div>

          {blockedReason && !building ? (
            <p className="font-body text-body-sm text-caution">{blockedReason}</p>
          ) : null}

          {errorMessage ? (
            <div
              role="alert"
              className="rounded-md bg-blocked-container/40 border border-blocked p-gutter-sm font-mono text-mono-sm text-on-blocked-container whitespace-pre-wrap max-h-36 overflow-y-auto"
            >
              {errorMessage}
            </div>
          ) : null}

          {/* 5-Stage Pipeline Tracker */}
          <div className="bg-dark-surface-container-low border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-xs">
            <div className="flex items-center justify-between">
              <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                5-Stage Cross-Firmware Pipeline
              </span>
              <button
                type="button"
                onClick={onOpenSimulator}
                className="font-mono text-mono-sm text-dark-primary hover:underline"
              >
                QEMU View →
              </button>
            </div>
            <ol className="flex flex-col gap-1">
              {stages.map((st, idx) => {
                const isStage4Skipped =
                  st.id === "boot" &&
                  (st.status === "skipped" ||
                    (st.status === "warning" &&
                      (result?.simulation?.status === "skipped" ||
                        /skip|no machine|unsupported/i.test(st.summary))));
                return (
                  <li key={st.id} className="flex items-start gap-2 py-0.5">
                    <StageStatusIcon
                      status={isStage4Skipped ? "skipped" : st.status}
                    />
                    <div className="min-w-0 flex flex-col">
                      <span className="font-body text-body-sm text-dark-on-surface truncate">
                        {st.name || `${idx + 1}. ${st.id}`}
                      </span>
                      <span
                        className={`font-mono text-[11px] ${
                          isStage4Skipped
                            ? "text-on-caution-container/90 whitespace-normal break-words"
                            : "text-dark-on-surface-variant truncate"
                        }`}
                      >
                        {isStage4Skipped && !/^skipped/i.test(st.summary)
                          ? `Skipped — ${st.summary}`
                          : st.summary}
                      </span>
                    </div>
                  </li>
                );
              })}
            </ol>
          </div>

          {/* Collapsible UART Monitor */}
          <div className="rounded-md border border-dark-outline-variant overflow-hidden bg-dark-surface-container-lowest">
            <button
              type="button"
              aria-expanded={terminalOpen}
              onClick={() => setTerminalOpen((o) => !o)}
              className="w-full flex items-center justify-between px-gutter-md py-1.5 bg-dark-surface-container-low border-b border-dark-outline-variant font-mono text-[11px] text-dark-on-surface"
            >
              <span>QEMU Serial UART Tail</span>
              <span
                className="material-symbols-outlined text-dark-on-surface-variant"
                style={{ fontSize: "16px" }}
                aria-hidden="true"
              >
                {terminalOpen ? "expand_less" : "expand_more"}
              </span>
            </button>
            {terminalOpen ? (
              <pre className="p-gutter-sm font-mono text-[11px] text-dark-on-surface-variant overflow-x-auto max-h-36 overflow-y-auto whitespace-pre-wrap">
                {visibleUart}
              </pre>
            ) : null}
          </div>

          {/* Result Links to Simulator, Flasher & Artifact Downloads */}
          {result ? (
            <div className="flex flex-col gap-gutter-xs pt-1">
              <div className="grid grid-cols-2 gap-gutter-xs">
                <button
                  type="button"
                  onClick={onOpenSimulator}
                  className="inline-flex items-center justify-center gap-1.5 px-gutter-sm py-1.5 rounded-md bg-dark-surface-container-high border border-dark-primary text-dark-primary hover:bg-dark-surface-bright font-label text-label-sm"
                >
                  <span
                    className="material-symbols-outlined"
                    style={{ fontSize: "16px" }}
                    aria-hidden="true"
                  >
                    terminal
                  </span>
                  <span>QEMU Simulator</span>
                </button>
                <button
                  type="button"
                  onClick={onOpenFlasher}
                  className="inline-flex items-center justify-center gap-1.5 px-gutter-sm py-1.5 rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary font-label text-label-sm"
                >
                  <span
                    className="material-symbols-outlined"
                    style={{ fontSize: "16px" }}
                    aria-hidden="true"
                  >
                    usb
                  </span>
                  <span>WebUSB Flasher</span>
                </button>
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                <a
                  href={new URL(result.bin_url, API_ORIGIN).toString()}
                  download={`${result.board_id}-${result.job_id.slice(0, 8)}.bin`}
                  className="inline-flex items-center justify-center px-2 py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
                >
                  App .BIN
                </a>
                <a
                  href={new URL(result.full_image_url, API_ORIGIN).toString()}
                  download={`${result.board_id}-${result.job_id.slice(0, 8)}-full.bin`}
                  className="inline-flex items-center justify-center px-2 py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
                >
                  Full 4MB
                </a>
                <a
                  href={new URL(result.source_zip_url, API_ORIGIN).toString()}
                  download={`esp-firmware-${result.job_id.slice(0, 8)}.zip`}
                  className="inline-flex items-center justify-center px-2 py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface"
                >
                  Source .ZIP
                </a>
              </div>
            </div>
          ) : null}
        </section>
      </main>
    </div>
  );
}
