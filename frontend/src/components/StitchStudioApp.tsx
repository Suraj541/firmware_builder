"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AIProviderSettings } from "@/components/AIProviderSettings";
import { ComponentCatalog } from "@/components/ComponentCatalog";
import { ESPFirmwareStudio } from "@/components/ESPFirmwareStudio";
import { M5BurnerSplitter } from "@/components/M5BurnerSplitter";
import { QEMUSimulator } from "@/components/QEMUSimulator";
import { StitchHeader } from "@/components/StitchHeader";
import type { WorkspaceTab } from "@/components/StitchHeader";
import { WebUSBFlasher } from "@/components/WebUSBFlasher";
import {
  ALL_PIN_KEYS,
  assignPins,
  enableFeature,
  featureById,
  featureCompatibilityError,
  filterCompatibleFeatures,
  isPinConfigKey,
} from "@/lib/pins";
import {
  INITIAL_5_STAGES,
  saveCustomModule,
  streamAiDiscoverAndMerge,
  streamAiForgeModule,
  streamMergeSelectedFunctions,
} from "@/lib/studioApi";
import type {
  BackendStage,
  DiscoverMergeResult,
  ForgeLiveInfo,
  ForgedModuleMeta,
  M5BurnerItem,
  SplitFunctionItem,
  StreamCallbacks,
} from "@/lib/studioApi";
import { useAiSettings } from "@/lib/useAiSettings";
import { API_ORIGIN } from "@/lib/useBuild";
import type { Catalog, PresetRecipe } from "@/types/catalog";

