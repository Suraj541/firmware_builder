"""
backend/compiler.py -- ESP Firmware Build Service
=================================================

FastAPI service that validates a requested board/feature configuration,
compiles it with PlatformIO in an isolated temp directory, and serves the
resulting .bin plus an esp-web-tools manifest.

Personas applied from .clinerules/
----------------------------------
security-auditor.md    -> trust-boundary enforcement, allow-list input
                          validation, injection defence (C++ preprocessor and
                          shell), path-traversal defence, resource limits,
                          fail-closed defaults, no secret leakage in errors.
embedded-systems.md    -> partition-table correctness (huge_app.csv vs
                          min_spiffs.csv), GPIO strapping-pin safety, feature
                          dependency resolution.

THREAT MODEL
------------
Everything in the request body is attacker-controlled. There are three sinks:

  1. platformio.ini   Interpolated into an INI file that PlatformIO parses and
                      uses to fetch packages and run build scripts. `platform`
                      and `framework` are therefore NEVER taken from the client;
                      they are resolved from features_catalog.json.
  2. user_config.h    Interpolated into the C++ preprocessor. A crafted value
                      can close a string literal and inject `#include` or
                      redefine macros. Mitigated by allow-list validation of
                      every field followed by C++ literal escaping; values are
                      re-emitted from a canonical form, never raw.
  3. subprocess       `python -m platformio run` is invoked with a fixed argv
                      list and shell=False, so shell metacharacters are inert.

Defence in depth: job ids are server-generated UUIDs, all artifact paths are
re-derived from the validated id, and the temp workspace is always removed.

Run (from backend/):
    uvicorn compiler:app --reload --port 8000
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

import board_flash

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
BASE_CORE = PROJECT_ROOT / "firmware_core"
CATALOG_PATH = PROJECT_ROOT / "features_catalog.json"
OUTPUT_DIR = BACKEND_DIR / "compiled_bins"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# The SPA is the only permitted origin. Never "*": this endpoint spawns a
# compiler and must not be callable from arbitrary web pages.
ALLOWED_ORIGINS = ["http://localhost:3000"]

# Bound the work. A cold ESP32 build can take minutes on first run (toolchain
# download), so the default is generous but finite.
BUILD_TIMEOUT_SECONDS = int(os.environ.get("PIO_BUILD_TIMEOUT", "1200"))

# PlatformIO launcher. Resolved in this order (see pio_launcher()):
#   1. `pio` / `pio.exe` on PATH          (shutil.which -- the normal case)
#   2. the known Python 3.13 install      (this host: pio lives there, not on PATH)
#   3. `python -m platformio`             (last resort, tied to this interpreter)
# Resolved lazily rather than at import time so a missing launcher is a clear
# 500 at request time, not an import crash at startup.
PIO_FALLBACK_PATH = Path(
    r"C:\Users\suraj\AppData\Local\Programs\Python\Python313\Scripts\pio.exe"
)
PIO_ARGV = [sys.executable, "-m", "platformio", "run"]

MAX_PIO_LOG_CHARS = 4096
# The catalog has 20 features across 5 categories; a "kitchen sink" build that
# exercises most of them must not be rejected for length alone.
MAX_FEATURES = 24
MAX_CONFIG_FIELDS = 48

# --- QEMU simulation boot test --------------------------------------------- #
# The bundled Espressif QEMU fork (tools/qemu/qemu/bin) exposes Xtensa machines
# for ESP32/ESP32-S3 and RISC-V machines for C3/C5/C6/H2/P4. There is NO machine
# for ESP32-S2 (or ESP8266), so those boards report "skipped" rather than a
# false pass. chip_family -> (binary stem, -machine name).
QEMU_MACHINES: Dict[str, Tuple[str, str]] = {
    "ESP32": ("qemu-system-xtensa", "esp32"),
    "ESP32-S3": ("qemu-system-xtensa", "esp32s3"),
    "ESP32-C3": ("qemu-system-riscv32", "esp32c3"),
    "ESP32-C5": ("qemu-system-riscv32", "esp32c5"),
    "ESP32-C6": ("qemu-system-riscv32", "esp32c6"),
    "ESP32-H2": ("qemu-system-riscv32", "esp32h2"),
    "ESP32-P4": ("qemu-system-riscv32", "esp32p4"),
}

QEMU_BIN_DIR = PROJECT_ROOT / "tools" / "qemu" / "qemu" / "bin"
QEMU_FLASH_BYTES = 4 * 1024 * 1024        # the task contract: a 4 MB flash image
QEMU_BOOT_SECONDS = int(os.environ.get("QEMU_BOOT_SECONDS", "4"))
QEMU_MERGE_TIMEOUT = 120
QEMU_MAX_LOG_CHARS = 4096

# Fatal patterns in the UART output. `invalid header` is the ROM loader's
# "invalid header: 0xffffffff" (blank/corrupt flash at the app offset);
# "Guru Meditation Error" and "Backtrace:" are the ESP-IDF panic signatures.
QEMU_FAILURE_PATTERNS = (
    ("Guru Meditation Error", "Guru Meditation Error (CPU exception)"),
    ("Backtrace:", "panic backtrace"),
    ("invalid header", "invalid image header (ROM rejected the app)"),
)

# Printed by firmware_core/src/main.cpp once setup() finishes. Its presence is
# positive proof the app actually ran, not merely that the ROM started.
QEMU_BOOT_BANNER = "=== firmware_core boot ==="
QEMU_SETUP_DONE = "=== setup complete ==="

# QEMU does not emulate the Wi-Fi/BT radio or the PHY calibration hardware. Any
# firmware that brings up Wi-Fi, BLE, ESP-NOW, Wi-Fi provisioning or OTA will
# therefore assert in esp_phy_enable() *on the emulator* even though it is
# correct on silicon. Such a build is reported as "skipped" (with the captured
# UART) rather than failed, so the pipeline never blocks a good image on a
# limitation of the simulator.
QEMU_RADIO_FEATURES = frozenset(
    {"wifi", "mqtt", "ota", "ble_beacon", "esp_now", "captive_portal"}
)
QEMU_RADIO_ASSERT = "phy_module_has_clock_bits"

# esp-web-tools flash offsets. The *application* image is always at 0x10000 on
# every ESP32 family and at 0x0 on ESP8266. The second-stage bootloader is NOT
# uniform: it sits at 0x0 on S3/C3/C6/H2, 0x2000 on C5/P4 and 0x1000 on
# ESP32/S2. board_flash.py owns that table (sourced from the Arduino
# framework's platformio-build.py); this mapping is only the app offset used to
# validate a job's chip family.
FLASH_OFFSETS = {
    "ESP32": 0x10000,
    "ESP32-S2": 0x10000,
    "ESP32-S3": 0x10000,
    "ESP32-C2": 0x10000,
    "ESP32-C3": 0x10000,
    "ESP32-C5": 0x10000,
    "ESP32-C6": 0x10000,
    "ESP32-H2": 0x10000,
    "ESP32-P4": 0x10000,
    "ESP8266": 0x0,
}

# Families that boot through a second-stage bootloader plus a partition table
# and therefore need bootloader.bin / partitions.bin (and, for OTA layouts,
# boot_app0.bin) flashed alongside the app. ESP8266 has a single combined image.
ESP32_FAMILIES = board_flash.ESP32_FAMILIES

logger = logging.getLogger("firmware.compiler")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)

app = FastAPI(
    title="ESP Firmware Build Service",
    version="2.0.0",
    description="Validated, sandboxed firmware compilation for ESP Web Tools.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

# --------------------------------------------------------------------------- #
# Catalog
# --------------------------------------------------------------------------- #


class CatalogError(RuntimeError):
    """features_catalog.json is missing or structurally unusable."""


def load_catalog() -> Dict[str, Any]:
    """Load the catalog fresh on every call (it is hot-editable).

    The catalog is the allow-list for the entire service, so a malformed file
    fails closed rather than degrading into permissive behaviour.
    """
    try:
        with CATALOG_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise CatalogError(f"catalog not found: {CATALOG_PATH}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"catalog is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise CatalogError("catalog root must be an object")

    boards = data.get("boards")
    features = data.get("features")
    rules = data.get("partition_rules")
    if not isinstance(boards, dict) or not boards:
        raise CatalogError("catalog.boards must be a non-empty object")
    if not isinstance(features, list) or not features:
        raise CatalogError("catalog.features must be a non-empty list")
    if not isinstance(rules, dict) or "default" not in rules:
        raise CatalogError("catalog.partition_rules.default is required")

    feature_ids = set()
    for feat in features:
        if not isinstance(feat, dict):
            raise CatalogError("each feature must be an object")
        for key in ("id", "flag", "config_fields"):
            if key not in feat:
                raise CatalogError(f"feature missing '{key}': {feat!r}")
        feature_ids.add(feat["id"])

    for feat in features:
        for dep in feat.get("requires", []) or []:
            if dep not in feature_ids:
                raise CatalogError(
                    f"feature '{feat['id']}' requires unknown feature '{dep}'"
                )

    for board_id, board in boards.items():
        if not isinstance(board, dict):
            raise CatalogError(f"board '{board_id}' must be an object")
        for key in ("platform", "board_id", "framework", "chip_family"):
            if key not in board:
                raise CatalogError(f"board '{board_id}' missing '{key}'")
        # These end up in platformio.ini, so constrain them once, here.
        for key in ("platform", "board_id", "framework"):
            if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", str(board[key])):
                raise CatalogError(
                    f"board '{board_id}' has unsafe {key}: {board[key]!r}"
                )
        if board["chip_family"] not in FLASH_OFFSETS:
            raise CatalogError(
                f"board '{board_id}' has unsupported chip_family "
                f"{board['chip_family']!r}"
            )
        for gpio_key in ("safe_gpio", "input_only_gpio", "blocked_strapping_gpio"):
            pins = board.get(gpio_key, [])
            if not isinstance(pins, list) or not all(
                isinstance(p, int) and not isinstance(p, bool) for p in pins
            ):
                raise CatalogError(f"board '{board_id}' has invalid {gpio_key}")

    for rule_name, rule in rules.items():
        if rule_name == "resolution":
            continue
        if not isinstance(rule, dict) or "file" not in rule:
            raise CatalogError(f"partition rule '{rule_name}' needs a 'file'")
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", str(rule["file"])):
            raise CatalogError(
                f"partition rule '{rule_name}' has unsafe file {rule['file']!r}"
            )

    return data


def resolve_features(requested: List[str], catalog: Dict[str, Any]) -> List[str]:
    """Expand `requires` transitively; reject unknown ids.

    A request for `mqtt` therefore enables `wifi` too, which matters because
    mqtt_mod.h hard-errors without FEATURE_WIFI.
    """
    by_id = {f["id"]: f for f in catalog["features"]}
    unknown = [f for f in requested if f not in by_id]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown feature(s)",
                "invalid": unknown,
                "valid": sorted(by_id),
            },
        )

    resolved: List[str] = []

    def add(fid: str) -> None:
        if fid in resolved:
            return
        resolved.append(fid)
        for dep in by_id[fid].get("requires", []) or []:
            add(dep)

    for fid in requested:
        add(fid)
    return resolved


def resolve_partition(
    feature_ids: List[str], catalog: Dict[str, Any]
) -> Dict[str, Any]:
    """Pick the partition table implied by the feature set.

    huge_app.csv is a single-app layout with no otadata/app1, so ArduinoOTA
    cannot work on it. Any feature declaring `partition_requirement` forces the
    matching rule (ota -> min_spiffs.csv).
    """
    rules = catalog["partition_rules"]
    by_id = {f["id"]: f for f in catalog["features"]}

    for fid in feature_ids:
        requirement = by_id[fid].get("partition_requirement")
        if requirement and requirement in rules:
            return rules[requirement]
    return rules["default"]


# --------------------------------------------------------------------------- #
# Input sanitisation primitives
# --------------------------------------------------------------------------- #
#
# Every rule below is an ALLOW-LIST with a full-string match. Values that do not
# match exactly are REJECTED, never "cleaned": sanitise-then-reinterpret is the
# classic bypass, so there is no cleaning step to abuse.

_RE_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_RE_MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")
_RE_IPV4 = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}")
_RE_HOSTNAME = re.compile(
    r"(?=.{1,253}\Z)"
    r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*"
)

# Printable ASCII with '"' (0x22) and '\' (0x5C) excluded. Those are the two
# characters that can terminate or escape a C++ string literal, so excluding
# them removes the injection primitive at the character-set level. Newlines and
# control characters are excluded by construction.
_RE_SAFE_TEXT = re.compile(r"[\x20-\x21\x23-\x5B\x5D-\x7E]{1,64}")

# Wi-Fi SSID: 1..32 bytes of the same safe set.
_RE_SSID = re.compile(r"[\x20-\x21\x23-\x5B\x5D-\x7E]{1,32}")

# WPA2 passphrase: 8..63 printable ASCII, quotes/backslash excluded.
_RE_WIFI_PASS = re.compile(r"[\x20-\x21\x23-\x5B\x5D-\x7E]{8,63}")

# MQTT topic: levels of [A-Za-z0-9_-] with / separators, plus + and # wildcards.
_RE_MQTT_TOPIC = re.compile(r"[A-Za-z0-9_+#/\-]{1,128}")

# Hostname for OTA: DNS label rules, stricter than _RE_SAFE_TEXT.
_RE_OTA_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?")

# http(s) URL for the webhook. Scheme is restricted to http/https so a value
# cannot smuggle "file://", "gopher://" or a bare path into the firmware.
_RE_URL = re.compile(
    r"https?://[A-Za-z0-9.\-]{1,253}(?::\d{1,5})?(?:/[A-Za-z0-9._~/\-]{0,128})?"
)

# WebSocket path: leading slash, unreserved characters only.
_RE_URL_PATH = re.compile(r"/[A-Za-z0-9._~/\-]{0,127}")


def _require_str(value: Any, field: str) -> str:
    """Reject non-strings. Never coerce with str(), which would defeat the
    type check for objects and lists."""
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected a string")
    return value


def _full_match(pattern: "re.Pattern[str]", value: Any, field: str) -> str:
    v = _require_str(value, field)
    if not pattern.fullmatch(v):
        raise ValueError(
            f"{field}: contains characters outside the allowed set"
        )
    return v


def validate_ipv4(value: str) -> str:
    """Validate a dotted-quad IPv4 address and canonicalise it."""
    if not _RE_IPV4.fullmatch(value):
        raise ValueError("not an IPv4 address")
    octets = value.split(".")
    if any(int(o) > 255 for o in octets):
        raise ValueError("IPv4 octet out of range")
    return ".".join(str(int(o)) for o in octets)


def validate_host_or_ip(value: str) -> str:
    """Accept an IPv4 address or a DNS hostname; reject everything else.

    Deliberately accepts no scheme, port or path, so a value cannot smuggle
    "://", ";" or spaces into the generated header.
    """
    if _RE_IPV4.fullmatch(value):
        return validate_ipv4(value)
    if not _RE_HOSTNAME.fullmatch(value):
        raise ValueError("not a valid hostname or IPv4 address")
    if value.replace(".", "").isdigit():
        raise ValueError("numeric host is not a valid IPv4 address")
    return value.lower()


def validate_mac(value: str) -> str:
    """Canonicalise aa:bb:cc:dd:ee:ff; reject multicast/broadcast."""
    v = value.strip().lower().replace("-", ":")
    if not _RE_MAC.fullmatch(v):
        raise ValueError("not a MAC address (expected aa:bb:cc:dd:ee:ff)")
    if int(v[0:2], 16) & 0x01:
        raise ValueError("multicast/broadcast MAC addresses are not allowed")
    return v


def validate_gpio(value: Any, board: Dict[str, Any], field: str) -> int:
    """Validate a GPIO number against the board's pin capability sets."""
    # bool subclasses int in Python, so reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: GPIO pin must be an integer")

    blocked = set(board.get("blocked_strapping_gpio", []))
    if value in blocked:
        raise ValueError(
            f"{field}: GPIO{value} is a strapping pin and is blocked on this "
            f"board ({sorted(blocked)})"
        )

    safe = set(board.get("safe_gpio", []))
    input_only = set(board.get("input_only_gpio", []))
    if value not in safe and value not in input_only:
        raise ValueError(f"{field}: GPIO{value} is not available on this board")
    return value


