// Self-check for the POST body shape. Run with:
//   node --test src/lib/payload.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { Catalog } from "../types/catalog.ts";
import {
  buildPayload,
  estimateFlashBytes,
  getFlashUsageStatus,
  HUGE_APP_CAPACITY_BYTES,
  MIN_SPIFFS_CAPACITY_BYTES,
  resolveEffectivePartition,
} from "./payload.ts";

const catalog = JSON.parse(
  readFileSync(new URL("../../../features_catalog.json", import.meta.url), "utf8"),
) as Catalog;

test("only config keys owned by enabled features are sent", () => {
  const payload = buildPayload(
    catalog,
    "esp32dev",
    ["wifi", "relay"],
    { wifi_ssid: "LabNet", wifi_pass: "secretpass1", mqtt_broker: "stale" },
    { relay_pin: 4, dht_pin: 5 },
  );
  assert.deepEqual(payload, {
    board_id: "esp32dev",
    features: ["wifi", "relay"],
    config: { wifi_ssid: "LabNet", wifi_pass: "secretpass1", relay_pin: 4 },
  });
});

test("pins win over same-named config values", () => {
  const payload = buildPayload(catalog, "nodemcuv2", ["dht22"], { dht_pin: "999" }, { dht_pin: 4 });
  assert.deepEqual(payload.config, { dht_pin: 4 });
});

test("enabled pins are sent even when the catalog lists them as optional", () => {
  const payload = buildPayload(catalog, "esp32dev", ["oled"], {}, { oled_sda: 21, oled_scl: 22 });
  assert.deepEqual(payload.config, { oled_sda: 21, oled_scl: 22 });
});

test("flash estimator includes ESP32 Arduino core + Wi-Fi/BLE stack overhead", () => {
  const wifiOnly = estimateFlashBytes("ESP32", ["wifi"]);
  assert.ok(
    wifiOnly >= 920_000 && wifiOnly <= 980_000,
    `expected ~950 KB for ESP32 + wifi, got ${wifiOnly}`,
  );

  const multiModule = estimateFlashBytes("ESP32", [
    "m5_unified",
    "ir_remote",
    "wifi",
    "net_scanner",
  ]);
  assert.ok(
    multiModule >= 1_800_000 && multiModule <= 2_100_000,
    `expected ~1.9 MB for multi-module build, got ${multiModule}`,
  );
});

test("partition resolver auto-selects huge_app.csv above 1.2 MB for non-OTA and warns above 85%", () => {
  const syntheticCatalog: Catalog = {
    ...catalog,
    partition_rules: {
      default: { file: "default.csv", ota_capable: false, app_size: "1.25 MB" },
      ota: { file: "min_spiffs.csv", ota_capable: true, app_size: "1.9 MB per slot" },
    },
  };
  const small = resolveEffectivePartition(syntheticCatalog, ["relay"], 300_000, "ESP32", 4);
  assert.equal(small.file, "default.csv");
  assert.equal(small.autoSelectedHugeApp, false);

  const large = resolveEffectivePartition(
    syntheticCatalog,
    ["m5_unified", "ir_remote", "wifi", "net_scanner"],
    1_900_000,
    "ESP32",
    8,
  );
  assert.equal(large.file, "huge_app.csv");
  assert.equal(large.capacityBytes, HUGE_APP_CAPACITY_BYTES);
  assert.equal(large.autoSelectedHugeApp, true);

  const ota = resolveEffectivePartition(syntheticCatalog, ["ota", "wifi"], 1_750_000, "ESP32", 4);
  assert.equal(ota.file, "min_spiffs.csv");
  assert.equal(ota.capacityBytes, MIN_SPIFFS_CAPACITY_BYTES);

  const warn = getFlashUsageStatus(1_750_000, MIN_SPIFFS_CAPACITY_BYTES, "min_spiffs.csv", true);
  assert.equal(warn.level, "warning");
  assert.match(warn.warningMessage ?? "", /85%/);

  const crit = getFlashUsageStatus(2_000_000, MIN_SPIFFS_CAPACITY_BYTES, "min_spiffs.csv", true);
  assert.equal(crit.level, "critical");
  assert.match(crit.warningMessage ?? "", /Exceeds/);
});
