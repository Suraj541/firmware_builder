import type { Board, Catalog } from "@/types/catalog";
import { resolvePartition } from "./pipeline";

/**
 * Stage 3: a *simulated* boot.
 *
 * There is no serial link from a browser to the board, so this models the boot
 * instead of observing it. The order below is copied from firmware_core's
 * setup() in main.cpp: Wi-Fi first (MQTT and OTA hard-require FEATURE_WIFI),
 * then local I/O, then the network clients. Two behaviours are modelled because
 * they are the ones that actually bite in the field:
 *
 *   1. An OTA build on a single-slot table fails. `resolvePartition` reproduces
 *      the backend's rule, so a mismatch is caught before flashing.
 *   2. RAM headroom: each module has a measured-ish footprint. Going over the
 *      heap budget is reported as a warning, not a hard failure, because the
 *      real linker already proved the image fits.
 */

export interface BootStep {
  /** Dotted label shown in the console, e.g. "wifi_mod::begin()". */
  call: string;
  feature?: string;
  detail: string;
  /** Approximate heap cost in bytes. */
  heap: number;
  level: "info" | "ok" | "warn" | "error";
}

export interface BootReport {
  steps: BootStep[];
  heapUsed: number;
  heapTotal: number;
  ok: boolean;
  warnings: string[];
  errors: string[];
}

/** Rough per-module RAM cost, from the build matrix in memory-bank/. */
const HEAP_COST: Record<string, number> = {
  wifi: 46_000,
  mqtt: 6_000,
  dht22: 300,
  relay: 80,
  oled: 1_024,
  ota: 3_200,
};

/** Usable heap for the Arduino loop task on a stock ESP32/ESP8266 build. */
const HEAP_TOTAL: Record<string, number> = {
  ESP32: 327_680,
  "ESP32-S2": 327_680,
  "ESP32-S3": 327_680,
  "ESP32-C3": 327_680,
  "ESP32-C5": 327_680,
  "ESP32-C6": 327_680,
  ESP8266: 81_920,
};

export function bootSequence(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
): BootReport {
  const steps: BootStep[] = [];
  const warnings: string[] = [];
  const errors: string[] = [];
  const has = (id: string) => enabled.includes(id);
  const nameOf = (id: string) =>
    catalog.features.find((f) => f.id === id)?.name ?? id;

  steps.push({
    call: "esp_rom / bootloader",
    detail: `${board.chip_family} reset vector → second-stage bootloader → partition table`,
    heap: 0,
    level: "ok",
  });

  steps.push({
    call: "setup()",
    detail: "Serial.begin(115200) + 50 ms UART settle",
    heap: 0,
    level: "info",
  });

  // --- Wi-Fi first: MQTT and OTA cannot come up without it. ---------------
  if (has("wifi")) {
    steps.push({
      call: "wifi_mod::begin()",
      feature: "wifi",
      detail: "STA mode, non-blocking connect with 1→30 s backoff (no boot hang)",
      heap: HEAP_COST.wifi ?? 0,
      level: "ok",
    });
  } else {
    for (const dep of ["mqtt", "ota"]) {
      if (has(dep)) {
        errors.push(
          `${nameOf(dep)} needs Wi-Fi, but FEATURE_WIFI is off — the build would fail with "#error FEATURE_${dep.toUpperCase()} requires FEATURE_WIFI".`,
        );
      }
    }
  }

  // --- Local I/O ---------------------------------------------------------
  if (has("relay")) {
    steps.push({
      call: "relay_mod::begin()",
      feature: "relay",
      detail: "Output latch written before pinMode(OUTPUT) — no relay chatter on reset",
      heap: HEAP_COST.relay ?? 0,
      level: "ok",
    });
  }
  if (has("dht22")) {
    steps.push({
      call: "dht22_mod::begin()",
      feature: "dht22",
      detail: "Sensor handshake; first sample cached for 5 s",
      heap: HEAP_COST.dht22 ?? 0,
      level: "ok",
    });
  }
  if (has("oled")) {
    const sda = board.default_i2c?.sda;
    const scl = board.default_i2c?.scl;
    steps.push({
      call: "oled_mod::begin()",
      feature: "oled",
      detail: `SSD1306 128x64 on I2C SDA ${sda ?? "?"} / SCL ${scl ?? "?"} — probe ACK at 0x3C`,
      heap: HEAP_COST.oled ?? 0,
      level: "ok",
    });
  }

  // --- Network clients ---------------------------------------------------
  if (has("mqtt") && has("wifi")) {
    steps.push({
      call: "mqtt_mod::begin()",
      feature: "mqtt",
      detail: "PubSubClient, 512 B buffer, reconnect backoff on the broker socket",
      heap: HEAP_COST.mqtt ?? 0,
      level: "ok",
    });
  }
  if (has("ota")) {
    const partition = resolvePartition(catalog, enabled);
    if (partition.otaCapable) {
      steps.push({
        call: "ota_mod::begin()",
        feature: "ota",
        detail: `ArduinoOTA on ${partition.file} — dual app slots, mDNS advertised`,
        heap: HEAP_COST.ota ?? 0,
        level: "ok",
      });
    } else {
      steps.push({
        call: "ota_mod::begin()",
        feature: "ota",
        detail: `ArduinoOTA against ${partition.file} — single app slot, no otadata`,
        heap: HEAP_COST.ota ?? 0,
        level: "error",
      });
      errors.push(
        `ArduinoOTA is enabled but the partition table is ${partition.file}, which has no second app slot. An upload would start and then fail.`,
      );
    }
  }

  steps.push({
    call: "loop()",
    detail: "Cooperative superloop with a 2 ms yield for the Wi-Fi/OTA stacks",
    heap: 0,
    level: "ok",
  });

  const heapUsed = steps.reduce((sum, step) => sum + step.heap, 0);
  const heapTotal = HEAP_TOTAL[board.chip_family] ?? 327_680;
  if (heapUsed > heapTotal * 0.6) {
    warnings.push(
      `Estimated static heap use is ${Math.round((heapUsed / heapTotal) * 100)}% of ${(heapTotal / 1024).toFixed(0)} KB. Leave room for TLS handshakes.`,
    );
  }
  if (enabled.length === 0) {
    warnings.push("No features enabled — the image is the bare Arduino core plus the superloop.");
  }

  return {
    steps,
    heapUsed,
    heapTotal,
    ok: errors.length === 0,
    warnings,
    errors,
  };
}
