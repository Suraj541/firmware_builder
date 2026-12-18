"use client";

import { useMemo, useState } from "react";
import { detectPinConflicts } from "@/lib/conflicts";
import {
  ALL_PIN_KEYS,
  canSharePin,
  featureById,
  featureCompatibilityError,
  featureForPinKey,
  isPinConfigKey,
  pinBlockReason,
  pinOptions,
  requiredBy,
} from "@/lib/pins";
import { resolvePartition } from "@/lib/pipeline";
import type {
  BackendStage,
  DiscoverMergeResult,
  ForgeLiveInfo,
  M5BurnerItem,
} from "@/lib/studioApi";
import { API_ORIGIN } from "@/lib/useBuild";
import { CONFIG_FIELDS, validateValue } from "@/lib/validate";
import type { Board, Catalog, Feature, PresetRecipe } from "@/types/catalog";

const CUSTOM_FORGE_PILLS = [
  "JS Interpreter (mQuickJS / Elk)",
  "Bus Pirate Protocol CLI",
  "Sub-GHz CC1101 Analyzer",
  "Native USB HID DuckyScript",
  "Wi-Fi PCAP / Probe Monitor",
  "BLE GATT Enumerator",
] as const;

const QUICK_FUNCTIONS = [
  "IR remote",
  "Wi-Fi AP scanner",
  "BLE beacon",
  "MQTT telemetry",
  "M5Unified display",
  "ESP-NOW mesh",
  "LoRa 915MHz radio",
  "Web file portal",
  "Relay switch",
  "DHT22 temp sensor",
  "SSD1306 OLED",
  "NeoPixel LED",
] as const;

const STUDIO_CATEGORIES = [
  "All",
  "Connectivity",
  "Sensors",
  "Displays & UI",
  "Actuators",
  "System",
] as const;

const FEATURE_EST_BYTES: Record<string, number> = {
  wifi: 68000,
  mqtt: 45000,
  dht22: 18000,
  bme280: 24000,
  mpu6050: 22000,
  ultrasonic: 14000,
  relay: 12000,
  servo: 19000,
  neopixel: 16000,
  oled: 52000,
  tft: 64000,
  ota: 42000,
  deep_sleep: 10000,
  sd_logger: 36000,
  m5_unified: 98000,
  net_scanner: 74000,
  ir_remote: 56000,
  espnow_mesh: 34000,
  lora_radio: 48000,
  web_portal: 84000,
  usb_hid: 18000,
};

interface OptionalFieldMeta {
  featureId: string;
  key: string;
  label: string;
  placeholder: string;
}

const OPTIONAL_HIGHLIGHTS: OptionalFieldMeta[] = [
  {
    featureId: "lora_radio",
    key: "lora_chip",
    label: "LoRa Radio IC",
    placeholder: "sx1262 or sx1276",
  },
  {
    featureId: "lora_radio",
    key: "lora_band",
    label: "LoRa Band (MHz)",
    placeholder: "915",
  },
  {
    featureId: "captive_portal",
    key: "portal_ssid",
    label: "Captive Portal SSID",
    placeholder: "ESP-Studio-Portal",
  },
  {
    featureId: "websocket",
    key: "ws_port",
    label: "WebSocket Port",
    placeholder: "80",
  },
  {
    featureId: "web_portal",
    key: "web_portal_ap_ssid",
    label: "Portal AP SSID",
    placeholder: "ESP-Studio-Portal",
  },
];

export interface ESPFirmwareStudioProps {
  catalog: Catalog;
  board: Board | null;
  enabledFeatures: readonly string[];
  requestedFunctions: readonly string[];
  resolvedPins: Readonly<Record<string, number>>;
  config: Readonly<Record<string, string>>;
  customRulePrompt: string;
  activePresetId: string | null;
  stages: readonly BackendStage[];
  references: readonly M5BurnerItem[];
  liveForgeInfo: ForgeLiveInfo | null;
  uartLines: readonly string[];
  building: boolean;
  errorMessage: string | null;
  result: DiscoverMergeResult | null;
  onApplyPreset: (preset: PresetRecipe) => void;
  onToggleFeature: (featureId: string, next: boolean) => void;
  onChangeRequestedFunctions: (next: string[]) => void;
  onChangePin: (key: string, pin: number) => void;
  onChangeConfig: (key: string, value: string) => void;
  onChangeCustomRulePrompt: (value: string) => void;
  onBuildAndSimulate: () => void;
  onForgeCustomModule: () => void;
  onCancelBuild: () => void;
  onOpenSimulator: () => void;
  onOpenFlasher: () => void;
}

