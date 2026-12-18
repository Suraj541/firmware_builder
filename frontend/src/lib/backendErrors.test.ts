// Self-check for Stage 2 missing_fields / invalid_fields extraction. Run with:
//   node --test src/lib/backendErrors.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { extractBackendError } from "./backendErrors.ts";

test("extracts exact missing_fields list from detail and top-level payloads", () => {
  const msg = extractBackendError(
    { detail: "Stage 2 failed" },
    ["wifi_ssid", "mqtt_broker"],
  );
  assert.match(msg ?? "", /Stage 2 failed/);
  assert.match(msg ?? "", /Missing required config fields: wifi_ssid, mqtt_broker/);
});

test("extracts exact invalid_fields / fields object reasons", () => {
  const fromFields = extractBackendError({
    error: "invalid config values",
    fields: {
      webhook_url: "webhook_url: contains characters outside the allowed set",
      lora_band: "lora_band: expected 433, 868, or 915 (MHz)",
    },
  });
  assert.match(fromFields ?? "", /invalid config values/);
  assert.match(fromFields ?? "", /webhook_url: webhook_url: contains characters/);
  assert.match(fromFields ?? "", /lora_band: lora_band: expected 433, 868, or 915/);

  const fromTopLevelInvalid = extractBackendError(
    "Stage 2 validation error",
    undefined,
    [{ field: "web_portal_ap_pass", reason: "must be 8..63 printable chars" }],
  );
  assert.match(fromTopLevelInvalid ?? "", /web_portal_ap_pass: must be 8\.\.63 printable chars/);
});
