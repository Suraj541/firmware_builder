import { PIN_FIELDS } from "./pins.ts";
import type { BuildRequestPayload } from "./useBuild.ts";
import type { Catalog } from "../types/catalog.ts";

export const ESP32_CORE_BYTES = 290_000;
export const ESP32_WIFI_STACK_BYTES = 645_000;
export const ESP32_BLE_STACK_BYTES = 470_000;
export const ESP8266_CORE_BYTES = 265_000;
export const ESP8266_WIFI_BYTES = 10_000;

export const HUGE_APP_AUTO_THRESHOLD_BYTES = 1_200_000;
export const HUGE_APP_CAPACITY_BYTES = 0x300000; // 3,145,728 B (3 MB single app slot)
export const MIN_SPIFFS_CAPACITY_BYTES = 0x1e0000; // 1,966,080 B (~1.875 MB dual OTA slot)
export const DEFAULT_APP_CAPACITY_BYTES = 0x140000; // 1,310,720 B (1.25 MB standard slot)
export const ESP8266_APP_CAPACITY_BYTES = 1_044_464; // ~1020 KB practical sketch limit

export const WIFI_STACK_FEATURES: ReadonlySet<string> = new Set([
  "wifi",
  "captive_portal",
  "mqtt",
  "http_webhook",
  "websocket",
  "ota",
  "esp_now",
  "espnow_mesh",
  "net_scanner",
  "web_portal",
]);

export const BLE_STACK_FEATURES: ReadonlySet<string> = new Set([
  "ble_beacon",
  "net_scanner",
]);

/** Per-module code delta bytes calibrated against PlatformIO .bin builds. */
export const FEATURE_EST_BYTES: Readonly<Record<string, number>> = {
  wifi: 15_000,
  ble_beacon: 25_000,
  esp_now: 20_000,
  captive_portal: 95_000,
  mqtt: 45_000,
  http_webhook: 55_000,
  websocket: 50_000,
  dht22: 10_000,
  bme280: 24_000,
  mpu6050: 22_000,
  ultrasonic: 14_000,
  relay: 8_000,
  servo: 19_000,
  neopixel: 16_000,
  oled: 45_000,
  tft: 85_000,
  ota: 78_000,
  deep_sleep: 10_000,
  sd_logger: 45_000,
  m5_unified: 260_000,
  net_scanner: 74_000,
  ir_remote: 145_000,
  espnow_mesh: 34_000,
  lora_radio: 72_000,
  web_portal: 165_000,
  usb_hid: 22_000,
};

/**
 * Estimate compiled firmware binary size in bytes, including Arduino core
 * and shared Wi-Fi (~645 KB) / BLE (~470 KB) stack overhead (~950 KB base when Wi-Fi is active).
 */
export function estimateFlashBytes(
  chipFamily: string | undefined,
  enabledFeatures: readonly string[],
  extraBytes = 0,
): number {
  const isEsp8266 = chipFamily === "ESP8266";
  const hasWifi = enabledFeatures.some((fid) => WIFI_STACK_FEATURES.has(fid));
  const hasBle = enabledFeatures.some((fid) => BLE_STACK_FEATURES.has(fid));

  if (isEsp8266) {
    const modSum = enabledFeatures.reduce(
      (sum, fid) =>
        sum + (fid === "wifi" ? ESP8266_WIFI_BYTES : (FEATURE_EST_BYTES[fid] ?? 18_000)),
      0,
    );
    return ESP8266_CORE_BYTES + modSum + Math.max(0, extraBytes);
  }

  const base =
    ESP32_CORE_BYTES +
    (hasWifi ? ESP32_WIFI_STACK_BYTES : 0) +
    (hasBle ? ESP32_BLE_STACK_BYTES : 0);
  const modSum = enabledFeatures.reduce(
    (sum, fid) => sum + (FEATURE_EST_BYTES[fid] ?? 24_000),
    0,
  );
  return base + modSum + Math.max(0, extraBytes);
}

/**
 * Incremental flash delta (bytes) adding/removing `featureId` makes relative
 * to `enabledFeatures`, so per-card badges match the estimator bar accurately.
 */
export function featureEstimatedDeltaBytes(
  featureId: string,
  enabledFeatures: readonly string[],
  chipFamily?: string,
): number {
  const without = enabledFeatures.filter((id) => id !== featureId);
  const withFeat = [...without, featureId];
  return Math.max(
    0,
    estimateFlashBytes(chipFamily, withFeat) - estimateFlashBytes(chipFamily, without),
  );
}

export function partitionCapacityBytes(
  partitionFile: string,
  chipFamily?: string,
  boardFlashMb?: number,
): number {
  if (chipFamily === "ESP8266") return ESP8266_APP_CAPACITY_BYTES;
  let slotBytes = DEFAULT_APP_CAPACITY_BYTES;
  if (partitionFile === "huge_app.csv") slotBytes = HUGE_APP_CAPACITY_BYTES;
  else if (partitionFile === "min_spiffs.csv") slotBytes = MIN_SPIFFS_CAPACITY_BYTES;

  if (typeof boardFlashMb === "number" && boardFlashMb > 0) {
    return Math.min(slotBytes, boardFlashMb * 1024 * 1024);
  }
  return slotBytes;
}