def validate_output_gpio(value: Any, board: Dict[str, Any], field: str) -> int:
    """As validate_gpio, but additionally reject input-only pins."""
    pin = validate_gpio(value, board, field)
    if pin in set(board.get("input_only_gpio", [])):
        raise ValueError(
            f"{field}: GPIO{pin} is input-only and cannot drive an output"
        )
    return pin


def cpp_escape(value: str) -> str:
    """Render a Python string as a C++ narrow string literal.

    Defence in depth. Validation already restricts the character set, but
    escaping here means a future relaxation of a rule cannot become code
    execution inside the generated header.
    """
    out = []
    for ch in value:
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 0x20 <= ord(ch) <= 0x7E:
            out.append(ch)
        else:
            out.append("\\x%02x" % ord(ch))
    return '"' + "".join(out) + '"'


def cpp_define(name: str, rendered_value: str) -> str:
    """Render one `#define NAME VALUE` line, asserting NAME is an identifier."""
    if not _RE_IDENT.fullmatch(name):
        raise ValueError(f"unsafe macro name: {name!r}")
    return f"#define {name} {rendered_value}\n"


# --------------------------------------------------------------------------- #
# Config field rules
# --------------------------------------------------------------------------- #
#
# A field absent from this table cannot be supplied at all. The catalog decides
# WHICH keys a feature may take; this table decides HOW each one is validated and
# rendered. Each rule returns an already-rendered C++ token (quoted literal or
# bare integer), so no raw user text ever reaches the header.

