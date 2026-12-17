#pragma once
// ===========================================================================
// DUMMY user_config.h — TEST FIXTURE ONLY
// ---------------------------------------------------------------------------
// This file exists solely to validate that firmware_core compiles with every
// FEATURE_* module enabled. It is NOT a real device configuration and MUST be
// deleted after the smoke build. The production build service generates its
// own user_config.h per request from features_catalog.json.
// ===========================================================================

// --- Wi-Fi (FEATURE_WIFI) ---
#define WIFI_SSID "TEST_SSID"
#define WIFI_PASS "TEST_PASSWORD"

// --- MQTT (FEATURE_MQTT) ---
#define MQTT_BROKER "192.0.2.10"          // RFC 5737 TEST-NET-1
#define MQTT_TOPIC "test/device/telemetry"
#define MQTT_PORT 1883
#define MQTT_CLIENT_ID "esp-test-device"

// --- DHT22 (FEATURE_DHT22) ---
#define DHT_PIN 4
#define DHT_TYPE DHT22
#define DHT_INTERVAL_MS 5000UL

// --- Relay (FEATURE_RELAY) ---
#define RELAY_PIN 26

// --- SSD1306 OLED (FEATURE_OLED) ---
#define OLED_SDA 21
#define OLED_SCL 22
#define OLED_ADDR 0x3C
#define OLED_WIDTH 128
#define OLED_HEIGHT 64
#define OLED_REFRESH_MS 1000UL

// --- ArduinoOTA (FEATURE_OTA) ---
#define OTA_HOSTNAME "esp-test-device"
#define OTA_PASSWORD "test_ota_password"
#define OTA_PORT 3232
