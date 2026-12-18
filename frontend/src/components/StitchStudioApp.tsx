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
  resolvePresetPins,
} from "@/lib/pins";
import {
  INITIAL_5_STAGES,
  cancelBuildJob,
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
  const [pins, setPins] = useState<Record<string, number | null>>({});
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
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [result, setResult] = useState<DiscoverMergeResult | null>(null);
  const [savingModule, setSavingModule] = useState(false);
  const [savedFeatureIds, setSavedFeatureIds] = useState<string[]>([]);
  const [saveModuleError, setSaveModuleError] = useState<string | null>(null);
  const [selectedSplitFirmwares, setSelectedSplitFirmwares] = useState<M5BurnerItem[]>([]);
  const [pickedSplitFunctions, setPickedSplitFunctions] = useState<SplitFunctionItem[]>([]);

  const abortRef = useRef<AbortController | null>(null);
  const activeJobIdRef = useRef<string | null>(null);
  const seenStageLogCountRef = useRef<Record<string, number>>({});
  const boardIdRef = useRef(boardId);
  useEffect(() => {
    boardIdRef.current = boardId;
  }, [boardId]);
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
          const nextBoard = fresh.boards[boardIdRef.current] ?? null;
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

  const numericPins = useMemo(() => {
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(pins)) {
      if (typeof v === "number") out[k] = v;
    }
    return out;
  }, [pins]);

  const resolvedPins = useMemo(
    () => (board ? assignPins(liveCatalog, board, enabledFeatures, numericPins) : {}),
    [liveCatalog, board, enabledFeatures, numericPins],
  );

  const autoPinKeys = useMemo(() => {
    const autoSet = new Set<string>();
    for (const key of Object.keys(resolvedPins)) {
      if (pins[key] === null || (key === "ir_tx_pin" && pins[key] === undefined)) {
        autoSet.add(key);
      }
    }
    return autoSet;
  }, [resolvedPins, pins]);

  function resetRunOutput() {
    if (building) return;
    setResult(null);
    setLiveForgeInfo(null);
    setErrorMessage(null);
    setSaveModuleError(null);
    setStages(INITIAL_5_STAGES);
  }

  function handleSelectBoard(nextBoardId: string) {
    if (building) return;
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
    if (building) return;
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
    if (building) return;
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
    if (building) return;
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

    const presetPins: Record<string, number> = {};
    const nextConfig: Record<string, string> = {};
    for (const [key, val] of Object.entries(preset.default_config ?? {})) {
      if (ALL_PIN_KEYS.has(key) && typeof val === "number") {
        presetPins[key] = val;
      } else {
        nextConfig[key] = String(val);
      }
    }
    // A preset is a generic recipe: let the target board's built_in_pins win and
    // drop any default that would land on a UART0 / strapping / flash pin.
    setPins(resolvePresetPins(liveCatalog, targetBoard, presetPins));
    setConfig((prev) => ({ ...prev, ...nextConfig }));
    setRequestedFunctions([preset.name]);
    setActivePresetId(preset.id);
    resetRunOutput();
  }

  function handleChangePin(key: string, pin: number | null) {
    if (building) return;
    setPins((prev) => {
      if (pin === null) {
        return { ...prev, [key]: null };
      }
      const next: Record<string, number | null> = { ...resolvedPins, ...prev, [key]: pin };
      if (prev.ir_tx_pin === undefined && key !== "ir_tx_pin") {
        delete next.ir_tx_pin;
      }
      return next;
    });
    resetRunOutput();
  }

  function handleChangeConfig(key: string, value: string) {
    if (building) return;
    setConfig((prev) => ({ ...prev, [key]: value }));
    resetRunOutput();
  }

  function handleChangeRequestedFunctions(next: string[]) {
    if (building) return;
    setRequestedFunctions(next);
    resetRunOutput();
  }

  function handleChangeCustomRulePrompt(value: string) {
    if (building) return;
    setCustomRulePrompt(value);
  }

  function buildOutboundConfig(
    targetFeatures: readonly string[] = enabledFeatures,
    targetPins: Readonly<Record<string, number>> = resolvedPins,
    pinOverrides: Readonly<Record<string, number | null>> = pins,
  ): Record<string, string | number | boolean | null> {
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
    const BOOLEAN_FIELDS = new Set(["relay_active_low", "relay_default_on"]);
    const outboundConfig: Record<string, string | number | boolean | null> = {};
    for (const fid of targetFeatures) {
      const feat = featureById(liveCatalog, fid);
      if (!feat) continue;
      for (const k of [
        ...(feat.config_fields ?? []),
        ...(feat.optional_config_fields ?? []),
      ]) {
        if (isPinConfigKey(k) || k in targetPins) {
          const override = pinOverrides[k];
          if (override === null || (k === "ir_tx_pin" && override === undefined)) {
            outboundConfig[k] = null;
          } else if (typeof override === "number") {
            outboundConfig[k] = override;
          } else if (k in targetPins) {
            outboundConfig[k] = targetPins[k];
          }
          continue;
        }

        const metaDefault =
          feat.config_field_meta?.[k]?.default ?? feat.config_defaults?.[k];

        if (config[k] !== undefined) {
          const raw = config[k].trim();
          if (raw === "") continue;
          if (BOOLEAN_FIELDS.has(k) && (raw === "true" || raw === "false")) {
            outboundConfig[k] = raw === "true";
          } else if (NUMERIC_FIELDS.has(k) && /^-?\d+(?:\.\d+)?$/.test(raw)) {
            outboundConfig[k] = k === "lora_freq_mhz" ? Number(raw) : parseInt(raw, 10);
          } else {
            outboundConfig[k] = raw;
          }
        } else if (metaDefault !== undefined && metaDefault !== null) {
          // Skip lora_freq_mhz default so lora_band drives frequency cleanly.
          if (
            k === "lora_freq_mhz" &&
            (feat.optional_config_fields ?? []).includes("lora_band")
          ) {
            continue;
          }
          outboundConfig[k] = metaDefault;
        }
      }
    }
    for (const [pk, pv] of Object.entries(targetPins)) {
      if (!(pk in outboundConfig)) {
        const override = pinOverrides[pk];
        outboundConfig[pk] =
          override === null || (pk === "ir_tx_pin" && override === undefined)
            ? null
            : pv;
      }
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
    activeJobIdRef.current = null;
    seenStageLogCountRef.current = {};

    setBuilding(true);
    setActiveJobId(null);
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

    const appendUniqueUartLines = (lines: string[]) => {
      const clean = lines.map((l) => l.replace(/\r$/, "")).filter((l) => l.trim().length > 0);
      if (!clean.length) return;
      setUartLines((prev) => {
        const recent = new Set(prev.slice(-40));
        const additions = clean.filter((ln) => !recent.has(ln));
        return additions.length ? [...prev, ...additions] : prev;
      });
    };

    const callbacks: StreamCallbacks = {
      onJobId(jobId) {
        activeJobIdRef.current = jobId;
        setActiveJobId(jobId);
      },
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

        const stageKey = incoming.id || String(incoming.stage ?? "");
        const logs = Array.isArray(incoming.log) ? incoming.log : [];
        const prevCount = seenStageLogCountRef.current[stageKey] ?? 0;
        if (logs.length > prevCount) {
          const fresh = logs.slice(prevCount).map((ln) => {
            const t = String(ln).trim();
            if (!t) return "";
            if (t.startsWith("[") || t.startsWith("uart|")) return t;
            const prefix =
              incoming.id === "compile"
                ? "[pio]"
                : `[stage ${incoming.stage ?? incoming.id}]`;
            return `${prefix} ${t}`;
          });
          seenStageLogCountRef.current[stageKey] = logs.length;
          appendUniqueUartLines(fresh);
        }
        if (incoming.status === "error" && incoming.summary) {
          appendUniqueUartLines([
            `[stage ${incoming.stage ?? incoming.id} error] ${incoming.summary}`,
          ]);
        }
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
        appendUniqueUartLines([
          `[forge] Generated src/modules/${info.filename} (ref: ${info.github_url || "cached"})`,
        ]);
      },
      onForgeHeal(ev) {
        appendUniqueUartLines([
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
      if (finalRes.job_id) {
        activeJobIdRef.current = finalRes.job_id;
        setActiveJobId(finalRes.job_id);
      }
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
        appendUniqueUartLines(finalRes.uart_log.split(/\r?\n/));
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setErrorMessage("Pipeline cancelled.");
        appendUniqueUartLines(["[studio] Build cancelled by user."]);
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
        appendUniqueUartLines(
          msg
            .split(/\r?\n/)
            .map((ln) => ln.trim())
            .filter(Boolean)
            .map((ln) => `[error] ${ln}`),
        );
        setStages((prev) =>
          prev.map((st) => {
            if (st.status === "running") {
              return { ...st, status: "error", summary: msg || "Failed" };
            }
            if (st.status === "error" && st.id === "merge" && msg.length > st.summary.length) {
              return { ...st, summary: msg };
            }
            return st;
          }),
        );
      }
    } finally {
      activeJobIdRef.current = null;
      setActiveJobId(null);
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
    setPins((prev) => {
      const merged: Record<string, number | null> = { ...splitterPins };
      if (prev.ir_tx_pin === null) {
        merged.ir_tx_pin = null;
      } else if (prev.ir_tx_pin === undefined) {
        delete merged.ir_tx_pin;
      }
      return merged;
    });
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
    const jid = activeJobIdRef.current ?? activeJobId;
    abortRef.current?.abort();
    if (jid) {
      void cancelBuildJob(jid);
    }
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
          building={building}
          onToggleFeature={handleToggleFeature}
          onAddFunctions={handleAddFunctions}
          onCancelBuild={handleCancelBuild}
          onOpenMixer={() => setActiveTab("studio")}
        />
      ) : activeTab === "splitter" ? (
        <M5BurnerSplitter
          catalog={liveCatalog}
          board={board}
          aiSettings={ai.settings}
          selectedFirmwares={selectedSplitFirmwares}
          onChangeSelectedFirmwares={(next) => {
            if (!building) setSelectedSplitFirmwares(next);
          }}
          pickedFunctions={pickedSplitFunctions}
          onChangePickedFunctions={(next) => {
            if (!building) setPickedSplitFunctions(next);
          }}
          pins={pins}
          config={config}
          customRulePrompt={customRulePrompt}
          stages={stages}
          uartLines={uartLines}
          building={building}
          errorMessage={errorMessage}
          result={result}
          onChangePin={handleChangePin}
          onChangeConfig={handleChangeConfig}
          onChangeCustomRulePrompt={handleChangeCustomRulePrompt}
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
          onCancelBuild={handleCancelBuild}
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
          autoPinKeys={autoPinKeys}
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
          onChangeRequestedFunctions={handleChangeRequestedFunctions}
          onChangePin={handleChangePin}
          onChangeConfig={handleChangeConfig}
          onChangeCustomRulePrompt={handleChangeCustomRulePrompt}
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
