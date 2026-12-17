// Self-check for the POST body shape. Run with:
//   node --test src/lib/payload.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { Catalog } from "../types/catalog.ts";
import { buildPayload } from "./payload.ts";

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
