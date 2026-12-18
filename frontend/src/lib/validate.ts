/**
 * Config-field rules for the non-GPIO values that end up in user_config.h.
 * Every value is re-emitted by the backend as an escaped C++ string literal;
 * SSIDs disallow quotes/backslashes, while passphrases allow printable ASCII (0x20-0x7E).
 */

export interface FieldRule {
  label: string;
  kind: "text" | "password";
  placeholder: string;
  hint?: string;
  autoComplete?: string;
}

export const CONFIG_FIELDS: Record<string, FieldRule> = {
  wifi_ssid: {
    label: "Wi-Fi SSID",
    kind: "text",
    placeholder: "MyNetwork",
    hint: "1–32 printable ASCII characters.",
    autoComplete: "off",
  },
  wifi_pass: {
    label: "Wi-Fi password",
    kind: "password",
    placeholder: "••••••••",
    hint: "WPA2 passphrase, 8–63 characters.",
    autoComplete: "new-password",
  },
  mqtt_broker: {
    label: "MQTT broker",
    kind: "text",
    placeholder: "192.168.1.10",
    hint: "Hostname or IPv4 address — no scheme or port.",
    autoComplete: "off",
  },
  mqtt_topic: {
    label: "MQTT topic",
    kind: "text",
    placeholder: "home/esp32/telemetry",
    hint: "Letters, digits, _ - + # /",
    autoComplete: "off",
  },
  ota_hostname: {
    label: "OTA hostname",
    kind: "text",
    placeholder: "esp32-kitchen",
    hint: "1–32 characters, letters/digits/hyphens.",
    autoComplete: "off",
  },
  ota_password: {
    label: "OTA password",
    kind: "password",
    placeholder: "••••••••",
    hint: "ArduinoOTA requires 8–63 characters.",
    autoComplete: "new-password",
  },
};

const PRINTABLE = /^[\x20-\x7E]+$/;
const PRINTABLE_SSID = /^[\x20-\x21\x23-\x5B\x5D-\x7E]+$/;
const TOPIC = /^[A-Za-z0-9_+#/\-]+$/;
const HOSTNAME =
  /^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$/;
const IPV4 = /^(?:\d{1,3}\.){3}\d{1,3}$/;
const OTA_HOST = /^[A-Za-z0-9][A-Za-z0-9-]{0,31}$/;

/** Human-readable error for a config value, or null when it is valid. */
export function validateValue(key: string, value: string): string | null {
  switch (key) {
    case "wifi_ssid":
      if (value.length < 1 || value.length > 32) return "Must be 1–32 characters.";
      return PRINTABLE_SSID.test(value)
        ? null
        : "Printable ASCII only; quotes and backslashes are not allowed.";
    case "wifi_pass":
      if (value.length < 8 || value.length > 63) {
        return "WPA2 passphrase must be 8–63 characters.";
      }
      return PRINTABLE.test(value)
        ? null
        : "Printable ASCII characters only.";
    case "mqtt_broker":
      if (IPV4.test(value)) {
        return value.split(".").every((octet) => Number(octet) <= 255)
          ? null
          : "IPv4 octet out of range.";
      }
      return HOSTNAME.test(value)
        ? null
        : "Hostname or IPv4 address only (no scheme, port, or path).";
    case "mqtt_topic":
      if (value.length < 1 || value.length > 128) return "Must be 1–128 characters.";
      return TOPIC.test(value) ? null : "Allowed: letters, digits, _ - + # /";
    case "ota_hostname":
      return OTA_HOST.test(value)
        ? null
        : "1–32 characters: letters, digits, hyphens; must start with a letter or digit.";
    case "ota_password":
      if (value.length < 8 || value.length > 63) {
        return "ArduinoOTA requires 8–63 characters.";
      }
      return PRINTABLE.test(value)
        ? null
        : "Printable ASCII characters only.";
    default:
      return value.trim() === "" ? "Required." : null;
  }
}