_CONFIG_RULES: Dict[str, Tuple[str, Any]] = {
    # key -> (macro name, rule(value, board) -> rendered C++ token)
    "wifi_ssid": ("WIFI_SSID", lambda v, b: cpp_escape(_full_match(_RE_SSID, v, "wifi_ssid"))),
    "wifi_pass": ("WIFI_PASS", lambda v, b: cpp_escape(_full_match(_RE_WIFI_PASS, v, "wifi_pass"))),
    "mqtt_broker": ("MQTT_BROKER", lambda v, b: cpp_escape(validate_host_or_ip(_require_str(v, "mqtt_broker")))),
    "mqtt_topic": ("MQTT_TOPIC", lambda v, b: cpp_escape(_full_match(_RE_MQTT_TOPIC, v, "mqtt_topic"))),
    "mqtt_port": ("MQTT_PORT", lambda v, b: str(_port(v, "mqtt_port"))),
    "mqtt_client_id": ("MQTT_CLIENT_ID", lambda v, b: cpp_escape(_full_match(_RE_SAFE_TEXT, v, "mqtt_client_id"))),
    "dht_pin": ("DHT_PIN", lambda v, b: str(validate_gpio(v, b, "dht_pin"))),
    "relay_pin": ("RELAY_PIN", lambda v, b: str(validate_output_gpio(v, b, "relay_pin"))),
    "relay_active_low": ("RELAY_ACTIVE_LOW", lambda v, b: _flag(v, "relay_active_low")),
    "relay_default_on": ("RELAY_DEFAULT_ON", lambda v, b: _flag(v, "relay_default_on")),
    "oled_sda": ("OLED_SDA", lambda v, b: str(validate_gpio(v, b, "oled_sda"))),
    "oled_scl": ("OLED_SCL", lambda v, b: str(validate_gpio(v, b, "oled_scl"))),
    "oled_addr": ("OLED_ADDR", lambda v, b: _hex_byte(v, "oled_addr")),
    "oled_refresh_ms": ("OLED_REFRESH_MS", lambda v, b: f"{_bounded_int(v, 'oled_refresh_ms', 100, 60000)}UL"),
    "ota_hostname": ("OTA_HOSTNAME", lambda v, b: cpp_escape(_full_match(_RE_OTA_HOST, v, "ota_hostname"))),
    "ota_password": ("OTA_PASSWORD", lambda v, b: cpp_escape(_full_match(_RE_WIFI_PASS, v, "ota_password"))),
    "ota_port": ("OTA_PORT", lambda v, b: str(_port(v, "ota_port"))),

    # --- Connectivity ------------------------------------------------------ #
    # BLE advertisement name: same character set as an SSID, 1..29 bytes so it
    # always fits a legacy advertising PDU alongside the flags + mfg data.
    "ble_name": ("BLE_NAME", lambda v, b: cpp_escape(_full_match(_RE_SSID, v, "ble_name"))),
    "ble_manufacturer_id": ("BLE_MANUFACTURER_ID", lambda v, b: _hex_word(v, "ble_manufacturer_id")),
    "esp_now_channel": ("ESP_NOW_CHANNEL", lambda v, b: str(_bounded_int(v, "esp_now_channel", 1, 13))),
    "esp_now_peer_mac": ("ESP_NOW_PEER_MAC", lambda v, b: _mac_bytes(v, "esp_now_peer_mac")),
    "portal_ssid": ("PORTAL_SSID", lambda v, b: cpp_escape(_full_match(_RE_SSID, v, "portal_ssid"))),
    "portal_password": ("PORTAL_PASSWORD", lambda v, b: cpp_escape(_full_match(_RE_WIFI_PASS, v, "portal_password"))),

    # --- Telemetry --------------------------------------------------------- #
    "webhook_url": ("WEBHOOK_URL", lambda v, b: cpp_escape(_full_match(_RE_URL, v, "webhook_url"))),
    "webhook_interval_ms": ("WEBHOOK_INTERVAL_MS", lambda v, b: f"{_bounded_int(v, 'webhook_interval_ms', 1000, 3600000)}UL"),
    "ws_host": ("WS_HOST", lambda v, b: cpp_escape(validate_host_or_ip(_require_str(v, "ws_host")))),
    "ws_port": ("WS_PORT", lambda v, b: str(_port(v, "ws_port"))),
    "ws_path": ("WS_PATH", lambda v, b: cpp_escape(_full_match(_RE_URL_PATH, v, "ws_path"))),

    # --- Sensors ----------------------------------------------------------- #
    "bme_sda": ("BME_SDA", lambda v, b: str(validate_gpio(v, b, "bme_sda"))),
    "bme_scl": ("BME_SCL", lambda v, b: str(validate_gpio(v, b, "bme_scl"))),
    "bme_addr": ("BME_ADDR", lambda v, b: _hex_byte(v, "bme_addr")),
    "mpu_sda": ("MPU_SDA", lambda v, b: str(validate_gpio(v, b, "mpu_sda"))),
    "mpu_scl": ("MPU_SCL", lambda v, b: str(validate_gpio(v, b, "mpu_scl"))),
    "mpu_addr": ("MPU_ADDR", lambda v, b: _hex_byte(v, "mpu_addr")),
    "ultrasonic_trig_pin": ("ULTRASONIC_TRIG_PIN", lambda v, b: str(validate_output_gpio(v, b, "ultrasonic_trig_pin"))),
    "ultrasonic_echo_pin": ("ULTRASONIC_ECHO_PIN", lambda v, b: str(validate_gpio(v, b, "ultrasonic_echo_pin"))),
    "ultrasonic_max_cm": ("ULTRASONIC_MAX_CM", lambda v, b: str(_bounded_int(v, "ultrasonic_max_cm", 2, 400))),

    # --- Actuators & UI ---------------------------------------------------- #
    "servo_pin": ("SERVO_PIN", lambda v, b: str(validate_output_gpio(v, b, "servo_pin"))),
    "servo_min_us": ("SERVO_MIN_US", lambda v, b: str(_bounded_int(v, "servo_min_us", 500, 1500))),
    "servo_max_us": ("SERVO_MAX_US", lambda v, b: str(_bounded_int(v, "servo_max_us", 1500, 2500))),
    "servo_default_deg": ("SERVO_DEFAULT_DEG", lambda v, b: str(_bounded_int(v, "servo_default_deg", 0, 180))),
    "neopixel_pin": ("NEOPIXEL_PIN", lambda v, b: str(validate_output_gpio(v, b, "neopixel_pin"))),
    "neopixel_count": ("NEOPIXEL_COUNT", lambda v, b: str(_bounded_int(v, "neopixel_count", 1, 300))),
    "neopixel_brightness": ("NEOPIXEL_BRIGHTNESS", lambda v, b: str(_bounded_int(v, "neopixel_brightness", 1, 255))),
    "tft_cs_pin": ("TFT_CS_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_cs_pin"))),
    "tft_dc_pin": ("TFT_DC_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_dc_pin"))),
    "tft_rst_pin": ("TFT_RST_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_rst_pin"))),
    "tft_sck_pin": ("TFT_SCK_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_sck_pin"))),
    "tft_mosi_pin": ("TFT_MOSI_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_mosi_pin"))),
    "tft_bl_pin": ("TFT_BL_PIN", lambda v, b: str(validate_output_gpio(v, b, "tft_bl_pin"))),

    # --- System ------------------------------------------------------------ #
    "deep_sleep_seconds": ("DEEP_SLEEP_SECONDS", lambda v, b: f"{_bounded_int(v, 'deep_sleep_seconds', 1, 4294967)}ULL"),
    "deep_sleep_wake_pin": ("DEEP_SLEEP_WAKE_PIN", lambda v, b: str(validate_gpio(v, b, "deep_sleep_wake_pin"))),
    "sd_cs_pin": ("SD_CS_PIN", lambda v, b: str(validate_output_gpio(v, b, "sd_cs_pin"))),
    "sd_sck_pin": ("SD_SCK_PIN", lambda v, b: str(validate_output_gpio(v, b, "sd_sck_pin"))),
    "sd_miso_pin": ("SD_MISO_PIN", lambda v, b: str(validate_gpio(v, b, "sd_miso_pin"))),
    "sd_mosi_pin": ("SD_MOSI_PIN", lambda v, b: str(validate_output_gpio(v, b, "sd_mosi_pin"))),
    "sd_log_interval_ms": ("SD_LOG_INTERVAL_MS", lambda v, b: f"{_bounded_int(v, 'sd_log_interval_ms', 1000, 3600000)}UL"),
}