export function StitchStudioApp({ catalog }: { catalog: Catalog }) {
  const defaultBoardId = catalog.boards["m5stack-stickc-plus2"]
    ? "m5stack-stickc-plus2"
    : catalog.boards.esp32dev
      ? "esp32dev"
      : Object.keys(catalog.boards)[0] ?? "esp32dev";

  const [liveCatalog, setLiveCatalog] = useState<Catalog>(catalog);
  const [boardId, setBoardId] = useState<string>(defaultBoardId);
  const [enabledFeatures, setEnabledFeatures] = useState<string[]>(() => {
    let list: string[] = [];
    if (catalog.boards["m5stack-stickc-plus2"]) {
      list = enableFeature(catalog, list, "m5_unified");
      list = enableFeature(catalog, list, "ir_remote");
    }
    return list;
  });
  const [requestedFunctions, setRequestedFunctions] = useState<string[]>([
    "IR remote",
    "Wi-Fi AP scanner",
  ]);
  const [pins, setPins] = useState<Record<string, number>>({});
  const [config, setConfig] = useState<Record<string, string>>({});
  const [customRulePrompt, setCustomRulePrompt] = useState<string>("");
  const [activePresetId, setActivePresetId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<WorkspaceTab>("studio");
  const [aiOpen, setAiOpen] = useState(false);

  const [stages, setStages] = useState<BackendStage[]>(INITIAL_5_STAGES);
  const [references, setReferences] = useState<M5BurnerItem[]>([]);
  const [liveForgeInfo, setLiveForgeInfo] = useState<ForgeLiveInfo | null>(null);
  const [uartLines, setUartLines] = useState<string[]>([]);
  const [building, setBuilding] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [result, setResult] = useState<DiscoverMergeResult | null>(null);
  const [savingModule, setSavingModule] = useState(false);
  const [savedFeatureIds, setSavedFeatureIds] = useState<string[]>([]);
  const [saveModuleError, setSaveModuleError] = useState<string | null>(null);
  const [selectedSplitFirmwares, setSelectedSplitFirmwares] = useState<M5BurnerItem[]>([]);
  const [pickedSplitFunctions, setPickedSplitFunctions] = useState<SplitFunctionItem[]>([]);

  const abortRef = useRef<AbortController | null>(null);
  const ai = useAiSettings();
  const board = liveCatalog.boards[boardId] ?? null;

  useEffect(() => {
    let cancelled = false;
    const ctrl = new AbortController();
    fetch(`${API_ORIGIN}/api/catalog`, { cache: "no-store", signal: ctrl.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((fresh: Catalog | null) => {
        if (!cancelled && fresh && fresh.boards && Array.isArray(fresh.features)) {
          setLiveCatalog(fresh);
          const nextBoard = fresh.boards[boardId] ?? null;
          if (nextBoard) {
            setEnabledFeatures((prev) =>
              filterCompatibleFeatures(fresh, nextBoard, prev),
            );
          }
        }
      })
      .catch(() => {
        // Keep initial SSR catalog when backend is restarting/unreachable.
      });
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  const resolvedPins = useMemo(
    () => (board ? assignPins(liveCatalog, board, enabledFeatures, pins) : {}),
    [liveCatalog, board, enabledFeatures, pins],
  );

  function resetRunOutput() {
    setResult(null);
    setLiveForgeInfo(null);
    setErrorMessage(null);
    setSaveModuleError(null);
    setStages(INITIAL_5_STAGES);
  }

  function handleSelectBoard(nextBoardId: string) {
    setBoardId(nextBoardId);
    const nextBoard = liveCatalog.boards[nextBoardId] ?? null;
    setEnabledFeatures((prev) =>
      filterCompatibleFeatures(liveCatalog, nextBoard, prev),
    );
    if (nextBoard) {
      setPickedSplitFunctions((prev) =>
        prev.filter((fn) => {
          if (!fn.mapped_module_id) return true;
          const compatibleSet = new Set(
            filterCompatibleFeatures(
              liveCatalog,
              nextBoard,
              enableFeature(liveCatalog, [], fn.mapped_module_id),
            ),
          );
          return compatibleSet.has(fn.mapped_module_id);
        }),
      );
    }
    setPins({});
    setActivePresetId(null);
    resetRunOutput();
  }

  function handleToggleFeature(featureId: string, next: boolean) {
    if (next) {
      const feat = featureById(liveCatalog, featureId);
      if (!feat || featureCompatibilityError(board, feat) !== null) {
        return;
      }
    }
    setEnabledFeatures((prev) =>
      next
        ? filterCompatibleFeatures(
            liveCatalog,
            board,
            enableFeature(liveCatalog, prev, featureId),
          )
        : prev.filter((id) => id !== featureId),
    );
    setActivePresetId(null);
    resetRunOutput();
  }

  function handleAddFunctions(fns: string[], inferredIds?: string[]) {
    setRequestedFunctions((prev) => [...new Set([...prev, ...fns])]);
    if (inferredIds && inferredIds.length > 0) {
      setEnabledFeatures((prev) => {
        let next = [...prev];
        for (const id of inferredIds) {
          const feat = featureById(liveCatalog, id);
          if (feat && featureCompatibilityError(board, feat) === null) {
            next = enableFeature(liveCatalog, next, id);
          }
        }
        return filterCompatibleFeatures(liveCatalog, board, next);
      });
    }
    setActivePresetId(null);
    resetRunOutput();
    setActiveTab("studio");
  }

  function handleApplyPreset(preset: PresetRecipe) {
    const targetBoard = liveCatalog.boards[preset.board_id] ?? board;
    if (liveCatalog.boards[preset.board_id]) {
      setBoardId(preset.board_id);
    }
    let nextEnabled: string[] = [];
    for (const fid of preset.features) {
      const feat = featureById(liveCatalog, fid);
      if (feat && featureCompatibilityError(targetBoard, feat) === null) {
        nextEnabled = enableFeature(liveCatalog, nextEnabled, fid);
      }
    }
    setEnabledFeatures(filterCompatibleFeatures(liveCatalog, targetBoard, nextEnabled));

    const nextPins: Record<string, number> = {};
    const nextConfig: Record<string, string> = {};
    for (const [key, val] of Object.entries(preset.default_config ?? {})) {
      if (ALL_PIN_KEYS.has(key) && typeof val === "number") {
        nextPins[key] = val;
      } else {
        nextConfig[key] = String(val);
      }
    }
    setPins(nextPins);
    setConfig((prev) => ({ ...prev, ...nextConfig }));
    setRequestedFunctions([preset.name]);
    setActivePresetId(preset.id);
    resetRunOutput();
  }

  function handleChangePin(key: string, pin: number) {
    setPins({ ...resolvedPins, [key]: pin });
    resetRunOutput();
  }

  function handleChangeConfig(key: string, value: string) {
    setConfig((prev) => ({ ...prev, [key]: value }));
    resetRunOutput();
  }

  function buildOutboundConfig(
    targetFeatures: readonly string[] = enabledFeatures,
    targetPins: Readonly<Record<string, number>> = resolvedPins,
  ): Record<string, string | number | boolean> {
    const NUMERIC_FIELDS = new Set([
      "mqtt_port",
      "webhook_interval_ms",
      "ws_port",
      "esp_now_channel",
      "oled_refresh_ms",
      "ultrasonic_max_cm",
      "servo_min_us",
      "servo_max_us",
      "servo_default_deg",
      "neopixel_count",
      "neopixel_brightness",
      "ota_port",
      "deep_sleep_seconds",
      "sd_log_interval_ms",
      "m5_refresh_ms",
      "net_scan_interval_ms",
      "net_scan_ble_ms",
      "espnow_mesh_channel",
      "espnow_mesh_interval_ms",
      "lora_freq_mhz",
      "lora_interval_ms",
      "web_portal_port",
    ]);
    const outboundConfig: Record<string, string | number | boolean> = {};
    for (const fid of targetFeatures) {
      const feat = featureById(liveCatalog, fid);
      if (!feat) continue;
      for (const k of [
        ...(feat.config_fields ?? []),
        ...(feat.optional_config_fields ?? []),
      ]) {
        if (k in targetPins) {
          outboundConfig[k] = targetPins[k];
        } else if (config[k] !== undefined && config[k] !== "") {
          const raw = config[k].trim();
          if (raw === "") continue;
          if ((isPinConfigKey(k) || NUMERIC_FIELDS.has(k)) && /^-?\d+(?:\.\d+)?$/.test(raw)) {
            outboundConfig[k] = k === "lora_freq_mhz" ? Number(raw) : parseInt(raw, 10);
          } else {
            outboundConfig[k] = raw;
          }
        }
      }
    }
    for (const [pk, pv] of Object.entries(targetPins)) {
      if (!(pk in outboundConfig)) outboundConfig[pk] = pv;
    }
    for (const extraKey of ["wifi_ssid", "wifi_pass"] as const) {
      const raw = config[extraKey]?.trim();
      if (raw && !(extraKey in outboundConfig)) {
        outboundConfig[extraKey] = raw;
      }
    }
    return outboundConfig;
  }

  async function executeStreamPipeline(
    initialUartLine: string,
    initialSummary: string,
    startStream: (
      callbacks: StreamCallbacks,
      signal: AbortSignal,
    ) => Promise<DiscoverMergeResult>,
  ) {
    if (!board || building) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setBuilding(true);
    setErrorMessage(null);
    setSaveModuleError(null);
    setResult(null);
    setReferences([]);
    setLiveForgeInfo(null);
    setUartLines([initialUartLine]);
    setStages(
      INITIAL_5_STAGES.map((st, idx) =>
        idx === 0
          ? {
              ...st,
              status: "running",
              summary: initialSummary,
            }
          : { ...st, status: "pending", log: [] },
      ),
    );

    const callbacks: StreamCallbacks = {
      onStage(incoming) {
        setStages((prev) =>
          prev.map((st) => {
            const match =
              st.id === incoming.id ||
              (typeof incoming.stage === "number" &&
                st.stage === incoming.stage);
            return match
              ? {
                  ...st,
                  ...incoming,
                  log: Array.isArray(incoming.log) ? incoming.log : st.log,
                }
              : st;
          }),
        );
      },
      onDiscovery(refs) {
        setReferences(refs);
      },
      onSynthesis(synthData) {
        if (synthData.features.length > 0) {
          setEnabledFeatures(synthData.features);
        }
      },
      onForgeModule(info) {
        setLiveForgeInfo(info);
        setUartLines((prev) => [
          ...prev,
          `[forge] Generated src/modules/${info.filename} (ref: ${info.github_url || "cached"})`,
        ]);
      },
      onForgeHeal(ev) {
        setUartLines((prev) => [
          ...prev,
          `[self-heal #${ev.attempt}] ${ev.slug}: ${ev.note}`,
        ]);
      },
      onUartLine(line) {
        setUartLines((prev) => [...prev, line]);
      },
    };

    try {
      const finalRes = await startStream(callbacks, controller.signal);
      setResult(finalRes);
      if (finalRes.stages?.length) {
        setStages(finalRes.stages);
      }
      if (finalRes.references?.length) {
        setReferences(finalRes.references);
      }
      if (finalRes.forged_module) {
        setLiveForgeInfo({
          slug: finalRes.forged_module.slug,
          filename: finalRes.forged_module.filename,
          github_url: finalRes.forged_module.github_url,
          lib_deps: finalRes.forged_module.lib_deps,
        });
      }
      if (finalRes.uart_log) {
        setUartLines(finalRes.uart_log.split(/\r?\n/).filter(Boolean));
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setErrorMessage("Pipeline cancelled.");
        setStages((prev) =>
          prev.map((st) =>
            st.status === "running"
              ? { ...st, status: "warning", summary: "Cancelled by user" }
              : st,
          ),
        );
      } else {
        const msg =
          err instanceof TypeError
            ? "Build server unreachable at http://localhost:8000. Start backend uvicorn compiler:app."
            : (err as Error).message || "Pipeline failed";
        setErrorMessage(msg);
        setStages((prev) =>
          prev.map((st) =>
            st.status === "running"
              ? { ...st, status: "error", summary: msg || "Failed" }
              : st,
          ),
        );
      }
    } finally {
      setBuilding(false);
    }
  }

  async function runPipeline(forgeOnly: boolean) {
    if (!board || building) return;
    const outboundConfig = buildOutboundConfig();
    const promptFn = requestedFunctions[0] || customRulePrompt || "custom serial utility";
    await executeStreamPipeline(
      forgeOnly
        ? "[forge] Starting GitHub-assisted AI Module Forge -> Self-Healing Compile -> QEMU..."
        : "[studio] Starting 5-stage AI M5Burner/GitHub Discovery -> Merge -> Compile -> QEMU...",
      "Connecting to backend AI & M5Burner/GitHub pipeline...",
      (callbacks, signal) =>
        forgeOnly
          ? streamAiForgeModule(
              {
                board_id: board.board_id,
                requested_function: promptFn,
                features: [...enabledFeatures],
                config: outboundConfig,
                ...(customRulePrompt.trim()
                  ? { custom_rule_prompt: customRulePrompt.trim() }
                  : {}),
              },
              ai.settings,
              callbacks,
              signal,
            )
          : streamAiDiscoverAndMerge(
              {
                board_id: board.board_id,
                requested_functions: [...requestedFunctions],
                features: [...enabledFeatures],
                config: outboundConfig,
                ...(customRulePrompt.trim()
                  ? { custom_rule_prompt: customRulePrompt.trim() }
                  : {}),
              },
              ai.settings,
              callbacks,
              signal,
            ),
    );
  }

  async function runMergeSplitFunctions(
    picked: SplitFunctionItem[],
    splitterPins: Record<string, number>,
    catalogFeatures: string[],
  ) {
    if (!board || building || picked.length === 0) return;
    setEnabledFeatures(catalogFeatures);
    setPins(splitterPins);
    const outboundConfig = buildOutboundConfig(catalogFeatures, splitterPins);
    await executeStreamPipeline(
      `[splitter] Merging ${picked.length} cherry-picked function(s) across ${new Set(picked.map((f) => f.source_firmware_name)).size} firmware(s)...`,
      "Resolving cross-firmware parent repos & GitHub contexts...",
      (callbacks, signal) =>
        streamMergeSelectedFunctions(
          {
            board_id: board.board_id,
            selected_functions: picked,
            features: [...catalogFeatures],
            config: outboundConfig,
            ...(customRulePrompt.trim()
              ? { custom_rule_prompt: customRulePrompt.trim() }
              : {}),
          },
          ai.settings,
          callbacks,
          signal,
        ),
    );
  }

  async function handleSaveCustomModule(mod: ForgedModuleMeta) {
    if (savingModule) return;
    setSavingModule(true);
    setSaveModuleError(null);
    try {
      const saved = await saveCustomModule({
        slug: mod.slug,
        name: mod.name,
        category: "System",
        flag: mod.flag,
        description: mod.description,
        github_url: mod.github_url,
        lib_deps: mod.lib_deps ?? [],
        code: mod.code,
      });
      setSavedFeatureIds((prev) => [...new Set([...prev, saved.feature_id])]);
      setLiveCatalog((prev) => {
        const filtered = prev.features.filter((f) => f.id !== saved.feature_id);
        return {
          ...prev,
          features: [
            ...filtered,
            {
              id: saved.feature_id,
              name: mod.name,
              category: "System",
              flag: saved.flag,
              module: `modules/${mod.filename}`,
              lib_deps: mod.lib_deps,
              config_fields: [],
              description: mod.description,
              forged: true,
              source_repo: mod.github_url,
            },
          ],
        };
      });
    } catch (err) {
      setSaveModuleError((err as Error).message || "Failed to save module to catalog");
    } finally {
      setSavingModule(false);
    }
  }

  function handleCancelBuild() {
    abortRef.current?.abort();
  }

  return (
    <div className="min-h-screen flex flex-col bg-dark-background text-dark-on-background">
      <StitchHeader
        boards={liveCatalog.boards}
        boardId={boardId}
        onSelectBoard={handleSelectBoard}
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        aiSettings={ai.settings}
        onOpenAiSettings={() => setAiOpen(true)}
        building={building}
        readyToFlash={Boolean(result)}
        splitSelectedCount={pickedSplitFunctions.length}
      />

      {activeTab === "catalog" ? (
        <ComponentCatalog
          board={board}
          features={liveCatalog.features}
          enabledFeatures={enabledFeatures}
          requestedFunctions={requestedFunctions}
          onToggleFeature={handleToggleFeature}
          onAddFunctions={handleAddFunctions}
          onOpenMixer={() => setActiveTab("studio")}
        />
      ) : activeTab === "splitter" ? (
        <M5BurnerSplitter
          catalog={liveCatalog}
          board={board}
          aiSettings={ai.settings}
          selectedFirmwares={selectedSplitFirmwares}
          onChangeSelectedFirmwares={setSelectedSplitFirmwares}
          pickedFunctions={pickedSplitFunctions}
          onChangePickedFunctions={setPickedSplitFunctions}
          pins={pins}
          config={config}
          customRulePrompt={customRulePrompt}
          stages={stages}
          uartLines={uartLines}
          building={building}
          errorMessage={errorMessage}
          result={result}
          onChangePin={(key, pin) => {
            setPins((prev) => ({ ...prev, [key]: pin }));
            resetRunOutput();
          }}
          onChangeConfig={handleChangeConfig}
          onChangeCustomRulePrompt={setCustomRulePrompt}
          onMergeAndSimulate={runMergeSplitFunctions}
          onCancelBuild={handleCancelBuild}
          onOpenSimulator={() => setActiveTab("simulator")}
          onOpenFlasher={() => setActiveTab("flasher")}
        />
      ) : activeTab === "simulator" ? (
        <QEMUSimulator
          board={board}
          enabledFeatures={enabledFeatures}
          stages={stages}
          references={references}
          uartLines={uartLines}
          building={building}
          result={result}
          savingModule={savingModule}
          savedFeatureIds={savedFeatureIds}
          saveModuleError={saveModuleError}
          onSaveCustomModule={handleSaveCustomModule}
          onClearUart={() => setUartLines([])}
          onOpenFlasher={() => setActiveTab("flasher")}
          onOpenMixer={() => setActiveTab("studio")}
        />
      ) : activeTab === "flasher" ? (
        <WebUSBFlasher
          board={board}
          result={result}
          building={building}
          onOpenMixer={() => setActiveTab("studio")}
        />
      ) : (
        <ESPFirmwareStudio
          catalog={liveCatalog}
          board={board}
          enabledFeatures={enabledFeatures}
          requestedFunctions={requestedFunctions}
          resolvedPins={resolvedPins}
          config={config}
          customRulePrompt={customRulePrompt}
          activePresetId={activePresetId}
          stages={stages}
          references={references}
          liveForgeInfo={liveForgeInfo}
          uartLines={uartLines}
          building={building}
          errorMessage={errorMessage}
          result={result}
          onApplyPreset={handleApplyPreset}
          onToggleFeature={handleToggleFeature}
          onChangeRequestedFunctions={setRequestedFunctions}
          onChangePin={handleChangePin}
          onChangeConfig={handleChangeConfig}
          onChangeCustomRulePrompt={setCustomRulePrompt}
          onBuildAndSimulate={() => runPipeline(false)}
          onForgeCustomModule={() => runPipeline(true)}
          onCancelBuild={handleCancelBuild}
          onOpenSimulator={() => setActiveTab("simulator")}
          onOpenFlasher={() => setActiveTab("flasher")}
        />
      )}

      <AIProviderSettings
        open={aiOpen}
        onClose={() => setAiOpen(false)}
        settings={ai.settings}
        onSave={ai.save}
        onClear={ai.clear}
      />
    </div>
  );
}