export function ESPFirmwareStudio({
  catalog,
  board,
  enabledFeatures,
  requestedFunctions,
  resolvedPins,
  config,
  customRulePrompt,
  activePresetId,
  stages,
  references,
  liveForgeInfo,
  uartLines,
  building,
  errorMessage,
  result,
  onApplyPreset,
  onToggleFeature,
  onChangeRequestedFunctions,
  onChangePin,
  onChangeConfig,
  onChangeCustomRulePrompt,
  onBuildAndSimulate,
  onForgeCustomModule,
  onCancelBuild,
  onOpenSimulator,
  onOpenFlasher,
}: ESPFirmwareStudioProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCat, setSelectedCat] = useState<string>("All");
  const [fnInput, setFnInput] = useState("");
  const [terminalOpen, setTerminalOpen] = useState(true);

  const conflicts = useMemo(
    () => (board ? detectPinConflicts(catalog, board, enabledFeatures, resolvedPins) : []),
    [catalog, board, enabledFeatures, resolvedPins],
  );

  const requiredConfigKeys = useMemo(() => {
    const keys: string[] = [];
    for (const fid of enabledFeatures) {
      const feat = featureById(catalog, fid);
      if (!feat) continue;
      for (const key of feat.config_fields ?? []) {
        if (ALL_PIN_KEYS.has(key) || isPinConfigKey(key)) continue;
        const meta = feat.config_field_meta?.[key];
        const hasDefault =
          (meta && meta.default !== undefined && meta.default !== null) ||
          feat.config_defaults?.[key] !== undefined;
        if (meta?.required === false || hasDefault) continue;
        if (!keys.includes(key)) keys.push(key);
      }
    }
    return keys;
  }, [catalog, enabledFeatures]);

  const missingRequiredKeys = useMemo(
    () =>
      requiredConfigKeys.filter((key) => {
        const val = config[key] ?? "";
        return val === "" || validateValue(key, val) !== null;
      }),
    [requiredConfigKeys, config],
  );

  const partition = useMemo(
    () => resolvePartition(catalog, enabledFeatures),
    [catalog, enabledFeatures],
  );

  const enabledPinKeys = useMemo(
    () => Object.keys(resolvedPins),
    [resolvedPins],
  );

  const filteredFeatures = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return catalog.features.filter((feat) => {
      const catOk = selectedCat === "All" || feat.category === selectedCat;
      const qOk =
        !q ||
        feat.name.toLowerCase().includes(q) ||
        feat.id.toLowerCase().includes(q) ||
        (feat.description ?? "").toLowerCase().includes(q);
      return catOk && qOk;
    });
  }, [catalog.features, selectedCat, searchQuery]);

  // Estimate firmware footprint dynamically cleanly inside board flash / app slot.
  const estBytes = useMemo(() => {
    const baseBytes = board?.chip_family === "ESP8266" ? 310000 : 620000;
    const modSum = enabledFeatures.reduce(
      (sum, id) => sum + (FEATURE_EST_BYTES[id] ?? 24000),
      0,
    );
    return result?.size_bytes ?? baseBytes + modSum;
  }, [board?.chip_family, enabledFeatures, result?.size_bytes]);

  const flashCapBytes = (board?.flash_size_mb ?? 4) * 1024 * 1024;
  const estPct = Math.min(100, Math.max(4, (estBytes / flashCapBytes) * 100));

  const nothingRequested =
    enabledFeatures.length === 0 && requestedFunctions.length === 0;
  const blockedReason = !board
    ? "Select a target board."
    : nothingRequested
      ? "Pick at least one function, preset recipe, or C++ driver."
      : conflicts.length > 0
        ? `Resolve ${conflicts.length} GPIO conflict(s) before compiling.`
        : missingRequiredKeys.length > 0
          ? `Complete required config: ${missingRequiredKeys.join(", ")}`
          : null;

  // Build interactive left/right board pin header strips (up to 14 GPIOs per side).
  const { leftPins, rightPins, assignedPinMap, conflictPins } = useMemo(() => {
    const map = new Map<number, string>();
    for (const [key, pin] of Object.entries(resolvedPins)) {
      const owner = featureForPinKey(catalog, key);
      const label = owner?.name ?? key;
      if (map.has(pin)) {
        map.set(
          pin,
          key.endsWith("_sda") || key.endsWith("_scl") ? "I2C" : label,
        );
      } else {
        map.set(pin, label);
      }
    }
    const conf = new Set(conflicts.map((c) => c.pin));
    const all = board
      ? [
          ...new Set([
            ...board.safe_gpio,
            ...board.input_only_gpio,
            ...board.blocked_strapping_gpio,
          ]),
        ].sort((a, b) => a - b)
      : [];
    const half = Math.ceil(Math.min(all.length, 28) / 2);
    return {
      leftPins: all.slice(0, half),
      rightPins: all.slice(half, half * 2),
      assignedPinMap: map,
      conflictPins: conf,
    };
  }, [board, catalog, resolvedPins, conflicts]);

  function addCustomFunctionsFromInput() {
    const parsed = fnInput
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (!parsed.length) return;
    const next = [...new Set([...requestedFunctions, ...parsed])];
    onChangeRequestedFunctions(next);
    setFnInput("");
  }

  function toggleQuickFunction(fnLabel: string) {
    if (requestedFunctions.includes(fnLabel)) {
      onChangeRequestedFunctions(requestedFunctions.filter((x) => x !== fnLabel));
    } else {
      onChangeRequestedFunctions([...requestedFunctions, fnLabel]);
    }
  }

  const visibleUart =
    uartLines.length > 0
      ? uartLines.join("\n")
      : result?.uart_log ||
        "[studio] Ready. Select functions or a preset recipe, then run AI Discover, Merge & QEMU Verify.";

  const activeOptionalFields = OPTIONAL_HIGHLIGHTS.filter((item) =>
    enabledFeatures.includes(item.featureId),
  );

  return (
    <div className="flex-1 max-w-7xl w-full mx-auto p-gutter-lg flex flex-col gap-gutter-lg">
      {/* Preset Recipes Bar (One-Click Recipes) */}
      {(catalog.presets ?? []).length > 0 ? (
        <section
          aria-label="One-Click Preset Recipes"
          className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-md flex flex-col gap-gutter-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
            <div className="flex items-center gap-gutter-sm">
              <span
                className="material-symbols-outlined text-dark-primary"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                auto_awesome
              </span>
              <h2 className="font-headline text-headline-sm text-dark-on-surface">
                One-Click Preset Recipes
              </h2>
            </div>
            <span className="font-mono text-mono-sm text-dark-on-surface-variant">
              Auto-configures board, M5Stack pins &amp; C++ modules
            </span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-gutter-sm">
            {(catalog.presets ?? []).map((preset) => {
              const active = activePresetId === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => onApplyPreset(preset)}
                  className={`text-left rounded-md p-gutter-sm border transition-colors duration-state-change flex flex-col justify-between gap-1 ${
                    active
                      ? "bg-dark-surface-container-highest border-dark-primary"
                      : "bg-dark-surface-container-lowest border-dark-outline-variant hover:border-dark-primary"
                  }`}
                >
                  <div className="flex items-start justify-between gap-1.5">
                    <span className="font-label text-label-sm text-dark-on-surface leading-snug">
                      {preset.name}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-[10px] shrink-0">
                      {preset.features.length} mods
                    </span>
                  </div>
                  <span className="font-mono text-[11px] text-dark-primary truncate">
                    {preset.board_id}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Main 3-Column Stitch Studio Workspace */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-start">
        {/* LEFT COLUMN: Functions You Need + IoT Feature Library */}
        <section
          aria-label="Functions and IoT Feature Library"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          {/* Functions You Need / Custom AI Module Forge */}
          <div className="bg-dark-surface-container-low border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
            <div className="flex items-center justify-between gap-gutter-sm">
              <div>
                <h2 className="font-headline text-headline-sm text-dark-on-surface">
                  Functions You Need / Custom AI Module Forge
                </h2>
                <p className="font-body text-body-sm text-dark-on-surface-variant">
                  Discover M5Burner + GitHub source repos &amp; self-heal custom C++ drivers
                </p>
              </div>
              <span className="px-gutter-sm py-0.5 rounded bg-dark-primary-container text-dark-on-primary-container font-mono text-mono-sm tabular-nums shrink-0">
                {requestedFunctions.length} picked
              </span>
            </div>

            <div className="flex items-center gap-gutter-xs">
              <input
                type="text"
                value={fnInput}
                onChange={(e) => setFnInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCustomFunctionsFromInput();
                  }
                }}
                placeholder="e.g. mQuickJS from Bruce, CC1101 analyzer, IR remote..."
                className="flex-1 rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-1.5 font-body text-body-sm text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              />
              <button
                type="button"
                onClick={addCustomFunctionsFromInput}
                className="px-gutter-md py-1.5 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary text-dark-primary font-label text-label-sm shrink-0"
              >
                + Add
              </button>
            </div>

            {/* Active Requested Function Pills */}
            {requestedFunctions.length > 0 ? (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {requestedFunctions.map((fn) => (
                  <span
                    key={fn}
                    className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full bg-dark-primary text-dark-on-primary font-label text-label-sm"
                  >
                    <span>{fn}</span>
                    <button
                      type="button"
                      aria-label={`Remove ${fn}`}
                      onClick={() => toggleQuickFunction(fn)}
                      className="hover:opacity-75 flex items-center"
                    >
                      <span
                        className="material-symbols-outlined"
                        style={{ fontSize: "14px" }}
                        aria-hidden="true"
                      >
                        close
                      </span>
                    </button>
                  </span>
                ))}
              </div>
            ) : null}

            {/* Custom AI Forge Quick-Fill Pills */}
            <div className="flex flex-col gap-1 pt-1 border-t border-dark-outline-variant/60">
              <span className="font-mono text-[10px] text-dark-primary uppercase">
                Custom AI Module Forge Presets (GitHub-Assisted)
              </span>
              <div className="flex flex-wrap gap-1">
                {CUSTOM_FORGE_PILLS.map((fn) => {
                  const selected = requestedFunctions.includes(fn);
                  return (
                    <button
                      key={fn}
                      type="button"
                      onClick={() => toggleQuickFunction(fn)}
                      className={`px-gutter-sm py-0.5 rounded font-mono text-[11px] border transition-colors duration-state-change ${
                        selected
                          ? "bg-dark-primary-container border-dark-primary text-dark-on-primary-container"
                          : "bg-dark-surface-container-lowest border-dark-outline/60 text-dark-primary hover:border-dark-primary"
                      }`}
                    >
                      {selected ? "✓ " : "+ "}
                      {fn}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Standard Hardware Quick Chips */}
            <div className="flex flex-wrap gap-1 pt-1 border-t border-dark-outline-variant/60">
              {QUICK_FUNCTIONS.map((fn) => {
                const selected = requestedFunctions.includes(fn);
                return (
                  <button
                    key={fn}
                    type="button"
                    onClick={() => toggleQuickFunction(fn)}
                    className={`px-gutter-sm py-0.5 rounded font-mono text-[11px] border transition-colors duration-state-change ${
                      selected
                        ? "bg-dark-secondary-container border-dark-primary text-dark-primary"
                        : "bg-dark-surface-container-lowest border-dark-outline-variant text-dark-on-surface-variant hover:text-dark-on-surface"
                    }`}
                  >
                    {selected ? "✓ " : "+ "}
                    {fn}
                  </button>
                );
              })}
            </div>

            {/* GitHub Reference Repo Indicator */}
            {(() => {
              const ghUrl =
                result?.forged_module?.github_url ||
                liveForgeInfo?.github_url ||
                references.find((r) => Boolean(r.github))?.github ||
                "";
              const forgedFile =
                result?.forged_module?.filename || liveForgeInfo?.filename || "";
              if (!ghUrl && !forgedFile) return null;
              return (
                <div className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-1.5 flex flex-col gap-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] text-dark-on-surface-variant uppercase">
                      AI Reference Repository
                    </span>
                    {forgedFile ? (
                      <span className="font-mono text-[10px] text-safe">
                        {forgedFile}
                      </span>
                    ) : null}
                  </div>
                  {ghUrl ? (
                    <a
                      href={ghUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-mono text-[11px] text-dark-primary hover:underline truncate inline-flex items-center gap-1"
                    >
                      <span>{ghUrl}</span>
                      <span
                        className="material-symbols-outlined"
                        style={{ fontSize: "13px" }}
                        aria-hidden="true"
                      >
                        open_in_new
                      </span>
                    </a>
                  ) : null}
                </div>
              );
            })()}
          </div>

          <header className="flex items-center justify-between gap-gutter-sm pt-gutter-xs border-t border-dark-outline-variant">
            <div>
              <h2 className="font-headline text-headline-sm text-dark-on-surface">
                IoT Feature Library
              </h2>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Toggle #ifdef C++ drivers &amp; protocol stacks
              </p>
            </div>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-mono-sm tabular-nums">
              {enabledFeatures.length} active
            </span>
          </header>

          {/* Search Bar */}
          <label className="flex flex-col gap-gutter-xs w-full">
            <span className="sr-only">Search IoT modules</span>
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
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search modules, sensors, IR, LoRa..."
                className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant pl-9 pr-gutter-md py-gutter-sm font-body text-body-md text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              />
            </div>
          </label>

          {/* Category Filter Pills */}
          <div
            className="flex flex-wrap items-center gap-gutter-xs"
            role="group"
            aria-label="Feature categories"
          >
            {STUDIO_CATEGORIES.map((cat) => {
              const active = selectedCat === cat;
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setSelectedCat(cat)}
                  className={`px-gutter-sm py-1 rounded-full font-label text-label-sm transition-colors duration-state-change ${
                    active
                      ? "bg-dark-primary text-dark-on-primary"
                      : "bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant hover:text-dark-on-surface"
                  }`}
                >
                  {cat}
                </button>
              );
            })}
          </div>

          {/* Scrollable Feature Cards */}
          <div className="flex flex-col gap-gutter-sm max-h-[520px] overflow-y-auto pr-1">
            {filteredFeatures.map((feat: Feature) => {
              const isEnabled = enabledFeatures.includes(feat.id);
              const dependents = requiredBy(catalog, enabledFeatures, feat.id);
              const locked = dependents.length > 0;
              const compatReason = featureCompatibilityError(board, feat);
              const switchDisabled = Boolean(compatReason) || (locked && isEnabled);
              return (
                <div
                  key={feat.id}
                  title={compatReason ?? undefined}
                  className={`rounded-md border p-gutter-sm transition-colors duration-state-change flex items-start justify-between gap-gutter-sm ${
                    compatReason
                      ? "bg-dark-surface-container-lowest border-blocked/40 opacity-70"
                      : isEnabled
                        ? "bg-dark-surface-container-high border-dark-primary/60"
                        : "bg-dark-surface-container-low border-dark-outline-variant hover:border-dark-outline"
                  }`}
                >
                  <div className="min-w-0 flex flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-label text-label-lg text-dark-on-surface">
                        {feat.name}
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest font-mono text-[10px] text-dark-primary">
                        +{Math.round((FEATURE_EST_BYTES[feat.id] ?? 24000) / 1000)} KB
                      </span>
                      {compatReason ? (
                        <span className="px-1.5 py-0.5 rounded bg-blocked-container text-on-blocked-container font-mono text-[10px]">
                          Incompatible
                        </span>
                      ) : null}
                    </div>
                    <p className="font-body text-body-sm text-dark-on-surface-variant leading-snug">
                      {feat.description ?? feat.notes ?? feat.flag}
                    </p>
                    {compatReason ? (
                      <span className="font-mono text-[11px] text-blocked">
                        {compatReason}
                      </span>
                    ) : locked ? (
                      <span className="font-mono text-[11px] text-caution">
                        Required by: {dependents.join(", ")}
                      </span>
                    ) : (feat.requires ?? []).length > 0 ? (
                      <span className="font-mono text-[11px] text-dark-on-surface-variant">
                        Auto-enables: {(feat.requires ?? []).join(", ")}
                      </span>
                    ) : null}
                  </div>

                  <button
                    type="button"
                    role="switch"
                    aria-checked={isEnabled}
                    aria-label={`Toggle ${feat.name}`}
                    disabled={switchDisabled}
                    onClick={() => onToggleFeature(feat.id, !isEnabled)}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors duration-state-change ${
                      isEnabled
                        ? "bg-dark-primary border-dark-primary"
                        : "bg-dark-surface-container-lowest border-dark-outline-variant"
                    } ${switchDisabled ? "opacity-50 cursor-not-allowed" : "cursor-pointer"}`}
                  >
                    <span
                      className={`inline-block h-4 w-4 transform rounded-full transition-transform duration-state-change ${
                        isEnabled
                          ? "translate-x-5 bg-dark-on-primary"
                          : "translate-x-1 bg-dark-on-surface-variant"
                      }`}
                    />
                  </button>
                </div>
              );
            })}
          </div>
        </section>

        {/* CENTER COLUMN: Interactive Pinout & Configurator */}
        <section
          aria-label="Interactive Pinout and Configurator"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          <header className="flex items-center justify-between gap-gutter-sm">
            <div>
              <h2 className="font-headline text-headline-sm text-dark-on-surface">
                Interactive Pinout &amp; Configurator
              </h2>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Hardware GPIO mapping &amp; NVS parameters
              </p>
            </div>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-primary font-mono text-mono-sm">
              {board?.chip_family ?? "ESP32"}
            </span>
          </header>

          {/* GPIO Safety Legend */}
          <div className="flex flex-wrap items-center gap-gutter-xs bg-dark-surface-container-lowest border border-dark-outline-variant rounded-md p-gutter-sm">
            <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded bg-safe-container text-on-safe-container">
              <span className="w-1.5 h-1.5 rounded-full bg-safe" aria-hidden="true" />
              <span className="font-label text-label-sm">
                Safe ({board?.safe_gpio.length ?? 0})
              </span>
            </span>
            <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded bg-caution-container text-on-caution-container">
              <span className="w-1.5 h-1.5 rounded-full bg-caution" aria-hidden="true" />
              <span className="font-label text-label-sm">
                Input-Only:{" "}
                {board?.input_only_gpio.length
                  ? board.input_only_gpio.join("/")
                  : "None"}
              </span>
            </span>
            <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded bg-blocked-container text-on-blocked-container">
              <span className="w-1.5 h-1.5 rounded-full bg-blocked" aria-hidden="true" />
              <span className="font-label text-label-sm">
                Strapping: {board?.blocked_strapping_gpio.join("/") ?? "0/2/12/15"}
              </span>
            </span>
          </div>

          {/* Visual ESP32 Board Diagram */}
          {board ? (
            <div className="bg-dark-surface-container-lowest border border-dark-outline-variant rounded-md p-gutter-md">
              <div className="grid grid-cols-12 gap-gutter-sm items-center">
                <div className="col-span-4 flex flex-col gap-1">
                  {leftPins.map((pin) => (
                    <BoardPinChip
                      key={pin}
                      pin={pin}
                      board={board}
                      owner={assignedPinMap.get(pin)}
                      conflict={conflictPins.has(pin)}
                      side="left"
                    />
                  ))}
                </div>

                <div className="col-span-4 flex flex-col items-center justify-between gap-gutter-md py-gutter-md px-gutter-sm rounded-md bg-dark-surface-container-high border border-dark-outline-variant min-h-[210px]">
                  <div className="w-full flex flex-col items-center gap-1 border-b border-dark-outline-variant pb-gutter-sm">
                    <span
                      className="material-symbols-outlined text-dark-primary"
                      style={{ fontSize: "20px" }}
                      aria-hidden="true"
                    >
                      wifi
                    </span>
                    <span className="font-mono text-[11px] text-dark-on-surface-variant">
                      {board.flash_size_mb ?? 4} MB FLASH
                    </span>
                  </div>
                  <div className="flex flex-col items-center text-center gap-1">
                    <span className="font-mono text-mono-md text-dark-on-surface">
                      {board.chip_family}
                    </span>
                    <span className="font-mono text-[10px] text-dark-on-surface-variant break-all">
                      {board.board_id}
                    </span>
                  </div>
                  <div className="px-2 h-5 rounded-sm bg-dark-surface-container-lowest border border-dark-outline-variant flex items-center justify-center">
                    <span className="font-mono text-[10px] text-dark-on-surface-variant">
                      {board.cdc_on_boot ? "USB-CDC" : "UART0"}
                    </span>
                  </div>
                </div>

                <div className="col-span-4 flex flex-col gap-1">
                  {rightPins.map((pin) => (
                    <BoardPinChip
                      key={pin}
                      pin={pin}
                      board={board}
                      owner={assignedPinMap.get(pin)}
                      conflict={conflictPins.has(pin)}
                      side="right"
                    />
                  ))}
                </div>
              </div>
            </div>
          ) : null}

          {/* Built-in Hardware Peripherals (for M5Stack / LilyGO / XIAO) */}
          {board?.built_in_pins ? (
            <div className="rounded-md bg-dark-surface-container-low border border-dark-outline-variant p-gutter-sm flex flex-col gap-1">
              <span className="font-label text-label-sm text-dark-primary uppercase">
                Verified Built-In Onboard Peripherals
              </span>
              <div className="flex flex-wrap gap-1.5 font-mono text-[11px] text-dark-on-surface-variant">
                {board.built_in_pins.ir_tx !== undefined ? (
                  <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
                    IR TX: GPIO{board.built_in_pins.ir_tx}
                  </span>
                ) : null}
                {board.built_in_pins.grove_i2c ? (
                  <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
                    Grove I2C: {board.built_in_pins.grove_i2c.sda}/{board.built_in_pins.grove_i2c.scl}
                  </span>
                ) : null}
                {board.built_in_pins.neopixel !== undefined ? (
                  <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
                    NeoPixel: GPIO{board.built_in_pins.neopixel}
                  </span>
                ) : null}
                {board.built_in_pins.tft?.cs !== undefined ? (
                  <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
                    TFT CS:{board.built_in_pins.tft.cs} DC:{board.built_in_pins.tft.dc}
                  </span>
                ) : null}
                {board.built_in_pins.buttons ? (
                  <span className="px-1.5 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
                    Buttons:{" "}
                    {Object.entries(board.built_in_pins.buttons)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(" ")}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}

          {/* Conflict Alert Banner */}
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
                <p key={`${c.kind}-${c.pin}-${c.keys.join(",")}`} className="font-body text-body-sm text-on-blocked-container">
                  {c.message}
                </p>
              ))}
            </div>
          ) : null}

          {/* Assigned GPIO Pin Table */}
          <div className="flex flex-col gap-gutter-xs">
            <div className="flex items-center justify-between">
              <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                Assigned Feature Pins
              </span>
              <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                Live strapping validator
              </span>
            </div>
            <div className="rounded-md border border-dark-outline-variant overflow-hidden">
              <table className="w-full text-left border-collapse">
                <thead className="bg-dark-surface-container-lowest border-b border-dark-outline-variant">
                  <tr>
                    <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                      Pin Role
                    </th>
                    <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                      GPIO
                    </th>
                    <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                      Safety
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
                        No external GPIO assignments needed (uses onboard peripherals or default buses).
                      </td>
                    </tr>
                  ) : (
                    enabledPinKeys.map((key) => {
                      const feat = featureForPinKey(catalog, key) ?? {
                        id: key,
                        name: key,
                        flag: key.toUpperCase(),
                        pin_type: key.endsWith("_sda") || key.endsWith("_scl") ? "i2c" : "digital_out",
                      };
                      const currentPin = resolvedPins[key];
                      const hasConflict = conflicts.some((c) => c.keys.includes(key));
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
                          <td className="px-gutter-sm py-1.5 font-mono text-mono-sm text-dark-on-surface">
                            {key}
                          </td>
                          <td className="px-gutter-sm py-1.5">
                            <select
                              value={currentPin}
                              onChange={(e) => onChangePin(key, Number(e.target.value))}
                              className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-2 py-1 font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:outline-none"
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
                          <td className="px-gutter-sm py-1.5">
                            {hasConflict ? (
                              <span className="px-1.5 py-0.5 rounded bg-blocked-container text-on-blocked-container font-mono text-[11px]">
                                Conflict
                              </span>
                            ) : isInputOnly ? (
                              <span className="px-1.5 py-0.5 rounded bg-caution-container text-on-caution-container font-mono text-[11px]">
                                Input-Only
                              </span>
                            ) : (
                              <span className="px-1.5 py-0.5 rounded bg-safe-container text-on-safe-container font-mono text-[11px]">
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

          {/* Network & Module Parameters */}
          {requiredConfigKeys.length > 0 || activeOptionalFields.length > 0 ? (
            <div className="flex flex-col gap-gutter-sm pt-gutter-sm border-t border-dark-outline-variant">
              <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                Module Configuration
              </span>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-sm">
                {requiredConfigKeys.map((key) => {
                  const rule = CONFIG_FIELDS[key];
                  const val = config[key] ?? "";
                  const err = val ? validateValue(key, val) : null;
                  return (
                    <label key={key} className="flex flex-col gap-gutter-xs">
                      <span className="font-label text-label-sm text-dark-on-surface-variant">
                        {rule?.label ?? key} *
                      </span>
                      <input
                        type={rule?.kind ?? "text"}
                        value={val}
                        placeholder={rule?.placeholder ?? ""}
                        autoComplete={rule?.autoComplete}
                        onChange={(e) => onChangeConfig(key, e.target.value)}
                        className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-1.5 font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
                      />
                      {err ? (
                        <span className="font-body text-[11px] text-blocked">
                          {err}
                        </span>
                      ) : null}
                    </label>
                  );
                })}

                {activeOptionalFields.map((opt) => (
                  <label key={opt.key} className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-sm text-dark-on-surface-variant">
                      {opt.label}
                    </span>
                    <input
                      type="text"
                      value={config[opt.key] ?? ""}
                      placeholder={opt.placeholder}
                      onChange={(e) => onChangeConfig(opt.key, e.target.value)}
                      className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-1.5 font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
                    />
                  </label>
                ))}
              </div>
            </div>
          ) : null}

          {/* Custom AI Behavior Rule Prompt */}
          <label className="flex flex-col gap-gutter-xs pt-gutter-xs border-t border-dark-outline-variant">
            <div className="flex items-center justify-between">
              <span className="font-label text-label-sm text-dark-on-surface-variant">
                Custom AI Behavior Rule
              </span>
              <span className="font-mono text-mono-sm text-dark-primary">
                C++ Codegen Prompt
              </span>
            </div>
            <textarea
              rows={3}
              value={customRulePrompt}
              onChange={(e) => onChangeCustomRulePrompt(e.target.value)}
              placeholder="Describe custom behavior (e.g. Sample sensors every 15s, transmit NEC IR code on Button A, or log telemetry over MQTT)..."
              className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-sm py-gutter-sm font-body text-body-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
            />
          </label>
        </section>

        {/* RIGHT COLUMN: Merged Firmware Stack, Pipeline & Artifacts */}
        <section
          aria-label="Merged Firmware Stack and QEMU Pipeline"
          className="lg:col-span-4 bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md"
        >
          {/* Merged Firmware Recipe Card */}
          <article className="bg-dark-surface-container-high border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
            <header className="flex items-start justify-between gap-gutter-sm">
              <div>
                <h2 className="font-headline text-headline-sm text-dark-on-surface">
                  Merged Firmware Recipe
                </h2>
                <p className="font-body text-body-sm text-dark-on-surface-variant">
                  {board?.chip_family ?? "ESP32"} · {partition.file}
                  {partition.otaCapable ? " (OTA)" : ""}
                </p>
              </div>
              <span className="font-mono text-mono-sm text-dark-primary tabular-nums">
                {enabledFeatures.length} modules
              </span>
            </header>

            <div className="flex flex-wrap gap-1.5">
              {enabledFeatures.map((fid) => (
                <span
                  key={fid}
                  className="px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-[11px] text-dark-on-surface"
                >
                  {featureById(catalog, fid)?.name ?? fid}
                </span>
              ))}
              {requestedFunctions.map((fn) => (
                <span
                  key={`fn-${fn}`}
                  className="px-gutter-sm py-0.5 rounded bg-dark-primary-container/60 border border-dark-primary/40 font-mono text-[11px] text-dark-primary"
                >
                  {fn}
                </span>
              ))}
              {nothingRequested ? (
                <span className="font-body text-body-sm text-dark-on-surface-variant">
                  Select modules or requested functions on the left.
                </span>
              ) : null}
            </div>

            {/* Estimated Flash Usage */}
            <div className="flex flex-col gap-1 pt-gutter-xs">
              <div className="flex items-center justify-between">
                <span className="font-label text-label-sm text-dark-on-surface-variant">
                  {result?.size_bytes ? "Compiled App Size" : "Estimated Footprint"}
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface tabular-nums">
                  {Math.round(estBytes / 1024).toLocaleString()} KB /{" "}
                  {Math.round(flashCapBytes / 1024).toLocaleString()} KB (
                  {estPct.toFixed(1)}%)
                </span>
              </div>
              <div className="w-full h-2 rounded-full bg-dark-surface-container-lowest overflow-hidden border border-dark-outline-variant">
                <div
                  className="h-full rounded-full bg-dark-primary transition-all duration-state-change"
                  style={{ width: `${estPct.toFixed(1)}%` }}
                />
              </div>
            </div>
          </article>

          {/* Primary CTA: Merge, Simulate & Build .BIN + Dedicated Forge CTA */}
          <div className="flex flex-col gap-gutter-xs">
            <div className="flex items-center gap-gutter-sm">
              <button
                type="button"
                disabled={building || Boolean(blockedReason)}
                onClick={onBuildAndSimulate}
                className="flex-1 inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary transition-colors duration-state-change ease-state-change disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <span
                  className={`material-symbols-outlined ${building ? "animate-spin" : ""}`}
                  style={{ fontSize: "18px" }}
                  aria-hidden="true"
                >
                  {building ? "progress_activity" : "build_circle"}
                </span>
                <span className="font-label text-label-lg">
                  {building
                    ? "Forging, Healing & Compiling..."
                    : "Merge, Simulate & Build .BIN"}
                </span>
              </button>
              {building ? (
                <button
                  type="button"
                  onClick={onCancelBuild}
                  className="px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high border border-dark-outline-variant text-blocked hover:border-blocked font-label text-label-sm"
                >
                  Stop
                </button>
              ) : null}
            </div>

            {requestedFunctions.length > 0 && !building ? (
              <button
                type="button"
                disabled={Boolean(blockedReason)}
                onClick={onForgeCustomModule}
                className="w-full inline-flex items-center justify-center gap-1.5 px-gutter-md py-1.5 rounded-md bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary text-dark-primary font-label text-label-sm disabled:opacity-50"
              >
                <span
                  className="material-symbols-outlined"
                  style={{ fontSize: "16px" }}
                  aria-hidden="true"
                >
                  auto_fix_high
                </span>
                <span>Forge Custom AI Module (3x Self-Healing + QEMU)</span>
              </button>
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

          {/* 5-Stage Live Pipeline Tracker */}
          <div className="bg-dark-surface-container-low border border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
            <div className="flex items-center justify-between">
              <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                5-Stage AI &amp; QEMU Pipeline
              </span>
              <button
                type="button"
                onClick={onOpenSimulator}
                className="font-mono text-mono-sm text-dark-primary hover:underline"
              >
                Full Simulator →
              </button>
            </div>
            <ol className="flex flex-col gap-gutter-xs">
              {stages.map((st, idx) => (
                <li
                  key={st.id}
                  className="flex items-start justify-between gap-gutter-sm py-1"
                >
                  <div className="flex items-start gap-gutter-sm min-w-0">
                    <StageStatusIcon status={st.status} />
                    <div className="min-w-0 flex flex-col">
                      <span className="font-body text-body-sm text-dark-on-surface truncate">
                        {st.name || `${idx + 1}. ${st.id}`}
                      </span>
                      <span
                        className={`font-mono text-[11px] ${
                          st.status === "error"
                            ? "text-blocked whitespace-pre-wrap break-words"
                            : "text-dark-on-surface-variant truncate"
                        }`}
                      >
                        {st.summary}
                      </span>
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          </div>

          {/* Collapsible Dark Terminal: QEMU Serial UART */}
          <div className="rounded-md border border-dark-outline-variant overflow-hidden bg-dark-surface-container-lowest">
            <button
              type="button"
              aria-expanded={terminalOpen}
              onClick={() => setTerminalOpen((o) => !o)}
              className="w-full flex items-center justify-between px-gutter-md py-gutter-sm bg-dark-surface-container-low border-b border-dark-outline-variant hover:bg-dark-surface-container-high transition-colors duration-state-change"
            >
              <div className="flex items-center gap-gutter-sm">
                <span
                  className="material-symbols-outlined text-dark-primary"
                  style={{ fontSize: "16px" }}
                  aria-hidden="true"
                >
                  terminal
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface">
                  QEMU Serial UART (115200 baud)
                </span>
              </div>
              <span
                className="material-symbols-outlined text-dark-on-surface-variant"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                {terminalOpen ? "expand_less" : "expand_more"}
              </span>
            </button>
            {terminalOpen ? (
              <pre className="p-gutter-md font-mono text-mono-sm text-dark-on-surface-variant overflow-x-auto max-h-44 overflow-y-auto leading-relaxed whitespace-pre-wrap">
                {visibleUart}
              </pre>
            ) : null}
          </div>

          {/* Flash & Download Action Bar */}
          <div className="flex flex-col gap-gutter-sm pt-gutter-xs">
            <button
              type="button"
              disabled={!result}
              onClick={onOpenFlasher}
              className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary transition-colors duration-state-change disabled:opacity-45 disabled:cursor-not-allowed"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                usb
              </span>
              <span className="font-label text-label-lg">
                {result ? "Flash to ESP via WebUSB" : "Compile to Enable WebUSB Flash"}
              </span>
            </button>

            {result ? (
              <div className="grid grid-cols-3 gap-1.5">
                <a
                  href={new URL(result.bin_url, API_ORIGIN).toString()}
                  download={`${result.board_id}-${result.job_id.slice(0, 8)}.bin`}
                  className="inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface text-center"
                >
                  App .BIN
                </a>
                <a
                  href={new URL(result.full_image_url, API_ORIGIN).toString()}
                  download={`${result.board_id}-${result.job_id.slice(0, 8)}-full.bin`}
                  className="inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface text-center"
                >
                  Full 4MB
                </a>
                <a
                  href={new URL(result.source_zip_url, API_ORIGIN).toString()}
                  download={`esp-firmware-${result.job_id.slice(0, 8)}.zip`}
                  className="inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary font-mono text-[11px] text-dark-on-surface text-center"
                >
                  Source .ZIP
                </a>
              </div>
            ) : null}
          </div>
        </section>
      </main>
    </div>
  );
}

function BoardPinChip({
  pin,
  board,
  owner,
  conflict,
  side,
}: {
  pin: number;
  board: Board;
  owner?: string;
  conflict: boolean;
  side: "left" | "right";
}) {
  const dummyOut: Feature = { id: "_check", name: "out", flag: "_OUT", pin_type: "digital_out" };
  const isStrapping = board.blocked_strapping_gpio.includes(pin);
  const isInputOnly = board.input_only_gpio.includes(pin);
  const reason = pinBlockReason(board, dummyOut, pin);

  let tone = "bg-dark-surface-container border-dark-outline-variant text-dark-on-surface-variant";
  if (conflict) {
    tone = "bg-blocked-container border-blocked text-on-blocked-container";
  } else if (owner) {
    tone = "bg-dark-primary-container border-dark-primary text-dark-on-primary-container";
  } else if (isStrapping) {
    tone = "bg-blocked-container/40 border-blocked/50 text-blocked";
  } else if (isInputOnly) {
    tone = "bg-caution-container/40 border-caution/50 text-caution";
  } else if (!reason) {
    tone = "bg-safe-container/25 border-safe/30 text-on-safe-container";
  }

  return (
    <div
      title={owner ? `GPIO${pin} -> ${owner}` : reason ?? `GPIO${pin} Safe`}
      className={`px-1.5 py-0.5 rounded border font-mono text-[10px] flex items-center justify-between gap-1 ${tone} ${
        side === "right" ? "flex-row-reverse" : ""
      }`}
    >
      <span className="tabular-nums">IO{pin}</span>
      {owner ? (
        <span className="truncate max-w-[44px] opacity-90">{owner.split(" ")[0]}</span>
      ) : null}
    </div>
  );
}

export function StageStatusIcon({ status }: { status: BackendStage["status"] }) {
  if (status === "success") {
    return (
      <span
        className="material-symbols-outlined text-safe shrink-0"
        style={{ fontSize: "18px" }}
        aria-hidden="true"
      >
        check_circle
      </span>
    );
  }
  if (status === "running") {
    return (
      <span
        className="material-symbols-outlined text-dark-primary animate-spin shrink-0"
        style={{ fontSize: "18px" }}
        aria-hidden="true"
      >
        progress_activity
      </span>
    );
  }
  if (status === "error") {
    return (
      <span
        className="material-symbols-outlined text-blocked shrink-0"
        style={{ fontSize: "18px" }}
        aria-hidden="true"
      >
        error
      </span>
    );
  }
  if (status === "warning" || status === "skipped") {
    return (
      <span
        className="material-symbols-outlined text-caution shrink-0"
        style={{ fontSize: "18px" }}
        aria-hidden="true"
      >
        info
      </span>
    );
  }
  return (
    <span
      className="material-symbols-outlined text-dark-outline shrink-0"
      style={{ fontSize: "18px" }}
      aria-hidden="true"
    >
      radio_button_unchecked
    </span>
  );
}