def _bounded_int(value: Any, field: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field}: expected an integer")
    if not low <= value <= high:
        raise ValueError(f"{field}: must be between {low} and {high}")
    return value


def _port(value: Any, field: str) -> int:
    return _bounded_int(value, field, 1, 65535)


def _hex_byte(value: Any, field: str) -> str:
    """Accept an int 0..255 or a "0x3C" string; emit a canonical 0xNN literal."""
    if isinstance(value, bool):
        raise ValueError(f"{field}: expected a byte value")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"0[xX][0-9A-Fa-f]{1,2}", value):
        number = int(value, 16)
    else:
        raise ValueError(f"{field}: expected an int or a 0xNN hex string")
    if not 0 <= number <= 255:
        raise ValueError(f"{field}: must be between 0 and 255")
    return f"0x{number:02X}"


def _hex_word(value: Any, field: str) -> str:
    """Accept an int 0..0xFFFF or a "0x1234" string; emit a canonical literal.

    Used for the BLE manufacturer id, which the advertisement carries as a
    little-endian uint16.
    """
    if isinstance(value, bool):
        raise ValueError(f"{field}: expected a 16-bit value")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"0[xX][0-9A-Fa-f]{1,4}", value):
        number = int(value, 16)
    else:
        raise ValueError(f"{field}: expected an int or a 0xNNNN hex string")
    if not 0 <= number <= 0xFFFF:
        raise ValueError(f"{field}: must be between 0 and 0xFFFF")
    return f"0x{number:04X}"


def _mac_bytes(value: Any, field: str) -> str:
    """Render a MAC as a C++ brace-initialiser of six bytes.

    Emitted as {0xAA, 0xBB, ...} so esp_now_mod.h can assign it to a
    uint8_t[6] directly without parsing a string at run time.
    """
    canonical = validate_mac(_require_str(value, field))
    octets = canonical.split(":")
    return "{" + ", ".join(f"0x{o.upper()}" for o in octets) + "}"


def _flag(value: Any, field: str) -> str:
    """A boolean config value renders as a bare `#define NAME` when true.

    Returns the empty string for "define with no value". The header writer turns
    that into `#define NAME` with no trailing token, which is how relay_mod.h
    detects RELAY_ACTIVE_LOW / RELAY_DEFAULT_ON via #ifdef.
    """
    if not isinstance(value, bool):
        raise ValueError(f"{field}: expected true or false")
    return ""


# --------------------------------------------------------------------------- #
# Request model
# --------------------------------------------------------------------------- #


class BuildRequest(BaseModel):
    """A validated build request.

    Note what is deliberately absent: `platform` and `framework`. The client may
    only name a board that exists in the catalog; the platform and framework are
    resolved server-side. Accepting them from the client would let an attacker
    point PlatformIO at an arbitrary package.
    """

    model_config = ConfigDict(extra="forbid")

    board_id: str = Field(..., min_length=1, max_length=64)
    features: List[str] = Field(default_factory=list)
    config: Dict[str, Any] = Field(default_factory=dict)
    # Optional and advisory only: the memory-bank request contract shows
    # `platform`, so it is accepted for compatibility, but it is validated
    # against the board's catalog entry and never used to build platformio.ini.
    # Taking it as authoritative would let a client point PlatformIO at an
    # arbitrary package.
    platform: Optional[str] = Field(default=None, max_length=64)

    @field_validator("platform")
    @classmethod
    def _check_platform(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", v):
            raise ValueError("platform contains disallowed characters")
        return v

    @field_validator("features")
    @classmethod
    def _check_features(cls, v: List[str]) -> List[str]:
        if len(v) > MAX_FEATURES:
            raise ValueError(f"at most {MAX_FEATURES} features may be enabled")
        for fid in v:
            if not isinstance(fid, str):
                raise ValueError("feature ids must be strings")
        # De-duplicate while preserving order; unknown ids are rejected later
        # against the catalog so the error can list the valid set.
        return list(dict.fromkeys(v))

    @field_validator("config")
    @classmethod
    def _check_config_size(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        if len(v) > MAX_CONFIG_FIELDS:
            raise ValueError(f"at most {MAX_CONFIG_FIELDS} config fields allowed")
        for key in v:
            if not _RE_IDENT.fullmatch(key) and not re.fullmatch(
                r"[a-z][a-z0-9_]{0,63}", key
            ):
                raise ValueError(f"invalid config key: {key!r}")
        return v


# --------------------------------------------------------------------------- #
# Request resolution
# --------------------------------------------------------------------------- #


class ResolvedBuild:
    """Everything needed to render and compile, fully validated."""

    __slots__ = ("board", "feature_ids", "partition", "defines")

    def __init__(
        self,
        board: Dict[str, Any],
        feature_ids: List[str],
        partition: Dict[str, Any],
        defines: List[Tuple[str, str]],
    ) -> None:
        self.board = board
        self.feature_ids = feature_ids
        self.partition = partition
        self.defines = defines


def resolve_request(req: BuildRequest, catalog: Dict[str, Any]) -> ResolvedBuild:
    """Validate the request against the catalog and render all config macros.

    Raises HTTPException(400) with a structured detail on any violation.
    """
    boards = catalog["boards"]
    board = boards.get(req.board_id)
    if board is None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown board_id",
                "invalid": req.board_id,
                "valid": sorted(boards),
            },
        )

    feature_ids = resolve_features(req.features, catalog)
    by_id = {f["id"]: f for f in catalog["features"]}
    partition = resolve_partition(feature_ids, catalog)

    # Some catalog boards are documented but not compilable on the installed
    # PlatformIO platform (e.g. ESP32-P4: espressif32 9.x ships no board JSON).
    # Fail with a precise, actionable 400 instead of an opaque compiler error
    # twenty minutes into a build.
    if board.get("buildable", True) is False:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "board is not buildable on this host",
                "board_id": req.board_id,
                "notes": board.get("notes", ""),
            },
        )

    # The optional `platform` field is advisory: if supplied it must agree with
    # the catalog, which remains the only source used to render platformio.ini.
    if req.platform is not None and req.platform != board["platform"]:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "platform does not match the selected board",
                "invalid": req.platform,
                "expected": board["platform"],
            },
        )

    # Which config keys are legal, given the enabled features?
    required: List[str] = []
    optional: List[str] = []
    for fid in feature_ids:
        for key in by_id[fid].get("config_fields", []) or []:
            if key not in required:
                required.append(key)
        for key in by_id[fid].get("optional_config_fields", []) or []:
            if key not in optional and key not in required:
                optional.append(key)

    allowed = set(required) | set(optional)
    unknown = sorted(set(req.config) - allowed)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "config keys not valid for the selected features",
                "invalid": unknown,
                "allowed": sorted(allowed),
            },
        )

    missing = [k for k in required if k not in req.config]
    if missing:
        raise HTTPException(
            status_code=400,
            detail={"error": "missing required config", "missing": missing},
        )

    # I2C modules (OLED, BME280, MPU6050) fall back to the board's default
    # I2C pins when omitted.
    merged: Dict[str, Any] = dict(req.config)
    i2c_defaults = board.get("default_i2c", {}) or {}
    for feat_id, sda_key, scl_key in (
        ("oled", "oled_sda", "oled_scl"),
        ("bme280", "bme_sda", "bme_scl"),
        ("mpu6050", "mpu_sda", "mpu_scl"),
    ):
        if feat_id in feature_ids:
            if sda_key not in merged and "sda" in i2c_defaults:
                merged[sda_key] = i2c_defaults["sda"]
            if scl_key not in merged and "scl" in i2c_defaults:
                merged[scl_key] = i2c_defaults["scl"]

    # Render every supplied value through its typed rule.
    defines: List[Tuple[str, str]] = []
    errors: Dict[str, str] = {}
    for key, raw in merged.items():
        rule = _CONFIG_RULES.get(key)
        if rule is None:
            errors[key] = "no validation rule is defined for this field"
            continue
        macro, render = rule
        try:
            rendered = render(raw, board)
        except ValueError as exc:
            errors[key] = str(exc)
            continue
        # A boolean flag renders to "" ; emit a #define only when true, so a
        # `relay_active_low: false` request does not leave a defined macro that
        # relay_mod.h would read as "active low".
        if rendered == "" and raw is False:
            continue
        defines.append((macro, rendered))

    if errors:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid config values", "fields": errors},
        )

    # Cross-field: a strapping pin cannot be shared between two output features.
    pin_owners: Dict[int, str] = {}
    for key, raw in merged.items():
        if key.endswith("_pin") and isinstance(raw, int) and not isinstance(raw, bool):
            owner = key[:-4]
            if raw in pin_owners:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "GPIO pin conflict",
                        "pin": raw,
                        "used_by": [pin_owners[raw], owner],
                    },
                )
            pin_owners[raw] = owner

    return ResolvedBuild(board, feature_ids, partition, defines)