export interface EffectivePartition {
  file: string;
  otaCapable: boolean;
  appSize: string;
  capacityBytes: number;
  autoSelectedHugeApp: boolean;
}

export function resolveEffectivePartition(
  catalog: Catalog,
  enabledFeatures: readonly string[],
  estimatedBytes: number,
  chipFamily?: string,
  boardFlashMb?: number,
): EffectivePartition {
  if (chipFamily === "ESP8266") {
    return {
      file: "eagle.flash.4m.ld",
      otaCapable: false,
      appSize: "1 MB",
      capacityBytes: ESP8266_APP_CAPACITY_BYTES,
      autoSelectedHugeApp: false,
    };
  }

  const rules = catalog.partition_rules;
  let selectedFile = "huge_app.csv";
  let otaCapable = false;
  let appSize = "3 MB";

  let matchedTrigger = false;
  if (rules) {
    for (const fid of enabledFeatures) {
      const req = catalog.features.find((f) => f.id === fid)?.partition_requirement;
      if (req && rules[req]) {
        const rule = rules[req]!;
        selectedFile = rule.file;
        otaCapable = rule.ota_capable ?? false;
        appSize = rule.app_size ?? (selectedFile === "min_spiffs.csv" ? "1.9 MB" : "3 MB");
        matchedTrigger = true;
        break;
      }
    }
    if (!matchedTrigger && rules.default) {
      selectedFile = rules.default.file;
      otaCapable = rules.default.ota_capable ?? false;
      appSize = rules.default.app_size ?? "3 MB";
    }
  }

  const otaRequired = enabledFeatures.includes("ota");
  const autoSelectedHugeApp = !otaRequired && estimatedBytes > HUGE_APP_AUTO_THRESHOLD_BYTES;
  if (autoSelectedHugeApp) {
    selectedFile = "huge_app.csv";
    otaCapable = false;
    appSize = "3 MB";
  }

  return {
    file: selectedFile,
    otaCapable,
    appSize,
    capacityBytes: partitionCapacityBytes(selectedFile, chipFamily, boardFlashMb),
    autoSelectedHugeApp,
  };
}

export interface FlashUsageStatus {
  rawPct: number;
  barPct: number;
  level: "normal" | "warning" | "critical";
  warningMessage: string | null;
}

export function getFlashUsageStatus(
  estBytes: number,
  capacityBytes: number,
  partitionFile: string,
  otaEnabled = false,
): FlashUsageStatus {
  const safeCap = Math.max(1, capacityBytes);
  const rawPct = (estBytes / safeCap) * 100;
  const barPct = Math.min(100, Math.max(4, rawPct));

  if (rawPct > 100) {
    return {
      rawPct,
      barPct,
      level: "critical",
      warningMessage: otaEnabled
        ? `Exceeds ${partitionFile} OTA slot (${rawPct.toFixed(1)}%). Disable OTA to unlock huge_app.csv (3 MB) or remove heavy modules.`
        : `Exceeds ${partitionFile} slot capacity (${rawPct.toFixed(1)}%). Remove modules to fit within flash partition.`,
    };
  }
  if (rawPct > 95) {
    return {
      rawPct,
      barPct,
      level: "critical",
      warningMessage: `Critical flash usage (${rawPct.toFixed(1)}% of ${partitionFile}). Very little headroom left for compiled binary.`,
    };
  }
  if (rawPct > 85) {
    return {
      rawPct,
      barPct,
      level: "warning",
      warningMessage: otaEnabled
        ? `Above 85% of ${partitionFile} OTA slot (${rawPct.toFixed(1)}%). Disable OTA for 3 MB huge_app.csv if compile overflows.`
        : `Above 85% of ${partitionFile} capacity (${rawPct.toFixed(1)}%). Approaching partition limit.`,
    };
  }
  return {
    rawPct,
    barPct,
    level: "normal",
    warningMessage: null,
  };
}

/**
 * Shape the POST body: only keys owned by the enabled features (required
 * config fields plus the GPIO keys we assign). The backend rejects unknown
 * keys (extra="forbid"), so values for features toggled off must not be sent.
 */
export function buildPayload(
  catalog: Catalog,
  boardId: string,
  enabled: readonly string[],
  config: Readonly<Record<string, string>>,
  pins: Readonly<Record<string, number>>,
): BuildRequestPayload {
  const keys = catalog.features
    .filter((feature) => enabled.includes(feature.id))
    .flatMap((feature) => [
      ...(feature.config_fields ?? []),
      ...(PIN_FIELDS[feature.id] ?? []),
    ]);
  const payloadConfig: Record<string, string | number> = {};
  for (const key of keys) {
    if (key in pins) payloadConfig[key] = pins[key];
    else if (config[key] !== undefined) payloadConfig[key] = config[key];
  }
  return { board_id: boardId, features: [...enabled], config: payloadConfig };
}

