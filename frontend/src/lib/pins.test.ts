// Self-check for the dependency + GPIO rules. Run with:
//   node --test src/lib/pins.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { Catalog, Feature } from "../types/catalog";
import {
  assignPins,
  detectPinConflicts,
  enableFeature,
  featureCompatibilityError,
  filterCompatibleFeatures,
  pinBlockReason,
  pinOptions,
  reconcilePins,
  requiredBy,
  resolvePresetPins,
} from "./pins.ts";

import { validateValue } from "./validate.ts";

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

test("shared I2C buses pass while SPI CS and I2S/CC1101 exclusive collisions flag", () => {
  const xiao = catalog.boards.seeed_xiao_esp32s3;
  assert.ok(xiao, "catalog must include seeed_xiao_esp32s3");

  // Shared I2C across OLED, BME280, MPU6050, and PN532 on XIAO SDA=5 / SCL=6 must pass.
  const sharedOk = detectPinConflicts(
    catalog,
    xiao,
    ["oled", "bme280", "mpu6050"],
    {
      oled_sda: 5,
      oled_scl: 6,
      bme_sda: 5,
      bme_scl: 6,
      mpu_sda: 5,
      mpu_scl: 6,
      pn532_sda: 5,
      pn532_scl: 6,
    },
  );
  assert.deepEqual(sharedOk, []);

  // Duplicate SPI CS (tft_cs_pin vs lora_cs_pin on GPIO 44) and I2S vs CC1101 CS must fail.
  const dupCs = detectPinConflicts(
    catalog,
    xiao,
    ["tft", "lora_radio"],
    {
      tft_cs_pin: 44,
      tft_dc_pin: 43,
      lora_cs_pin: 44,
      i2s_bclk: 7,
      i2s_lrc: 8,
      i2s_dout: 9,
      cc1101_cs: 7,
    },
  );
  assert.equal(dupCs.some((c) => c.pin === 44 && /SPI Chip-Select/i.test(c.message)), true);
  assert.equal(dupCs.some((c) => c.pin === 7 && c.keys.includes("i2s_bclk") && c.keys.includes("cc1101_cs")), true);
});

test("assignPins gives distinct unused safe_gpio SPI CS pins on seeed_xiao_esp32s3", () => {
  const xiao = catalog.boards.seeed_xiao_esp32s3;
  const assigned = assignPins(
    catalog,
    xiao,
    ["oled", "bme280", "mpu6050", "tft", "sd_logger", "lora_radio"],
    {},
  );
  assert.equal(assigned.oled_sda, 5);
  assert.equal(assigned.bme_sda, 5);
  assert.equal(assigned.mpu_sda, 5);
  assert.equal(assigned.oled_scl, 6);
  assert.equal(assigned.bme_scl, 6);
  assert.equal(assigned.mpu_scl, 6);
  const csPins = [assigned.tft_cs_pin, assigned.sd_cs_pin, assigned.lora_cs_pin];
  assert.ok(csPins.every((p) => typeof p === "number"));
  assert.equal(new Set(csPins).size, 3);
  assert.deepEqual(
    detectPinConflicts(
      catalog,
      xiao,
      ["oled", "bme280", "mpu6050", "tft", "sd_logger", "lora_radio"],
      assigned,
    ),
    [],
  );
});

test("board vendor and native-USB chip compatibility filters", () => {
  const xiao = catalog.boards.seeed_xiao_esp32s3;
  const stickc = catalog.boards["m5stack-stickc-plus2"];
  const m5Feat = feature("m5_unified");
  const usbFeat = feature("usb_hid");

  assert.match(featureCompatibilityError(xiao, m5Feat) ?? "", /M5Stack/);
  assert.equal(featureCompatibilityError(stickc, m5Feat), null);
  assert.equal(featureCompatibilityError(xiao, usbFeat), null);
  assert.match(featureCompatibilityError(esp32, usbFeat) ?? "", /ESP32-S2/);

  assert.deepEqual(
    filterCompatibleFeatures(catalog, xiao, ["m5_unified", "ir_remote", "usb_hid"]),
    ["ir_remote", "usb_hid"],
  );
});

test("assignPins honors built_in_pins.lora_cs=41, excludes uart0_reserved_gpio, and validateValue allows password quotes/backslashes", () => {
  const xiao = catalog.boards.seeed_xiao_esp32s3;
  const assigned = assignPins(
    catalog,
    xiao,
    ["lora_radio", "dht22", "relay", "servo", "neopixel", "tft", "sd_logger"],
    {},
  );
  assert.equal(assigned.lora_cs_pin, 41);
  assert.ok(!Object.values(assigned).includes(43));
  assert.ok(!Object.values(assigned).includes(44));
  assert.deepEqual(
    detectPinConflicts(
      catalog,
      xiao,
      ["lora_radio", "dht22", "relay", "servo", "neopixel", "tft", "sd_logger"],
      assigned,
    ),
    [],
  );

  // Explicit GPIO 44 stays valid for backward compatibility.
  const explicit44 = assignPins(catalog, xiao, ["lora_radio"], { lora_cs_pin: 44 });
  assert.equal(explicit44.lora_cs_pin, 44);
  assert.deepEqual(detectPinConflicts(catalog, xiao, ["lora_radio"], explicit44), []);

  // Quotes and backslashes pass wifi_pass/ota_password validation while still rejected on wifi_ssid.
  assert.equal(validateValue("wifi_pass", 'P@ss"word\\123'), null);
  assert.equal(validateValue("ota_password", 'P@ss"word\\123'), null);
  assert.notEqual(validateValue("wifi_ssid", 'Bad"Ssid'), null);
});
test("resolvePresetPins lets built_in_pins win over a generic preset default", () => {
  const xiao = catalog.boards.seeed_xiao_esp32s3;
  const preset = (catalog.presets ?? []).find(
    (p) => p.id === "espnow_lora_mesh_sensor_node",
  );
  assert.ok(preset, "catalog must include the ESP-NOW / LoRa Mesh preset");

  // The preset ships a generic lora_cs_pin of 44 (UART0 on this board); the
  // board documents built_in_pins.lora_cs = 41, which must take priority.
  const presetPins: Record<string, number> = {};
  for (const [k, v] of Object.entries(preset.default_config ?? {})) {
    if (typeof v === "number" && k.endsWith("_pin")) presetPins[k] = v;
  }
  assert.equal(presetPins.lora_cs_pin, 41);

  const resolved = resolvePresetPins(catalog, xiao, presetPins);
  assert.equal(resolved.lora_cs_pin, 41);

  // Even if an older catalog still says 44, the board's built-in pin wins.
  const legacy = resolvePresetPins(catalog, xiao, { ...presetPins, lora_cs_pin: 44 });
  assert.equal(legacy.lora_cs_pin, 41);

  // No assigned preset pin may land on a UART0-reserved GPIO.
  const uart0 = new Set(xiao.uart0_reserved_gpio ?? []);
  assert.deepEqual(
    Object.entries(resolved).filter(([, pin]) => uart0.has(pin)),
    [],
  );

  // And the preset resolves cleanly through assignPins with no conflicts.
  const assigned = assignPins(catalog, xiao, preset.features, resolved);
  assert.equal(assigned.lora_cs_pin, 41);
  assert.deepEqual(detectPinConflicts(catalog, xiao, preset.features, assigned), []);
});