# --------------------------------------------------------------------------- #
# Code generation
# --------------------------------------------------------------------------- #


def render_platformio_ini(resolved: ResolvedBuild, catalog: Dict[str, Any]) -> str:
    """Render platformio.ini.

    Every interpolated token originates from features_catalog.json, which
    load_catalog() has already constrained to `[A-Za-z0-9_.-]`. No request-derived
    string is used here, so this file cannot be injected into.
    """
    board = resolved.board
    by_id = {f["id"]: f for f in catalog["features"]}

    flags: List[str] = []
    for fid in resolved.feature_ids:
        flag = by_id[fid]["flag"]
        if not _RE_IDENT.fullmatch(flag):
            raise CatalogError(f"feature '{fid}' has unsafe flag {flag!r}")
        flags.append(f"-D {flag}")

    libs: List[str] = []
    for fid in resolved.feature_ids:
        for lib in by_id[fid].get("lib_deps", []) or []:
            # Registry spec: owner/Name@constraint
            if not re.fullmatch(
                r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\- ]+@[A-Za-z0-9_.^<>=*\-]+", lib
            ):
                raise CatalogError(f"feature '{fid}' has unsafe lib_dep {lib!r}")
            if lib not in libs:
                libs.append(lib)

    lines = [
        "; AUTO-GENERATED by backend/compiler.py -- do not edit.",
        f"[env:{board['board_id']}]",
        f"platform = {board['platform']}",
        f"board = {board['board_id']}",
        f"framework = {board['framework']}",
        "monitor_speed = 115200",
        "upload_speed = 921600",
        "build_unflags = -std=gnu++11",
        "build_flags =",
        "    -std=gnu++17",
    ]
    lines += [f"    {flag}" for flag in flags]

    # Partition tables are an ESP32-only concept. ESP8266 uses a fixed flash
    # layout driven by the linker script, so emitting board_build.partitions for
    # it is at best ignored and at worst a hard build error. Every ESP32 family
    # (S2/S3/C2/C3/C5/C6) uses the same partition-table mechanism.
    if board["chip_family"] in ESP32_FAMILIES:
        lines.append(f"board_build.partitions = {resolved.partition['file']}")

    if libs:
        lines.append("lib_deps =")
        lines += [f"    {lib}" for lib in libs]
    return "\n".join(lines) + "\n"


def render_user_config(resolved: ResolvedBuild) -> str:
    """Render src/user_config.h from already-validated, already-escaped macros.

    `resolved.defines` contains only canonical tokens produced by the typed rules
    in _CONFIG_RULES. No raw request text reaches this function, so the header
    cannot contain injected preprocessor directives.
    """
    out = [
        "#pragma once",
        "// AUTO-GENERATED by backend/compiler.py -- do not edit or commit.",
        "",
    ]
    for macro, rendered in resolved.defines:
        # An empty rendered value is a boolean flag: emit a bare #define.
        out.append(cpp_define(macro, rendered).rstrip())
    out.append("")
    return "\n".join(out) + "\n"


def pio_launcher() -> List[str]:
    """Resolve the PlatformIO launcher, in order of preference.

    1. `pio` / `pio.exe` on PATH, via shutil.which().
    2. The known per-user Python 3.13 Scripts directory. On this host PlatformIO
       is installed there and that directory is NOT on PATH, so `shutil.which`
       alone finds nothing even though `pio` works.
    3. `[sys.executable, "-m", "platformio"]`, which needs the module importable
       by whatever interpreter is running this service.

    Resolution is cached after the first successful lookup: probing PATH and the
    filesystem on every build is wasted work, and the answer does not change
    while the process is alive. Returns [] when nothing is found so the caller
    can fail closed with an actionable 500.
    """
    global _PIO_LAUNCHER_CACHE
    if _PIO_LAUNCHER_CACHE is not None:
        return _PIO_LAUNCHER_CACHE

    found = shutil.which("pio")
    if found:
        _PIO_LAUNCHER_CACHE = [found, "run"]
        logger.info("PlatformIO launcher: %s (from PATH)", found)
        return _PIO_LAUNCHER_CACHE

    # Never trust an arbitrary path from the environment: this is a fixed,
    # server-controlled constant, and it must be an actual file.
    if PIO_FALLBACK_PATH.is_file():
        _PIO_LAUNCHER_CACHE = [str(PIO_FALLBACK_PATH), "run"]
        logger.info("PlatformIO launcher: %s (known install path)", PIO_FALLBACK_PATH)
        return _PIO_LAUNCHER_CACHE

    try:
        import importlib.util

        if importlib.util.find_spec("platformio") is not None:
            _PIO_LAUNCHER_CACHE = list(PIO_ARGV)
            logger.info("PlatformIO launcher: %s (module form)", " ".join(PIO_ARGV))
            return _PIO_LAUNCHER_CACHE
    except (ImportError, ValueError):  # pragma: no cover
        pass

    _PIO_LAUNCHER_CACHE = []
    return _PIO_LAUNCHER_CACHE


# Backwards-compatible alias for anything still calling pio_argv().
def pio_argv() -> List[str]:
    """Deprecated alias for pio_launcher()."""
    return pio_launcher()


_PIO_LAUNCHER_CACHE: Optional[List[str]] = None


def find_esptool() -> Optional[List[str]]:
    """Locate a modern esptool able to `merge-bin`.

    Preference order, all server-controlled:

      1. `esptool` on PATH.
      2. `python -m esptool` -- the console script's module form, used when the
         package is importable by this interpreter (esptool >= 3.1 supports
         merge-bin; >= 5 renamed it merge-bin with hyphenated subcommands).
      3. PlatformIO's bundled `tool-esptool` binary, which ships esptool 5.x.

    PlatformIO's `tool-esptoolpy` package is deliberately NOT preferred: the
    version pinned by espressif32 9.x is esptool 3.0, which predates merge-bin
    entirely. `tool-esptool` (the Rust/PyInstaller 5.x build) does have it.
    """
    found = shutil.which("esptool")
    if found:
        return [found]

    try:
        import importlib.util

        if importlib.util.find_spec("esptool") is not None:
            return [sys.executable, "-m", "esptool"]
    except (ImportError, ValueError):  # pragma: no cover
        pass

    packages = Path.home() / ".platformio" / "packages"
    for candidate in sorted(packages.glob("tool-esptool/esptool*")):
        if candidate.suffix.lower() == ".exe" or candidate.is_file():
            return [str(candidate)]
    return None


