// Self-check for the dependency + GPIO rules. Run with:
//   node --test src/lib/pins.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { Catalog, Feature } from "../types/catalog";
import {
  enableFeature,
  pinBlockReason,
  pinOptions,
  reconcilePins,
  requiredBy,
} from "./pins.ts";

const catalog = JSON.parse(
  readFileSync(new URL("../../../features_catalog.json", import.meta.url), "utf8"),
) as Catalog;

const esp32 = catalog.boards.esp32dev;
const nodemcu = catalog.boards.nodemcuv2;
const feature = (id: string) => {
  const found = catalog.features.find((f) => f.id === id);
  assert.ok(found, `catalog is missing feature '${id}'`);
  return found;
};

test("enabling MQTT pulls in Wi-Fi; OTA does too", () => {
  assert.deepEqual(enableFeature(catalog, [], "mqtt"), ["mqtt", "wifi"]);
  assert.deepEqual(enableFeature(catalog, [], "ota"), ["ota", "wifi"]);
});

test("dependency toggles lock while their dependants are enabled", () => {
  const enabled = enableFeature(
    catalog,
    enableFeature(catalog, [], "mqtt"),
    "ota",
  );
  assert.deepEqual(requiredBy(catalog, enabled, "wifi"), ["mqtt", "ota"]);
  assert.deepEqual(requiredBy(catalog, enabled, "mqtt"), []);
  assert.deepEqual(requiredBy(catalog, ["wifi"], "wifi"), []);
});

test("blocked strapping pins are rejected on both boards", () => {
  for (const board of [esp32, nodemcu]) {
    for (const pin of board.blocked_strapping_gpio) {
      assert.match(
        pinBlockReason(board, feature("relay"), pin) ?? "",
        /strapping/,
      );
    }
  }
});

test("input-only pins are rejected for every feature that drives the line", () => {
  const driving: Feature[] = [feature("relay"), feature("dht22"), feature("oled")];
  for (const feature of driving) {
    for (const pin of esp32.input_only_gpio) {
      assert.equal(
        pinBlockReason(esp32, feature, pin),
        "input-only pin",
        `${feature.id} must not accept GPIO${pin}`,
      );
    }
  }
  const readOnly: Feature = { ...feature("relay"), pin_type: "digital_in" };
  assert.equal(pinBlockReason(esp32, readOnly, 34), null);
});

test("a pin already in use is disabled in the dropdown", () => {
  const relay = feature("relay");
  const options = pinOptions(esp32, relay, new Map([[13, "DHT22"]]));
  const pin13 = options.find((option) => option.pin === 13);
  assert.equal(pin13?.disabled, true);
  assert.equal(pin13?.reason, "used by DHT22");
  const pin0 = options.find((option) => option.pin === 0);
  assert.equal(pin0?.disabled, true);
  assert.equal(pin0?.reason, "strapping pin, blocked");
});

test("reconcilePins drops stale pins, fills defaults, never shares a pin", () => {
  const enabled = ["wifi", "dht22", "relay", "oled"];
  // dht_pin 0 is a strapping pin -> must be replaced; relay_pin 34 is
  // input-only -> must be replaced; OLED should land on the I2C defaults.
  const pins = reconcilePins(catalog, esp32, enabled, {
    dht_pin: 0,
    relay_pin: 34,
  });
  assert.deepEqual(pins, { dht_pin: 4, relay_pin: 5, oled_sda: 21, oled_scl: 22 });
});

test("reconcilePins keeps valid choices and clears duplicates", () => {
  const enabled = ["dht22", "relay"];
  const pins = reconcilePins(catalog, esp32, enabled, { dht_pin: 13, relay_pin: 13 });
  assert.equal(pins.dht_pin, 13);
  assert.notEqual(pins.relay_pin, 13);
});

test("reconcilePins removes pins for disabled features", () => {
  const pins = reconcilePins(catalog, esp32, ["wifi"], { dht_pin: 4 });
  assert.deepEqual(pins, {});
});
