"use client";

import { useMemo, useRef, useState } from "react";
import { AIProviderSettings } from "@/components/AIProviderSettings";
import { ComponentCatalog } from "@/components/ComponentCatalog";
import { ESPFirmwareStudio } from "@/components/ESPFirmwareStudio";
import { QEMUSimulator } from "@/components/QEMUSimulator";
import { StitchHeader } from "@/components/StitchHeader";
import type { WorkspaceTab } from "@/components/StitchHeader";
import { WebUSBFlasher } from "@/components/WebUSBFlasher";
import { ALL_PIN_KEYS, assignPins, enableFeature, featureById } from "@/lib/pins";
import {
  INITIAL_5_STAGES,
  streamAiDiscoverAndMerge,
} from "@/lib/studioApi";
import type {
  BackendStage,
  DiscoverMergeResult,
  M5BurnerItem,
} from "@/lib/studioApi";
import { useAiSettings } from "@/lib/useAiSettings";
import type { Catalog, PresetRecipe } from "@/types/catalog";

export function StitchStudioApp({ catalog }: { catalog: Catalog }) {
  const defaultBoardId = catalog.boards["m5stack-stickc-plus2"]
    ? "m5stack-stickc-plus2"
    : catalog.boards.esp32dev
      ? "esp32dev"
      : Object.keys(catalog.boards)[0] ?? "esp32dev";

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
  const [uartLines, setUartLines] = useState<string[]>([]);
  const [building, setBuilding] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [result, setResult] = useState<DiscoverMergeResult | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const ai = useAiSettings();
  const board = catalog.boards[boardId] ?? null;

  const resolvedPins = useMemo(
    () => (board ? assignPins(catalog, board, enabledFeatures, pins) : {}),
    [catalog, board, enabledFeatures, pins],
  );

  function resetRunOutput() {
    setResult(null);
    setErrorMessage(null);
    setStages(INITIAL_5_STAGES);
  }

  function handleSelectBoard(nextBoardId: string) {
    setBoardId(nextBoardId);
    setPins({});
    setActivePresetId(null);
    resetRunOutput();
  }

  function handleToggleFeature(featureId: string, next: boolean) {
    setEnabledFeatures((prev) =>
      next
        ? enableFeature(catalog, prev, featureId)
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
          if (featureById(catalog, id)) {
            next = enableFeature(catalog, next, id);
          }
        }
        return next;
      });
    }
    setActivePresetId(null);
    resetRunOutput();
    setActiveTab("studio");
  }

  function handleApplyPreset(preset: PresetRecipe) {
    if (catalog.boards[preset.board_id]) {
      setBoardId(preset.board_id);
    }
    let nextEnabled: string[] = [];
    for (const fid of preset.features) {
      if (featureById(catalog, fid)) {
        nextEnabled = enableFeature(catalog, nextEnabled, fid);
      }
    }
    setEnabledFeatures(nextEnabled);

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

  async function handleBuildAndSimulate() {
    if (!board || building) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setBuilding(true);
    setErrorMessage(null);
    setResult(null);
    setReferences([]);
    setUartLines(["[studio] Starting 5-stage AI M5Burner Discovery -> Merge -> Compile -> QEMU pipeline..."]);
    setStages(
      INITIAL_5_STAGES.map((st, idx) =>
        idx === 0
          ? {
              ...st,
              status: "running",
              summary: "Connecting to backend AI & M5Burner pipeline...",
            }
          : { ...st, status: "pending", log: [] },
      ),
    );

    const outboundConfig: Record<string, string | number | boolean> = {};
    for (const fid of enabledFeatures) {
      const feat = featureById(catalog, fid);
      if (!feat) continue;
      for (const k of feat.config_fields ?? []) {
        if (k in resolvedPins) outboundConfig[k] = resolvedPins[k];
        else if (config[k] !== undefined && config[k] !== "") {
          outboundConfig[k] = config[k];
        }
      }
      for (const k of feat.optional_config_fields ?? []) {
        if (k in resolvedPins) outboundConfig[k] = resolvedPins[k];
        else if (config[k] !== undefined && config[k] !== "") {
          const raw = config[k].trim();
          const asNum = Number(raw);
          outboundConfig[k] = /^-?\d+$/.test(raw) ? asNum : raw;
        }
      }
    }

    try {
      const finalRes = await streamAiDiscoverAndMerge(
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
        {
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
          onUartLine(line) {
            setUartLines((prev) => [...prev, line]);
          },
        },
        controller.signal,
      );

      setResult(finalRes);
      if (finalRes.stages?.length) {
        setStages(finalRes.stages);
      }
      if (finalRes.references?.length) {
        setReferences(finalRes.references);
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
              ? { ...st, status: "error", summary: msg.split("\n")[0] ?? "Failed" }
              : st,
          ),
        );
      }
    } finally {
      setBuilding(false);
    }
  }

  function handleCancelBuild() {
    abortRef.current?.abort();
  }

  return (
    <div className="min-h-screen flex flex-col bg-dark-background text-dark-on-background">
      <StitchHeader
        boards={catalog.boards}
        boardId={boardId}
        onSelectBoard={handleSelectBoard}
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        aiSettings={ai.settings}
        onOpenAiSettings={() => setAiOpen(true)}
        building={building}
        readyToFlash={Boolean(result)}
      />

      {activeTab === "catalog" ? (
        <ComponentCatalog
          board={board}
          features={catalog.features}
          enabledFeatures={enabledFeatures}
          requestedFunctions={requestedFunctions}
          onToggleFeature={handleToggleFeature}
          onAddFunctions={handleAddFunctions}
          onOpenMixer={() => setActiveTab("studio")}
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
          catalog={catalog}
          board={board}
          enabledFeatures={enabledFeatures}
          requestedFunctions={requestedFunctions}
          resolvedPins={resolvedPins}
          config={config}
          customRulePrompt={customRulePrompt}
          activePresetId={activePresetId}
          stages={stages}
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
          onBuildAndSimulate={handleBuildAndSimulate}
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