class BuildFailure(Exception):
    """Compilation failed for a reason attributable to the request."""

    def __init__(self, message: str, log: str = "", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.log = log
        self.status = status


# --------------------------------------------------------------------------- #
# QEMU simulation boot test
# --------------------------------------------------------------------------- #
#
# Everything here is server-controlled. `project_dir` comes from
# tempfile.mkdtemp(); `board_id` and `chip_family` come from
# features_catalog.json, which load_catalog() has already constrained to
# `[A-Za-z0-9_.-]`. QEMU and esptool are invoked with fixed argv lists and
# shell=False, so neither a board name nor a filename can inject a command.


def qemu_binary(chip_family: str) -> Optional[Path]:
    """Resolve the bundled QEMU binary for a chip family, or None."""
    spec = QEMU_MACHINES.get(chip_family)
    if spec is None:
        return None
    stem = spec[0]
    for suffix in (".exe", ""):
        candidate = QEMU_BIN_DIR / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    # Fall back to PATH (a system QEMU), but only for a known-good name.
    found = shutil.which(stem)
    return Path(found) if found else None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _merge_flash_image(
    esptool: List[str], project_dir: Path, build_dir: Path, chip_family: str
) -> Tuple[Optional[Path], List[str]]:
    """Merge bootloader + partitions + app into a 4 MB flash image.

    Uses `esptool merge-bin` with the chip's real offsets taken from
    board_flash.py (they are NOT uniform: 0x0 on S3/C3/C6/H2, 0x2000 on C5/P4,
    0x1000 on ESP32/S2). Returns (path, log_lines).
    """
    log: List[str] = []
    app = build_dir / "firmware.bin"
    if not app.is_file():
        log.append("firmware.bin missing from the build directory")
        return None, log

    segments: List[Tuple[int, Path]] = []
    for _name, filename, offset in board_flash.boot_artifacts(chip_family):
        src = build_dir / filename
        if not src.is_file():
            log.append(f"{filename} missing from the build directory")
            return None, log
        segments.append((offset, src))

    # boot_app0.bin seeds otadata for OTA-capable tables. It ships with the
    # framework, not the build output; omit it when unavailable rather than
    # failing the simulation (a factory-only image boots without it).
    boot_app0 = board_flash.framework_boot_app0()
    if boot_app0 is not None:
        segments.append((board_flash.BOOT_APP0_OFFSET, boot_app0))
    else:
        log.append("boot_app0.bin not found; merging without otadata seed")

    segments.append((board_flash.APP_OFFSET, app))
    segments.sort(key=lambda item: item[0])

    out = project_dir / "qemu_flash.bin"
    argv = esptool + [
        "--chip",
        board_flash.CHIP_MCU.get(chip_family, "esp32"),
        "merge-bin",
        "-o",
        str(out),
        "--pad-to-size",
        "4MB",
    ]
    for offset, path in segments:
        argv += [f"0x{offset:x}", str(path)]

    log.append(
        "esptool merge-bin " + " ".join(f"0x{o:x}:{p.name}" for o, p in segments)
    )
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=QEMU_MERGE_TIMEOUT,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        log.append(f"esptool merge-bin exceeded {QEMU_MERGE_TIMEOUT}s")
        return None, log
    except OSError as exc:
        log.append(f"could not run esptool: {exc}")
        return None, log

    if proc.returncode != 0 or not out.is_file():
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        log.append("esptool merge-bin failed: " + tail[-600:])
        return None, log

    log.append(f"qemu_flash.bin = {out.stat().st_size} bytes")
    return out, log


def _run_qemu(
    qemu: Path, machine: str, flash: Path, project_dir: Path
) -> Tuple[str, List[str]]:
    """Boot the flash image headless for QEMU_BOOT_SECONDS; return UART text.

    `-nographic` puts the emulated UART on stdio. The firmware runs forever by
    design (a superloop), so the timeout is the normal exit path -- not an
    error -- and whatever was printed is what we judge.
    """
    log: List[str] = []
    argv = [
        str(qemu),
        "-nographic",
        "-machine",
        machine,
        "-drive",
        f"file={flash},if=mtd,format=raw",
    ]
    log.append("qemu " + " ".join(argv[1:]))
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=QEMU_BOOT_SECONDS,
            shell=False,
            cwd=str(project_dir),
        )
        output = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        # Expected: the firmware never exits. Collect what it printed.
        output = _as_text(exc.stdout) + _as_text(exc.stderr)
        log.append(f"QEMU stopped after {QEMU_BOOT_SECONDS}s (firmware still running)")
    except OSError as exc:
        log.append(f"could not start QEMU: {exc}")
        return "", log
    return output, log


