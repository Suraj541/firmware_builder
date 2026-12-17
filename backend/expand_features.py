#!/usr/bin/env python3
"""
backend/expand_features.py -- one-shot migration that rewrites the
``features`` section of features_catalog.json into categorised IoT modules.

This exists as a script rather than a hand edit because the catalog is ~1500
lines of JSON and hand-editing it invites syntax errors. It is idempotent:
running it twice produces the same file.

Categories and features follow the Launcher firmware catalogue layout:
    connectivity  Wi-Fi Manager, BLE Beacon, ESP-NOW, Captive Portal
    telemetry     MQTT, HTTP Webhook, WebSocket
    sensors       DHT22, BME280, MPU6050, Ultrasonic
    actuators_ui  Relay, Servo, NeoPixel, SSD1306 OLED, TFT SPI
    system        ArduinoOTA, Deep Sleep, SD Card Logger
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

CATALOG_PATH = Path(__file__).resolve().parent.parent / "features_catalog.json"

def feat(
    fid: str,
    name: str,
    flag: str,
    module: str,
    category: str,
    *,
    requires: List[str] = None,
    lib_deps: List[str] = None,
    config_fields: List[str] = None,
    optional: List[str] = None,
    pin_type: str = None,
    partition: str = None,
    description: str = None,
    notes: str = None,
) -> Dict[str, Any]:
    """Build one catalog feature entry with a stable key order."""
    entry: Dict[str, Any] = {
        "id": fid,
        "name": name,
        "category": category,
        "flag": flag,
        "module": module,
        "requires": requires or [],
        "lib_deps": lib_deps or [],
        "config_fields": config_fields or [],
        "optional_config_fields": optional or [],
        "pin_type": pin_type,
    }
    if partition:
        entry["partition_requirement"] = partition
    if description:
        entry["description"] = description
    if notes:
        entry["notes"] = notes
    return entry


CATEGORIES = [
    ("connectivity", "Connectivity", "Radio and network bring-up."),
    ("telemetry", "Telemetry", "Outbound data transport."),
    ("sensors", "Sensors", "Input transducers sampled from loop()."),
    ("actuators_ui", "Actuators & UI", "Outputs and displays."),
    ("system", "System", "Lifecycle, update and storage services."),
]

# Every module below lives in firmware_core/src/modules/.
_M = "modules/"

FEATURES: List[Dict[str, Any]] = [
    # ---------------------------------------------------------------- #
    # Connectivity
    # ---------------------------------------------------------------- #
    feat(
        "wifi", "Wi-Fi Station Manager", "FEATURE_WIFI",
        _M + "wifi_mod.h", "connectivity",
        config_fields=["wifi_ssid", "wifi_pass"],
        description="Non-blocking STA association with 1->30 s backoff.",
    ),
    feat(
        "ble_beacon", "BLE Beacon", "FEATURE_BLE_BEACON",
        _M + "ble_beacon_mod.h", "connectivity",
        lib_deps=[],
        optional=["ble_name", "ble_manufacturer_id"],
        description="Advertises a manufacturer-specific BLE beacon frame.",
        notes="ESP32 only. Uses the NimBLE/Bluedroid stack bundled with the "
              "Arduino core; no external library is required.",
    ),
    feat(
        "esp_now", "ESP-NOW Peer Link", "FEATURE_ESP_NOW",
        _M + "esp_now_mod.h", "connectivity",
        optional=["esp_now_channel", "esp_now_peer_mac"],
        description="Connectionless ESP-NOW peer transport on the 2.4 GHz radio.",
        notes="ESP32 only. Initialises the radio in STA mode without joining "
              "an access point, so it can run alongside or without Wi-Fi.",
    ),
    feat(
        "captive_portal", "Captive Portal", "FEATURE_CAPTIVE_PORTAL",
        _M + "captive_portal_mod.h", "connectivity",
        requires=["wifi"],
        optional=["portal_ssid", "portal_password"],
        description="DNS-hijack captive portal for first-run Wi-Fi setup.",
        notes="Serves a setup page while the station is unassociated.",
    ),

    # ---------------------------------------------------------------- #
    # Telemetry
    # ---------------------------------------------------------------- #
    feat(
        "mqtt", "MQTT Telemetry Client", "FEATURE_MQTT",
        _M + "mqtt_mod.h", "telemetry",
        requires=["wifi"],
        lib_deps=["knolleary/PubSubClient@^2.8"],
        config_fields=["mqtt_broker", "mqtt_topic"],
        optional=["mqtt_port", "mqtt_client_id"],
        description="Publishes telemetry to an MQTT broker with reconnect backoff.",
    ),
    feat(
        "http_webhook", "HTTP Webhook", "FEATURE_HTTP_WEBHOOK",
        _M + "http_webhook_mod.h", "telemetry",
        requires=["wifi"],
        config_fields=["webhook_url"],
        optional=["webhook_interval_ms"],
        description="POSTs a JSON body to an HTTP(S) endpoint on an interval.",
    ),
    feat(
        "websocket", "WebSocket Client", "FEATURE_WEBSOCKET",
        _M + "websocket_mod.h", "telemetry",
        requires=["wifi"],
        lib_deps=["links2004/WebSockets@^2.4.1"],
        config_fields=["ws_host"],
        optional=["ws_port", "ws_path"],
        description="Persistent WebSocket client for low-latency telemetry.",
    ),

    # ---------------------------------------------------------------- #
    # Sensors
    # ---------------------------------------------------------------- #
    feat(
        "dht22", "DHT22 Temp & Humidity", "FEATURE_DHT22",
        _M + "dht22_mod.h", "sensors",
        lib_deps=[
            "adafruit/DHT sensor library@^1.4.6",
            "adafruit/Adafruit Unified Sensor@^1.1.14",
        ],
        config_fields=["dht_pin"],
        pin_type="digital_io",
        description="5 s cached temperature/humidity with NaN and checksum guard.",
    ),
    feat(
        "bme280", "BME280 Temp / Humidity / Pressure", "FEATURE_BME280",
        _M + "bme280_mod.h", "sensors",
        lib_deps=[
            "adafruit/Adafruit BME280 Library@^2.2.4",
            "adafruit/Adafruit Unified Sensor@^1.1.14",
        ],
        optional=["bme_sda", "bme_scl", "bme_addr"],
        pin_type="i2c",
        description="I2C pressure/temperature/humidity sensor, 2 s cache.",
        notes="Falls back to the board default_i2c pins when bme_sda/bme_scl "
              "are omitted. Address defaults to 0x77.",
    ),
    feat(
        "mpu6050", "MPU6050 6-Axis IMU", "FEATURE_MPU6050",
        _M + "mpu6050_mod.h", "sensors",
        lib_deps=["adafruit/Adafruit MPU6050@^2.2.6"],
        optional=["mpu_sda", "mpu_scl", "mpu_addr"],
        pin_type="i2c",
        description="Accelerometer + gyroscope over I2C, 100 ms cache.",
        notes="Falls back to the board default_i2c pins. Address defaults to 0x68.",
    ),
    feat(
        "ultrasonic", "HC-SR04 Ultrasonic Ranger", "FEATURE_ULTRASONIC",
        _M + "ultrasonic_mod.h", "sensors",
        config_fields=["ultrasonic_trig_pin", "ultrasonic_echo_pin"],
        optional=["ultrasonic_max_cm"],
        pin_type="digital_io",
        description="Ping-based distance in cm with a blocking-free timeout.",
        notes="ECHO must be a 5 V tolerant input. On 3.3 V-only parts use a "
              "divider; the driver reports out-of-range instead of hanging.",
    ),

    # ---------------------------------------------------------------- #
    # Actuators & UI
    # ---------------------------------------------------------------- #
    feat(
        "relay", "Relay Output Switch", "FEATURE_RELAY",
        _M + "relay_mod.h", "actuators_ui",
        config_fields=["relay_pin"],
        optional=["relay_active_low", "relay_default_on"],
        pin_type="digital_out",
        description="Latch-safe relay driver with active-low/default-on options.",
    ),
    feat(
        "servo", "Servo Actuator", "FEATURE_SERVO",
        _M + "servo_mod.h", "actuators_ui",
        config_fields=["servo_pin"],
        optional=["servo_min_us", "servo_max_us", "servo_default_deg"],
        pin_type="digital_out",
        description="Angle-controlled servo with slew-rate limiting.",
        notes="Uses the ESP32Servo/ESP8266Servo library selected per target.",
    ),
    feat(
        "neopixel", "NeoPixel RGB Strip", "FEATURE_NEOPIXEL",
        _M + "neopixel_mod.h", "actuators_ui",
        lib_deps=["adafruit/Adafruit NeoPixel@^1.12.3"],
        config_fields=["neopixel_pin"],
        optional=["neopixel_count", "neopixel_brightness"],
        pin_type="digital_out",
        description="Addressable RGB strip with brightness cap and test pattern.",
    ),
    feat(
        "oled", "SSD1306 128x64 OLED", "FEATURE_OLED",
        _M + "oled_mod.h", "actuators_ui",
        lib_deps=[
            "adafruit/Adafruit SSD1306@^2.5.13",
            "adafruit/Adafruit GFX Library@^1.11.11",
            "adafruit/Adafruit BusIO@^1.16.2",
        ],
        optional=["oled_sda", "oled_scl", "oled_addr", "oled_refresh_ms"],
        pin_type="i2c",
        description="I2C status display with a 1 s refresh throttle.",
        notes="Falls back to the board default_i2c pins when omitted.",
    ),
    feat(
        "tft", "TFT SPI Display (ST7735/ILI9341)", "FEATURE_TFT",
        _M + "tft_mod.h", "actuators_ui",
        lib_deps=[
            "adafruit/Adafruit ST7735 and ST7789 Library@^1.10.4",
            "adafruit/Adafruit GFX Library@^1.11.11",
            "adafruit/Adafruit BusIO@^1.16.2",
        ],
        config_fields=["tft_cs_pin", "tft_dc_pin"],
        optional=["tft_rst_pin", "tft_sck_pin", "tft_mosi_pin", "tft_bl_pin"],
        pin_type="spi",
        description="SPI TFT status panel driven by hardware SPI.",
        notes="SCK/MOSI default to the board's SPI pins when omitted.",
    ),

    # ---------------------------------------------------------------- #
    # System
    # ---------------------------------------------------------------- #
    feat(
        "ota", "ArduinoOTA Updates", "FEATURE_OTA",
        _M + "ota_mod.h", "system",
        requires=["wifi"],
        config_fields=["ota_hostname", "ota_password"],
        optional=["ota_port"],
        partition="ota",
        description="Network firmware updates with progress/error logging.",
        notes="Forces the dual-slot min_spiffs.csv partition table.",
    ),
    feat(
        "deep_sleep", "Deep Sleep Scheduler", "FEATURE_DEEP_SLEEP",
        _M + "deep_sleep_mod.h", "system",
        optional=["deep_sleep_seconds", "deep_sleep_wake_pin"],
        description="Timed and pin-wake deep sleep between sample cycles.",
        notes="ESP8266 has no pin-wake; only the timer wake source is used there.",
    ),
    feat(
        "sd_logger", "SD Card Logger", "FEATURE_SD_LOGGER",
        _M + "sd_logger_mod.h", "system",
        config_fields=["sd_cs_pin"],
        optional=["sd_sck_pin", "sd_miso_pin", "sd_mosi_pin", "sd_log_interval_ms"],
        pin_type="spi",
        description="Appends CSV telemetry rows to an SD card on an interval.",
        notes="Uses the Arduino SD library bundled with both cores.",
    ),
]