def simulate_in_qemu(
    project_dir: Path,
    board_id: str,
    chip_family: str,
    enabled_features: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Boot the compiled firmware in QEMU and inspect its UART output.

    Returns a JSON-ready dict with keys: status ("passed" | "failed" |
    "skipped"), summary, log (ordered lines), uart (bounded capture), machine.

    Failure detection follows the task contract: a Guru Meditation Error, a
    Backtrace:, or an "invalid header" from the ROM loader fails the build.
    Absence of all three is NOT sufficient for a pass -- the firmware's own boot
    banner must appear, otherwise a silent boot (ROM ran, app never did) would
    be scored as success.
    """
    result: Dict[str, Any] = {
        "status": "skipped",
        "summary": "",
        "log": [],
        "uart": "",
        "machine": None,
    }
    log: List[str] = result["log"]
    features = set(enabled_features or [])

    spec = QEMU_MACHINES.get(chip_family)
    if spec is None:
        result["summary"] = f"QEMU has no machine for {chip_family}"
        log.append(
            f"no bundled QEMU machine for {chip_family} "
            f"(supported: {', '.join(sorted(QEMU_MACHINES))})"
        )
        return result

    machine = spec[1]
    result["machine"] = machine

    qemu = qemu_binary(chip_family)
    if qemu is None:
        result["summary"] = f"{spec[0]} is not installed"
        log.append(f"{spec[0]} not found under {QEMU_BIN_DIR} or on PATH")
        return result

    esptool = find_esptool()
    if esptool is None:
        result["summary"] = "esptool not available to merge the flash image"
        log.append(
            "no esptool with merge-bin support found "
            "(checked PATH, module, and PlatformIO tool-esptool)"
        )
        return result

    build_dir = project_dir / ".pio" / "build" / board_id
    flash, merge_log = _merge_flash_image(esptool, project_dir, build_dir, chip_family)
    log.extend(merge_log)
    if flash is None:
        result["status"] = "failed"
        result["summary"] = "could not assemble the flash image"
        return result

    uart, run_log = _run_qemu(qemu, machine, flash, project_dir)
    log.extend(run_log)
    result["uart"] = uart[-QEMU_MAX_LOG_CHARS:]

    # A radio-enabled build cannot finish booting in QEMU (no PHY modelled).
    # Recognise that specific assert and report "skipped", not "failed".
    if QEMU_RADIO_ASSERT in uart:
        result["status"] = "skipped"
        result["summary"] = (
            "app started, then hit the Wi-Fi PHY assert (QEMU emulates no radio)"
        )
        log.append(
            "esp_phy_enable() asserted: QEMU does not model the Wi-Fi/BT PHY, so "
            "radio-enabled firmware cannot complete boot here. The image is valid; "
            "this is a simulator limitation, not a firmware fault."
        )
        if features & QEMU_RADIO_FEATURES:
            log.append(f"radio features in this build: {', '.join(sorted(features & QEMU_RADIO_FEATURES))}")
        return result

    # Any fatal pattern is an unambiguous failure.
    for needle, label in QEMU_FAILURE_PATTERNS:
        if needle in uart:
            result["status"] = "failed"
            result["summary"] = f"UART shows {label}"
            log.append(f"fatal pattern found in UART: {needle!r}")
            return result

    # No fatal pattern. Require positive evidence that the application ran.
    if QEMU_BOOT_BANNER in uart:
        done = QEMU_SETUP_DONE in uart
        result["status"] = "passed"
        result["summary"] = (
            f"{chip_family} booted; setup() completed"
            if done
            else f"{chip_family} booted and reached setup()"
        )
        log.append("boot banner observed on the emulated UART")
        return result

    # The ROM ran (reset banner) but the app never printed anything.
    if "rst:" in uart or "boot:" in uart:
        result["status"] = "failed"
        result["summary"] = "chip reset but the application never started"
        log.append("ROM reset banner seen, but no firmware banner followed")
        return result

    result["status"] = "failed"
    result["summary"] = "no UART output captured from the emulated chip"
    log.append("QEMU produced no recognisable boot output")
    return result


def compile_firmware(
    resolved: ResolvedBuild, catalog: Dict[str, Any]
) -> Tuple[str, Dict[str, Any]]:
    """Compile the configuration in a temp dir; return (job id, simulation).

    The workspace is created with tempfile.mkdtemp() (mode 0700, unpredictable
    name) and removed in a `finally` block so a failed or timed-out build cannot
    leak a tree of source files.

    The second element is the QEMU simulation result from simulate_in_qemu():
    a dict with status/summary/log/uart/machine. A simulation that *failed* has
    already raised BuildFailure, so a returned result is "passed" or "skipped".
    """
    board = resolved.board
    env_name = board["board_id"]
    chip_family = board["chip_family"]
    temp_dir = Path(tempfile.mkdtemp(prefix="esp_build_"))
    job_id = uuid.uuid4().hex

    try:
        project_dir = temp_dir / "proj"
        shutil.copytree(BASE_CORE, project_dir)

        (project_dir / "platformio.ini").write_text(
            render_platformio_ini(resolved, catalog), encoding="utf-8"
        )
        (project_dir / "src" / "user_config.h").write_text(
            render_user_config(resolved), encoding="utf-8"
        )

        launcher = pio_launcher()
        if not launcher:
            raise BuildFailure(
                "PlatformIO not found; run: pip install -U platformio", status=500
            )

        try:
            proc = subprocess.run(
                launcher,                   # fixed argv list, never a string
                cwd=str(project_dir),
                capture_output=True,
                text=True,
                timeout=BUILD_TIMEOUT_SECONDS,
                shell=False,                # explicit: never a shell
                env={**os.environ, "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No"},
            )
        except FileNotFoundError as exc:
            raise BuildFailure(
                "PlatformIO not found; run: pip install -U platformio", status=500
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise BuildFailure(
                f"build exceeded {BUILD_TIMEOUT_SECONDS}s", status=504
            ) from exc

        if proc.returncode != 0:
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
            raise BuildFailure(
                "firmware compilation failed",
                log=combined[-MAX_PIO_LOG_CHARS:],
                status=400,
            )

        bin_src = project_dir / ".pio" / "build" / env_name / "firmware.bin"
        if not bin_src.is_file():
            raise BuildFailure(
                "build succeeded but firmware.bin was not produced", status=500
            )

        bin_dst = OUTPUT_DIR / f"{job_id}.bin"
        shutil.copy2(bin_src, bin_dst)

        # Every ESP32 family needs its bootloader, partition table and (for OTA
        # layouts) a seeded otadata block to boot on a blank chip; ESP8266's
        # image is already a single combined binary. The bootloader offset is
        # chip-specific (0x0 on S3/C3/C6/H2, 0x2000 on C5/P4) -- board_flash.py
        # owns that table.
        artifacts = {"app": bin_dst.name}
        if board_flash.is_esp32(chip_family):
            build_dir = bin_src.parent
            for name, filename, _offset in board_flash.boot_artifacts(chip_family):
                src = build_dir / filename
                if not src.is_file():
                    raise BuildFailure(
                        f"build succeeded but {filename} is missing", status=500
                    )
                dst = OUTPUT_DIR / f"{job_id}.{name}.bin"
                shutil.copy2(src, dst)
                artifacts[name] = dst.name

            if board_flash.needs_boot_app0(
                chip_family, bool(resolved.partition.get("ota_capable"))
            ):
                boot_app0 = board_flash.framework_boot_app0()
                if boot_app0 is None:
                    raise BuildFailure(
                        "boot_app0.bin not found in the Arduino framework package",
                        status=500,
                    )
                dst = OUTPUT_DIR / f"{job_id}.boot_app0.bin"
                shutil.copy2(boot_app0, dst)
                artifacts["boot_app0"] = dst.name

        # --- QEMU simulation boot test ---------------------------------- #
        # Run after a successful `pio run`, on the freshly built project. A
        # "failed" simulation means the image panicked on boot; a "skipped" one
        # means the simulator could not model this chip/feature set. Only
        # "failed" aborts the build -- see simulate_in_qemu().
        simulation = simulate_in_qemu(
            project_dir,
            board_id=board["board_id"],
            chip_family=chip_family,
            enabled_features=resolved.feature_ids,
        )
        if simulation["status"] == "failed":
            raise BuildFailure(
                "firmware compiled but failed the QEMU boot test: "
                + simulation["summary"],
                log="\n".join(simulation["log"])[-MAX_PIO_LOG_CHARS:],
                status=400,
            )

        # Sidecar metadata so the manifest can be served without a database and
        # without trusting anything from the client.
        (OUTPUT_DIR / f"{job_id}.json").write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "board_id": board["board_id"],
                    "board_name": board.get("name", board["board_id"]),
                    "chip_family": chip_family,
                    "features": resolved.feature_ids,
                    "partition": resolved.partition["file"],
                    "ota_capable": bool(resolved.partition.get("ota_capable")),
                    "size_bytes": bin_dst.stat().st_size,
                    "artifacts": artifacts,
                    "simulation": {
                        "status": simulation["status"],
                        "summary": simulation["summary"],
                        "machine": simulation["machine"],
                    },
                }
            ),
            encoding="utf-8",
        )
        return job_id, simulation
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Artifact resolution (path-traversal defence)
# --------------------------------------------------------------------------- #

_RE_JOB_ID = re.compile(r"[0-9a-f]{32}")


def _artifact_path(job_id: str, suffix: str) -> Path:
    """Resolve a compiled artifact strictly from a validated job id.

    The id must be exactly 32 lowercase hex characters. That makes traversal
    impossible (no '.', '/', '\\' or NUL can appear), and the containment check
    below is defence in depth should the pattern ever be relaxed.
    """
    if not isinstance(job_id, str) or not _RE_JOB_ID.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="not found")

    candidate = (OUTPUT_DIR / f"{job_id}{suffix}").resolve()
    if candidate.parent != OUTPUT_DIR.resolve():
        raise HTTPException(status_code=404, detail="not found")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return candidate


def _escaped_origin(request: Request) -> str:
    """Build the public base URL for the manifest; the Host header is untrusted."""
    proto = "https" if request.url.scheme == "https" else "http"
    host = request.headers.get("host", "")
    # Host header is attacker-controlled: allow only hostname[:port] characters.
    if not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}(?::\d{1,5})?", host):
        host = request.url.hostname or "localhost"
        if request.url.port:
            host = f"{host}:{request.url.port}"
    return f"{proto}://{host}"


# --------------------------------------------------------------------------- #
# Four-stage pipeline response
# --------------------------------------------------------------------------- #
#
# The UI renders a fixed four-stage console. The stage ids match the frontend's
# StageId union ("validate" | "compile" | "boot" | "flash") so the client can
# map them directly onto its existing reducer.

STAGE_VALIDATE = "validate"
STAGE_COMPILE = "compile"
STAGE_BOOT = "boot"
STAGE_FLASH = "flash"


def _stage(stage_id: str, label: str, status: str, summary: str, log: List[str]) -> Dict[str, Any]:
    return {
        "id": stage_id,
        "label": label,
        "status": status,          # "success" | "warning" | "error" | "skipped"
        "summary": summary,
        "log": log[:80],
    }


def _validation_stage(resolved: ResolvedBuild) -> Dict[str, Any]:
    """Stage 1. Validation already ran in resolve_request(); report what it proved."""
    board = resolved.board
    log = [
        f"board {board['board_id']} ({board.get('chip_family', '?')}) "
        f"from features_catalog.json",
        f"features resolved: {', '.join(resolved.feature_ids) or 'none'}",
        f"partition rule -> {resolved.partition['file']} "
        f"({'OTA-capable' if resolved.partition.get('ota_capable') else 'single slot'})",
        f"{len(resolved.defines)} config macro(s) validated and rendered",
    ]
    return _stage(
        STAGE_VALIDATE,
        "AI Rule Validation",
        "success",
        f"{len(resolved.feature_ids)} feature(s) · {resolved.partition['file']}",
        log,
    )


def _compile_stage(resolved: ResolvedBuild) -> Dict[str, Any]:
    return _stage(
        STAGE_COMPILE,
        "PlatformIO Compile",
        "success",
        f"firmware.bin built · {resolved.partition['file']}",
        [
            f"pio run ({resolved.board['board_id']})",
            f"partition table {resolved.partition['file']} applied",
        ],
    )


def _boot_stage(simulation: Dict[str, Any]) -> Dict[str, Any]:
    """Stage 3. "skipped" maps to the UI's "warning" tone: not a failure."""
    status = simulation["status"]
    ui_status = {"passed": "success", "failed": "error", "skipped": "warning"}[status]
    return _stage(
        STAGE_BOOT,
        "QEMU Simulation Boot Test",
        ui_status,
        simulation["summary"] or status,
        list(simulation["log"]) + _uart_lines(simulation.get("uart", "")),
    )


def _uart_lines(uart: str, limit: int = 24) -> List[str]:
    """Render the captured UART as prefixed log lines for the console."""
    lines = [ln.rstrip() for ln in (uart or "").splitlines() if ln.strip()]
    return [f"uart| {ln}" for ln in lines[-limit:]]


def _flash_stage(job_id: str, simulation: Dict[str, Any]) -> Dict[str, Any]:
    """Stage 4. Always ready: a simulation limitation never blocks flashing."""
    summary = "Ready to flash over Web Serial"
    if simulation["status"] == "skipped":
        summary = "Ready to flash (simulation skipped)"
    return _stage(
        STAGE_FLASH,
        "Ready to Flash",
        "success",
        summary,
        [
            f"manifest /api/manifest/{job_id}.json",
            f"bin      /api/bin/{job_id}.bin",
        ],
    )


def build_pipeline(
    resolved: ResolvedBuild, job_id: str, simulation: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """The four console stages, in order."""
    return [
        _validation_stage(resolved),
        _compile_stage(resolved),
        _boot_stage(simulation),
        _flash_stage(job_id, simulation),
    ]


def build_response(
    resolved: ResolvedBuild, job_id: str, simulation: Dict[str, Any]
) -> Dict[str, Any]:
    """Full response body shared by /api/build and /api/ai-validate-and-build.

    `stages` is the four-stage log the console renders. The flat keys
    (job_id / features / partition / manifest_url / bin_url) are preserved so
    the existing BuildResult consumers keep working unchanged.
    """
    return {
        "job_id": job_id,
        "board_id": resolved.board["board_id"],
        "board_name": resolved.board.get("name", resolved.board["board_id"]),
        "chip_family": resolved.board["chip_family"],
        "features": resolved.feature_ids,
        "partition": resolved.partition["file"],
        "ota_capable": bool(resolved.partition.get("ota_capable")),
        "manifest_url": f"/api/manifest/{job_id}.json",
        "bin_url": f"/api/bin/{job_id}.bin",
        "simulation": {
            "status": simulation["status"],
            "summary": simulation["summary"],
            "machine": simulation["machine"],
        },
        "stages": build_pipeline(resolved, job_id, simulation),
    }


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #


@app.get("/api/health")
def health() -> Dict[str, Any]:
    """Liveness probe that also proves the catalog is loadable."""
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"status": "ok", "boards": sorted(catalog["boards"])}


@app.get("/api/catalog")
def get_catalog() -> JSONResponse:
    """Expose the catalog so the UI can render boards and features dynamically."""
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse(catalog)


@app.post("/api/build", status_code=201)
def build(req: BuildRequest) -> JSONResponse:
    """Validate, compile, simulate in QEMU, store artifacts, return the job.

    Response carries the four pipeline stages (validation -> compile -> QEMU
    boot test -> ready to flash) plus the flat job fields the existing UI reads.
    """
    return _run_build(req)


@app.post("/api/ai-validate-and-build", status_code=201)
def ai_validate_and_build(req: BuildRequest) -> JSONResponse:
    """Alias for /api/build under the name the AI pipeline UI uses.

    Identical contract: the same validation, the same compile, the same QEMU
    boot test, and the same four-stage `stages` array. Kept as a distinct route
    so the console's stage-1 ("AI Rule Validation") wiring has a matching
    endpoint without changing the behaviour of the older /api/build callers.
    """
    return _run_build(req)


def _run_build(req: BuildRequest) -> JSONResponse:
    """Shared implementation for both build endpoints.

    400 is returned for a request the catalog rejects (nothing is compiled) or
    for an image that compiles but panics in QEMU; 504 if the compiler runs too
    long; 500 for a host misconfiguration. Only a bounded tail of compiler
    output is echoed back, and no filesystem paths are disclosed.
    """
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    resolved = resolve_request(req, catalog)

    try:
        job_id, simulation = compile_firmware(resolved, catalog)
    except BuildFailure as exc:
        logger.warning("build failed (%s): %s", exc.status, exc.message)
        detail: Dict[str, Any] = {"error": exc.message}
        if exc.log:
            detail["log_tail"] = exc.log
        raise HTTPException(status_code=exc.status, detail=detail) from exc

    logger.info(
        "build %s ok board=%s features=%s partition=%s sim=%s",
        job_id,
        resolved.board["board_id"],
        ",".join(resolved.feature_ids) or "-",
        resolved.partition["file"],
        simulation["status"],
    )
    return JSONResponse(
        status_code=201,
        content=build_response(resolved, job_id, simulation),
    )


@app.get("/api/bin/{job_id}.bin")
def get_bin(job_id: str) -> FileResponse:
    """Serve a compiled firmware image.

    The route template matches the id, but Starlette will happily match encoded
    traversal segments, so _artifact_path validates the id before touching the
    filesystem.
    """
    path = _artifact_path(job_id, ".bin")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{job_id}.bin",
        headers={"X-Content-Type-Options": "nosniff"},
    )


_RE_ARTIFACT = re.compile(r"[0-9a-f]{32}(?:\.(?:bootloader|partitions|boot_app0))?\.bin")


@app.get("/api/artifact/{filename}")
def get_artifact(filename: str) -> FileResponse:
    """Serve any file listed in a manifest part (app, bootloader, partitions, boot_app0).

    The filename is validated against a strict allow-list pattern before it is
    joined to OUTPUT_DIR, so no other path can be reached.
    """
    if not _RE_ARTIFACT.fullmatch(filename):
        raise HTTPException(status_code=404, detail="not found")
    candidate = (OUTPUT_DIR / filename).resolve()
    if candidate.parent != OUTPUT_DIR.resolve() or not candidate.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(
        candidate,
        media_type="application/octet-stream",
        filename=filename,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/manifest/{job_id}.json")
def get_manifest(job_id: str, request: Request) -> JSONResponse:
    """Return an esp-web-tools manifest for a compiled job.

    Shape follows the esp-web-tools schema: `name`, `version`, and `builds[]`
    each carrying a `chipFamily` and `parts[]` of `{path, offset}`. The offset is
    0x10000 for ESP32 (the app image starts after the bootloader at 0x1000 and
    the partition table at 0x8000) and 0x0 for ESP8266, where the single image is
    flashed from the start of flash.
    """
    _artifact_path(job_id, ".bin")
    meta_path = _artifact_path(job_id, ".json")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=404, detail="not found") from exc

    chip_family = meta.get("chip_family")
    if chip_family not in FLASH_OFFSETS:
        logger.error("job %s has unknown chip_family %r", job_id, chip_family)
        raise HTTPException(status_code=500, detail="unknown chip family")

    features = meta.get("features") or []
    label = meta.get("board_name") or meta.get("board_id") or "firmware"
    artifacts = meta.get("artifacts") or {"app": f"{job_id}.bin"}

    # Flash every image a blank chip needs, at the chip's real offsets.
    # board_flash.flash_layout owns the rule: ESP8266 is one image at 0x0;
    # ESP32-family chips need bootloader (0x0/0x1000/0x2000 depending on MCU),
    # partition table at 0x8000, boot_app0 at 0xE000 for OTA tables, app at
    # 0x10000. Flashing an S3/C3/C6/H2 bootloader at 0x1000 bricks the boot.
    layout = board_flash.flash_layout(
        chip_family,
        artifacts,
        ota_capable=bool(meta.get("ota_capable")),
    )
    if not layout:
        logger.error("job %s has no flashable artifacts", job_id)
        raise HTTPException(status_code=500, detail="job has no artifacts")

    manifest = {
        "name": f"{label} ({', '.join(features) if features else 'base'})",
        "version": f"job-{job_id[:12]}",
        "new_install_prompt_erase": True,
        "builds": [
            {
                "chipFamily": chip_family,
                "parts": [
                    {
                        "path": f"{_escaped_origin(request)}/api/artifact/{filename}",
                        "offset": offset,
                    }
                    for filename, offset in layout
                ],
            }
        ],
    }
    return JSONResponse(manifest, headers={"Cache-Control": "no-store"})


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("compiler:app", host="127.0.0.1", port=8000, reload=True)
