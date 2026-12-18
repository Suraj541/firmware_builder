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

import copy
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

import ai_module_forge
import ai_validator
import board_flash
import m5burner_ai
import m5burner_splitter
import sim_verify

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
BASE_CORE = PROJECT_ROOT / "firmware_core"
CATALOG_PATH = PROJECT_ROOT / "features_catalog.json"
OUTPUT_DIR = BACKEND_DIR / "compiled_bins"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
SHARED_LIBDEPS_DIR = BACKEND_DIR / ".pio_cache" / "libdeps"

# The SPA is the only permitted origin. Never "*": this endpoint spawns a
# compiler and must not be callable from arbitrary web pages.
ALLOWED_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]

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
# Allow kitchen-sink builds across all catalog features without length rejection.
MAX_FEATURES = 48
MAX_CONFIG_FIELDS = 128

# --- QEMU / Simulation Verification ---------------------------------------- #
# All pre-flash verification (pio check, esptool image-info, partition table
# validation, and QEMU boot test) lives in backend/sim_verify.py.
QEMU_MACHINES = sim_verify.QEMU_MACHINES
QEMU_BIN_DIR = PROJECT_ROOT / "tools" / "qemu" / "qemu" / "bin"
QEMU_FLASH_BYTES = 4 * 1024 * 1024        # the task contract: a 4 MB flash image
QEMU_BOOT_SECONDS = sim_verify.BOOT_TIMEOUT
QEMU_BOOT_BANNER = sim_verify.BOOT_BANNER
QEMU_SETUP_DONE = sim_verify.BOOT_SETUP_DONE
QEMU_RADIO_FEATURES = frozenset(
    {
        "wifi",
        "mqtt",
        "ota",
        "ble_beacon",
        "esp_now",
        "captive_portal",
        "net_scanner",
        "espnow_mesh",
        "web_portal",
    }
)
QEMU_RADIO_ASSERT = "phy_module_has_clock_bits"

# Canonical chip-variant shorthands mapped onto catalog board ids so requests
# naming a chip family (e.g. "esp32s3", "esp32c6", "esp32h2", "esp32p4") or a
# PlatformIO board id (e.g. "esp32-h2-devkitm-1") resolve cleanly through the
# catalog allow-list.
_CHIP_VARIANT_ALIASES: Dict[str, str] = {
    "esp32": "esp32dev",
    "esp32s2": "esp32-s2-saola-1",
    "esp32-s2": "esp32-s2-saola-1",
    "esp32s3": "esp32-s3-devkitc-1",
    "esp32-s3": "esp32-s3-devkitc-1",
    "esp32c3": "esp32-c3-devkitm-1",
    "esp32-c3": "esp32-c3-devkitm-1",
    "esp32c5": "esp32-c5-devkitc-1",
    "esp32-c5": "esp32-c5-devkitc-1",
    "esp32c6": "esp32-c6-devkitc-1",
    "esp32-c6": "esp32-c6-devkitc-1",
    "esp32h2": "esp32-h2-devkitm-1",
    "esp32-h2": "esp32-h2-devkitm-1",
    "esp32-h2-devkitm-1": "esp32-h2-devkitm-1",
    "esp32p4": "esp32p4",
    "esp32-p4": "esp32p4",
    "esp8266": "nodemcuv2",
}

# Features incompatible with specific SoC radios (verified from platform JSONs).
_UNSUPPORTED_FEATURES_BY_CHIP: Dict[str, frozenset[str]] = {
    "ESP32-S2": frozenset({"ble_beacon"}),
    "ESP32-H2": frozenset({"wifi", "captive_portal", "mqtt", "http_webhook", "websocket", "ota", "esp_now", "espnow_mesh", "web_portal"}),
    "ESP32-P4": frozenset({"wifi", "captive_portal", "mqtt", "http_webhook", "websocket", "ota", "esp_now", "espnow_mesh", "ble_beacon", "net_scanner", "web_portal"}),
    "ESP8266": frozenset({"ble_beacon", "esp_now", "espnow_mesh", "m5_unified", "net_scanner"}),
}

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
    allow_headers=[
        "Content-Type",
        "X-AI-Provider",
        "X-AI-Base-Url",
        "X-AI-Api-Key",
        "X-AI-Model",
        "provider",
        "base_url",
        "api_key",
        "model",
    ],
)


@app.exception_handler(HTTPException)
async def _structured_http_exception_handler(
    request: Request, exc: HTTPException
) -> JSONResponse:
    """Return consistent top-level detail, invalid_fields, and missing_fields on 4xx."""
    if isinstance(exc.detail, dict) and any(
        k in exc.detail for k in ("missing_fields", "invalid_fields", "issues", "fields")
    ):
        issues = exc.detail.get("issues")
        detail_msg = (
            exc.detail.get("detail")
            or ("; ".join(str(x) for x in issues) if isinstance(issues, list) and issues else None)
            or exc.detail.get("error")
            or "Invalid configuration"
        )
        content: Dict[str, Any] = {"detail": detail_msg}
        if "missing_fields" in exc.detail:
            content["missing_fields"] = exc.detail["missing_fields"]
        if "invalid_fields" in exc.detail:
            content["invalid_fields"] = exc.detail["invalid_fields"]
        elif isinstance(exc.detail.get("fields"), dict):
            content["invalid_fields"] = exc.detail["fields"]
        if "issues" in exc.detail:
            content["issues"] = exc.detail["issues"]
        return JSONResponse(
            status_code=exc.status_code,
            content=content,
            headers=exc.headers,
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )

# --------------------------------------------------------------------------- #
# Catalog
# --------------------------------------------------------------------------- #


class CatalogError(RuntimeError):
    """features_catalog.json is missing or structurally unusable."""


_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE: Optional[Tuple[str, int, int, Dict[str, Any]]] = None


def load_catalog() -> Dict[str, Any]:
    """Load the catalog dynamically, reloading whenever features_catalog.json changes.

    The catalog is the allow-list for the entire service, so a malformed file
    fails closed rather than degrading into permissive behaviour. Cache entries
    key on `(resolved_path, st_mtime_ns, st_size)` so external refreshes via
    sync_espressif_boards.py or save_custom_module() take effect immediately.
    """
    global _CATALOG_CACHE
    try:
        resolved_path = str(CATALOG_PATH.resolve())
        stat = CATALOG_PATH.stat()
    except OSError as exc:
        raise CatalogError(f"catalog not found: {CATALOG_PATH}") from exc

    with _CATALOG_LOCK:
        if (
            _CATALOG_CACHE is not None
            and _CATALOG_CACHE[0] == resolved_path
            and _CATALOG_CACHE[1] == stat.st_mtime_ns
            and _CATALOG_CACHE[2] == stat.st_size
        ):
            return copy.deepcopy(_CATALOG_CACHE[3])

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
        for opt_key in ("pio_board", "arduino_variant"):
            if board.get(opt_key) is not None and not re.fullmatch(
                r"[A-Za-z0-9_.\-]{1,64}", str(board[opt_key])
            ):
                raise CatalogError(
                    f"board '{board_id}' has unsafe {opt_key}: {board[opt_key]!r}"
                )
        if board["chip_family"] not in FLASH_OFFSETS:
            raise CatalogError(
                f"board '{board_id}' has unsupported chip_family "
                f"{board['chip_family']!r}"
            )
        for gpio_key in (
            "safe_gpio",
            "input_only_gpio",
            "blocked_strapping_gpio",
            "uart0_reserved_gpio",
        ):
            pins = board.get(gpio_key, [])
            if not isinstance(pins, list) or not all(
                isinstance(p, int) and not isinstance(p, bool) for p in pins
            ):
                raise CatalogError(f"board '{board_id}' has invalid {gpio_key}")

        # Runtime normalization for UART0 defaults and XIAO ESP32-S3 LoRa CS (GPIO41).
        chip = board.get("chip_family")
        if chip == "ESP32" and "uart0_reserved_gpio" not in board:
            board["uart0_reserved_gpio"] = [1, 3]
        elif chip == "ESP32-S3" and "uart0_reserved_gpio" not in board:
            board["uart0_reserved_gpio"] = [43, 44]
        if board.get("board_id") in ("seeed_xiao_esp32s3", "xiao_esp32s3_plus") or str(
            board.get("arduino_variant") or ""
        ).lower() in ("xiao_esp32s3", "xiao_esp32s3_plus"):
            if 41 not in board["safe_gpio"]:
                board["safe_gpio"] = sorted(set(board["safe_gpio"]) | {41})
            built_in = board.setdefault("built_in_pins", {})
            if isinstance(built_in, dict):
                built_in.setdefault("lora_cs", 41)
                built_in.setdefault("lora", {"cs": 41, "dio1": 39, "rst": 42, "busy": 40})

    for rule_name, rule in rules.items():
        if rule_name == "resolution":
            continue
        if not isinstance(rule, dict) or "file" not in rule:
            raise CatalogError(f"partition rule '{rule_name}' needs a 'file'")
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", str(rule["file"])):
            raise CatalogError(
                f"partition rule '{rule_name}' has unsafe file {rule['file']!r}"
            )

    with _CATALOG_LOCK:
        _CATALOG_CACHE = (resolved_path, stat.st_mtime_ns, stat.st_size, data)
    return copy.deepcopy(data)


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

# Printable ASCII (`0x20-0x7E`): '"' and '\' are allowed and safely escaped
# into C++ string literals via cpp_escape(). Control chars/newlines stay excluded.
_RE_SAFE_TEXT = re.compile(r"[\x20-\x7E]{1,64}")

# Wi-Fi SSID: 1..32 bytes of printable ASCII (escaped via cpp_escape()).
_RE_SSID = re.compile(r"[\x20-\x7E]{1,32}")

# WPA2 passphrase: 8..63 printable ASCII; quotes and backslashes are escaped via cpp_escape().
_RE_WIFI_PASS = re.compile(r"[\x20-\x7E]{8,63}")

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

    flash_reserved = set(board.get("flash_reserved_gpio", []))
    if value in flash_reserved:
        raise ValueError(
            f"{field}: GPIO{value} is reserved for internal SPI flash"
        )

    safe = set(board.get("safe_gpio", []))
    input_only = set(board.get("input_only_gpio", []))
    if (
        value not in safe
        and value not in input_only
        and not ai_validator.is_built_in_pin_for_key(board, field, value)
    ):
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
    """Render a Python string as a C++17 narrow string literal.

    Properly escapes `\\`, `"`, `\\n`, `\\r`, `\\t`, and non-printable/non-ASCII
    UTF-8 bytes (using fixed 3-digit octal `\\NNN` so adjacent hex digits can
    never be swallowed by a C++ `\\x` escape sequence).
    """
    out: List[str] = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 0x20 <= ord(ch) <= 0x7E:
            out.append(ch)
        else:
            for byte in ch.encode("utf-8"):
                out.append(f"\\{byte:03o}")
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
    "dht_pin": ("DHT_PIN", lambda v, b: str(validate_output_gpio(v, b, "dht_pin"))),
    "relay_pin": ("RELAY_PIN", lambda v, b: str(validate_output_gpio(v, b, "relay_pin"))),
    "relay_active_low": ("RELAY_ACTIVE_LOW", lambda v, b: _flag(v, "relay_active_low")),
    "relay_default_on": ("RELAY_DEFAULT_ON", lambda v, b: _flag(v, "relay_default_on")),
    "oled_sda": ("OLED_SDA", lambda v, b: str(validate_output_gpio(v, b, "oled_sda"))),
    "oled_scl": ("OLED_SCL", lambda v, b: str(validate_output_gpio(v, b, "oled_scl"))),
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
    "bme_sda": ("BME_SDA", lambda v, b: str(validate_output_gpio(v, b, "bme_sda"))),
    "bme_scl": ("BME_SCL", lambda v, b: str(validate_output_gpio(v, b, "bme_scl"))),
    "bme_addr": ("BME_ADDR", lambda v, b: _hex_byte(v, "bme_addr")),
    "mpu_sda": ("MPU_SDA", lambda v, b: str(validate_output_gpio(v, b, "mpu_sda"))),
    "mpu_scl": ("MPU_SCL", lambda v, b: str(validate_output_gpio(v, b, "mpu_scl"))),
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

    # --- M5Stack / Diagnostics / RF / Web Portal ------------------------- #
    "m5_refresh_ms": ("M5_REFRESH_MS", lambda v, b: f"{_bounded_int(v, 'm5_refresh_ms', 100, 60000)}UL"),
    "net_scan_interval_ms": ("NET_SCAN_INTERVAL_MS", lambda v, b: f"{_bounded_int(v, 'net_scan_interval_ms', 3000, 3600000)}UL"),
    "net_scan_ble_ms": ("NET_SCAN_BLE_MS", lambda v, b: f"{_bounded_int(v, 'net_scan_ble_ms', 1000, 30000)}UL"),
    "ir_tx_pin": ("IR_TX_PIN", lambda v, b: str(validate_output_gpio(v, b, "ir_tx_pin"))),
    "ir_rx_pin": ("IR_RX_PIN", lambda v, b: str(validate_gpio(v, b, "ir_rx_pin"))),
    "espnow_mesh_channel": ("ESPNOW_MESH_CHANNEL", lambda v, b: str(_bounded_int(v, "espnow_mesh_channel", 1, 13))),
    "espnow_mesh_peer_mac": ("ESPNOW_MESH_PEER_MAC", lambda v, b: _mac_bytes(v, "espnow_mesh_peer_mac")),
    "espnow_mesh_interval_ms": ("ESPNOW_MESH_INTERVAL_MS", lambda v, b: f"{_bounded_int(v, 'espnow_mesh_interval_ms', 1000, 3600000)}UL"),
    "lora_chip": ("LORA_CHIP_SX1276", lambda v, b: _lora_chip_flag(v)),
    "lora_band": ("LORA_FREQ_MHZ", lambda v, b: _lora_band_mhz(v)),
    "lora_freq_mhz": ("LORA_FREQ_MHZ", lambda v, b: _lora_freq_mhz(v)),
    "lora_cs_pin": ("LORA_CS_PIN", lambda v, b: str(validate_output_gpio(v, b, "lora_cs_pin"))),
    "lora_dio1_pin": ("LORA_DIO1_PIN", lambda v, b: str(validate_gpio(v, b, "lora_dio1_pin"))),
    "lora_rst_pin": ("LORA_RST_PIN", lambda v, b: str(validate_output_gpio(v, b, "lora_rst_pin"))),
    "lora_busy_pin": ("LORA_BUSY_PIN", lambda v, b: str(validate_gpio(v, b, "lora_busy_pin"))),
    "lora_sck_pin": ("LORA_SCK_PIN", lambda v, b: str(validate_output_gpio(v, b, "lora_sck_pin"))),
    "lora_miso_pin": ("LORA_MISO_PIN", lambda v, b: str(validate_gpio(v, b, "lora_miso_pin"))),
    "lora_mosi_pin": ("LORA_MOSI_PIN", lambda v, b: str(validate_output_gpio(v, b, "lora_mosi_pin"))),
    "lora_interval_ms": ("LORA_INTERVAL_MS", lambda v, b: f"{_bounded_int(v, 'lora_interval_ms', 1000, 3600000)}UL"),
    "web_portal_port": ("WEB_PORTAL_PORT", lambda v, b: str(_port(v, "web_portal_port"))),
    "web_portal_ap_ssid": ("WEB_PORTAL_AP_SSID", lambda v, b: cpp_escape(_full_match(_RE_SSID, v, "web_portal_ap_ssid"))),
    "web_portal_ap_pass": ("WEB_PORTAL_AP_PASS", lambda v, b: cpp_escape(_full_match(_RE_WIFI_PASS, v, "web_portal_ap_pass"))),
    "usb_hid_mode": ("USB_HID_MODE", lambda v, b: cpp_escape(_full_match(_RE_SAFE_TEXT, v, "usb_hid_mode"))),
    "cc1101_cs": ("CC1101_CS_PIN", lambda v, b: str(validate_output_gpio(v, b, "cc1101_cs"))),
    "i2s_bclk": ("I2S_BCLK_PIN", lambda v, b: str(validate_output_gpio(v, b, "i2s_bclk"))),
    "i2s_lrc": ("I2S_LRC_PIN", lambda v, b: str(validate_output_gpio(v, b, "i2s_lrc"))),
    "i2s_dout": ("I2S_DOUT_PIN", lambda v, b: str(validate_output_gpio(v, b, "i2s_dout"))),
    "pn532_sda": ("PN532_SDA", lambda v, b: str(validate_output_gpio(v, b, "pn532_sda"))),
    "pn532_scl": ("PN532_SCL", lambda v, b: str(validate_output_gpio(v, b, "pn532_scl"))),
}


_LORA_BAND_MAP: Dict[str, float] = {
    "433": 433.0,
    "eu433": 433.0,
    "470": 470.0,
    "cn470": 470.0,
    "868": 868.0,
    "eu868": 868.0,
    "915": 915.0,
    "us915": 915.0,
    "au915": 915.0,
    "923": 923.0,
    "as923": 923.0,
}


def _parse_lora_band_mhz(value: Any) -> float:
    """Parse a LoRa band label ('915', '868', 'US915') or numeric MHz value."""
    if isinstance(value, bool):
        raise ValueError("lora_band: expected a frequency band string or number")
    if isinstance(value, (int, float)):
        freq = float(value)
    else:
        raw = _require_str(value, "lora_band").strip().lower()
        if raw in _LORA_BAND_MAP:
            freq = _LORA_BAND_MAP[raw]
        else:
            raw_num = raw.rstrip("mhz").strip()
            try:
                freq = float(raw_num)
            except ValueError as exc:
                raise ValueError(
                    "lora_band: expected 433, 868, or 915 (MHz)"
                ) from exc
    if not 137.0 <= freq <= 1020.0:
        raise ValueError("lora_band: frequency must be between 137.0 and 1020.0 MHz")
    return freq


def _lora_band_mhz(value: Any) -> str:
    return f"{_parse_lora_band_mhz(value):.3f}f"


is_pin_config_key = ai_validator.is_pin_config_key
check_pin_conflicts = ai_validator.check_pin_conflicts


def _lora_chip_flag(value: Any) -> str:
    """Validate lora_chip as 'sx1262' or 'sx1276'; emit 0 or 1 for LORA_CHIP_SX1276."""
    text = _require_str(value, "lora_chip").strip().lower()
    if text == "sx1262":
        return "0"
    if text == "sx1276":
        return "1"
    raise ValueError("lora_chip: expected 'sx1262' or 'sx1276'")


def _lora_freq_mhz(value: Any) -> str:
    """Validate sub-GHz LoRa carrier frequency (MHz); emit a canonical float literal."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("lora_freq_mhz: expected a numeric frequency in MHz")
    freq = float(value)
    if not 137.0 <= freq <= 1020.0:
        raise ValueError("lora_freq_mhz: must be between 137.0 and 1020.0 MHz")
    return f"{freq:.3f}f"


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
    dry_run: bool = False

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


class AiBuildRequest(BuildRequest):
    """Build request for /api/ai-validate-and-build with optional custom rule prompt."""

    custom_rule_prompt: Optional[str] = Field(
        default=None, max_length=ai_validator.MAX_CUSTOM_PROMPT_CHARS
    )

    @field_validator("custom_rule_prompt")
    @classmethod
    def _check_custom_prompt(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None


class AiDiscoverMergeRequest(AiBuildRequest):
    """Request payload for 5-step M5Burner discovery + AI synthesis & compile."""

    requested_functions: List[str] = Field(default_factory=list, max_length=24)

    @field_validator("requested_functions")
    @classmethod
    def _check_requested_functions(cls, v: List[str]) -> List[str]:
        out: List[str] = []
        for item in v:
            if not isinstance(item, str):
                raise ValueError("requested_functions entries must be strings")
            cleaned = item.strip()
            if cleaned:
                out.append(cleaned[:120])
        return out


class AiForgeModuleRequest(AiBuildRequest):
    """Request payload for GitHub-assisted AI module forging & self-healing compile."""

    requested_function: str = Field(..., min_length=2, max_length=240)
    max_retries: int = Field(default=3, ge=0, le=3)


class MergeSelectedFunctionsRequest(AiBuildRequest):
    """Request payload for cross-firmware split-function merge, forge, compile & QEMU verify."""

    selected_functions: List[m5burner_splitter.SelectedSplitFunctionInput] = Field(
        ..., min_length=1, max_length=m5burner_splitter.MAX_SELECTED_MERGE_FUNCTIONS
    )
    max_retries: int = Field(default=3, ge=0, le=3)


class SaveCustomModuleRequest(BaseModel):
    """Persist a verified forged custom_<slug>_mod.h into firmware_core & features_catalog.json."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=80)
    category: str = Field(default="System", min_length=2, max_length=40)
    flag: Optional[str] = Field(default=None, max_length=64)
    description: str = Field(default="", max_length=300)
    github_url: str = Field(default="", max_length=200)
    lib_deps: List[str] = Field(default_factory=list, max_length=12)
    code: str = Field(..., min_length=20, max_length=24576)


# --------------------------------------------------------------------------- #
# Request resolution
# --------------------------------------------------------------------------- #


class ResolvedBuild:
    """Everything needed to render and compile, fully validated."""

    __slots__ = (
        "board",
        "feature_ids",
        "partition",
        "defines",
        "merged_config",
        "custom_rule_prompt",
    )

    def __init__(
        self,
        board: Dict[str, Any],
        feature_ids: List[str],
        partition: Dict[str, Any],
        defines: List[Tuple[str, str]],
        merged_config: Optional[Dict[str, Any]] = None,
        custom_rule_prompt: Optional[str] = None,
    ) -> None:
        self.board = board
        self.feature_ids = feature_ids
        self.partition = partition
        self.defines = defines
        self.merged_config = dict(merged_config or {})
        self.custom_rule_prompt = custom_rule_prompt


def resolve_board(board_id: str, catalog: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Resolve a catalog key, board_id, chip alias, or Arduino boards.txt ID."""
    boards = catalog["boards"]
    if board_id in boards:
        return boards[board_id]
    for entry in boards.values():
        if entry.get("board_id") == board_id:
            return entry
    lowered = board_id.strip().lower()
    alias_key = _CHIP_VARIANT_ALIASES.get(lowered)
    if alias_key and alias_key in boards:
        return boards[alias_key]
    for key, entry in boards.items():
        if key.lower() == lowered or str(entry.get("board_id") or "").lower() == lowered:
            return entry
    for entry in boards.values():
        if str(entry.get("arduino_board_id") or "").lower() == lowered:
            return entry
    for entry in boards.values():
        if str(entry.get("arduino_variant") or "").lower() == lowered:
            return entry
    return None


m5burner_splitter.configure_catalog_hooks(
    load_catalog=load_catalog,
    resolve_board=resolve_board,
    unsupported_by_chip=_UNSUPPORTED_FEATURES_BY_CHIP,
)
app.include_router(m5burner_splitter.router)


def resolve_request(
    req: BuildRequest,
    catalog: Dict[str, Any],
    *,
    allow_unbuildable: bool = False,
) -> ResolvedBuild:
    """Validate the request against the catalog and render all config macros.

    Raises HTTPException(400) with a structured detail on any violation.
    """
    boards = catalog["boards"]
    board = resolve_board(req.board_id, catalog)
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

    unsupported = _UNSUPPORTED_FEATURES_BY_CHIP.get(board["chip_family"], frozenset())
    bad_features = [fid for fid in feature_ids if fid in unsupported]
    if bad_features:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "selected features are not supported on this chip family",
                "chip_family": board["chip_family"],
                "unsupported": bad_features,
            },
        )

    compat_issues = [
        reason
        for fid in feature_ids
        if (reason := ai_validator.check_feature_compatibility(board, by_id[fid])) is not None
    ]
    if compat_issues:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "; ".join(compat_issues),
                "issues": compat_issues,
                "chip_family": board["chip_family"],
                "vendor": board.get("vendor", ""),
            },
        )

    # Some catalog boards are documented but not compilable on the installed
    # PlatformIO platform (e.g. ESP32-P4: espressif32 9.x ships no board JSON).
    # Fail with a precise, actionable 400 instead of an opaque compiler error
    # twenty minutes into a build.
    if not allow_unbuildable and board.get("buildable", True) is False:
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
    field_meta: Dict[str, Dict[str, Any]] = {}
    for fid in feature_ids:
        feat = by_id[fid]
        raw_meta = feat.get("config_field_meta") or {}
        raw_defaults = feat.get("config_defaults") or {}
        for key in feat.get("config_fields", []) or []:
            if key not in required:
                required.append(key)
            meta_entry = raw_meta.get(key)
            if isinstance(meta_entry, dict):
                field_meta[key] = dict(meta_entry)
            elif key in raw_defaults:
                field_meta.setdefault(key, {"required": False, "default": raw_defaults[key]})
            else:
                field_meta.setdefault(key, {"required": True, "default": None})
        for key in feat.get("optional_config_fields", []) or []:
            if key not in optional and key not in required:
                optional.append(key)
            meta_entry = raw_meta.get(key)
            if isinstance(meta_entry, dict):
                field_meta.setdefault(key, dict(meta_entry))
            elif key in raw_defaults:
                field_meta.setdefault(key, {"required": False, "default": raw_defaults[key]})

    allowed = set(required) | set(optional) | {
        k for k in ai_validator._EXPLICIT_PIN_KEYS if k in _CONFIG_RULES
    }
    unknown = sorted(set(req.config) - allowed)
    if unknown:
        unknown_fields = {
            k: f"Invalid {k}: not valid for selected features" for k in unknown
        }
        raise HTTPException(
            status_code=400,
            detail={
                "error": "config keys not valid for the selected features",
                "detail": "; ".join(unknown_fields.values()),
                "invalid": unknown,
                "invalid_fields": unknown_fields,
                "allowed": sorted(allowed),
            },
        )

    def _is_required_field(key: str) -> bool:
        meta = field_meta.get(key, {})
        if "required" in meta:
            return bool(meta["required"])
        return key in required and meta.get("default") is None

    # Normalize missing / empty ("") values and "Auto" on optional pin overrides
    # so they coerce to catalog defaults / None / auto-assign instead of failing.
    merged: Dict[str, Any] = {}
    for k, v in req.config.items():
        if v is None:
            continue
        if isinstance(v, str) and v.strip() == "":
            continue
        if (
            is_pin_config_key(k)
            and isinstance(v, str)
            and v.strip().lower() == "auto"
            and not _is_required_field(k)
        ):
            continue
        merged[k] = v

    # Map lora_band (e.g. "915", "868") -> lora_freq_mhz when lora_freq_mhz is absent.
    if "lora_radio" in feature_ids and "lora_band" in merged:
        if "lora_freq_mhz" not in merged:
            merged["lora_freq_mhz"] = _parse_lora_band_mhz(merged["lora_band"])
        merged.pop("lora_band", None)

    # 1) Backfill shared I2C bus pins first so general GPIOs never claim default SDA/SCL.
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

    # 2) Backfill non-pin catalog defaults (skip lora_band alias when lora_freq_mhz applies).
    for key in required + optional:
        if key == "lora_band" or is_pin_config_key(key):
            continue
        if key in merged:
            continue
        default_val = field_meta.get(key, {}).get("default")
        if default_val is not None:
            merged[key] = default_val

    # 3) Backfill pin defaults safely (built_in_pins first, then feature defaults and free safe_gpio excluding UART0).
    safe_list, input_only_list = ai_validator.auto_assign_pin_pools(board)

    used_pins: set[int] = set()
    for cfg_k, cfg_v in merged.items():
        if not isinstance(cfg_v, bool) and isinstance(cfg_v, int) and is_pin_config_key(cfg_k):
            used_pins.add(cfg_v)

    auto_pin_keys: List[str] = [k for k in required if is_pin_config_key(k)]
    for opt_pin_key in ("lora_cs_pin", "sd_cs_pin", "ir_tx_pin"):
        if opt_pin_key in allowed and opt_pin_key not in auto_pin_keys:
            auto_pin_keys.append(opt_pin_key)

    built_in_first = [
        k for k in auto_pin_keys if ai_validator.built_in_pin_for_key(board, k) is not None
    ]
    generic_rest = [
        k for k in auto_pin_keys if ai_validator.built_in_pin_for_key(board, k) is None
    ]

    for pin_key in built_in_first + generic_rest:
        if pin_key in merged:
            continue
        if pin_key == "ir_tx_pin" and "ir_rx_pin" in merged:
            continue
        candidates: List[int] = []
        built_in_pin = ai_validator.built_in_pin_for_key(board, pin_key)
        if built_in_pin is not None:
            candidates.append(built_in_pin)
        meta_def = field_meta.get(pin_key, {}).get("default")
        if isinstance(meta_def, int) and not isinstance(meta_def, bool):
            candidates.append(meta_def)
        if pin_key == "ultrasonic_echo_pin":
            candidates.extend(input_only_list + safe_list)
            allowed_pool = set(input_only_list) | set(safe_list)
        else:
            candidates.extend(safe_list)
            allowed_pool = set(safe_list)
        if built_in_pin is not None:
            allowed_pool.add(built_in_pin)

        chosen = next(
            (p for p in candidates if p in allowed_pool and p not in used_pins),
            None,
        )
        if chosen is not None:
            merged[pin_key] = chosen
            used_pins.add(chosen)

    # 4) Enforce truly required fields (no catalog default, or unassignable required pin).
    missing: List[str] = []
    for key in required:
        meta_entry = field_meta.get(key, {})
        has_default = meta_entry.get("default") is not None
        if key not in merged or (isinstance(merged[key], str) and merged[key].strip() == ""):
            if meta_entry.get("required", not has_default) or (
                is_pin_config_key(key) and key in required
            ):
                missing.append(key)

    if missing:
        msg = f"Missing required config fields: {', '.join(missing)}"
        missing_invalid = {
            k: f"Invalid {k}: missing required value" for k in missing
        }
        raise HTTPException(
            status_code=400,
            detail={
                "error": msg,
                "detail": msg,
                "missing_fields": missing,
                "missing": missing,
                "invalid_fields": missing_invalid,
            },
        )

    # Render every supplied value through its typed rule.
    defines: List[Tuple[str, str]] = []
    errors: Dict[str, str] = {}
    invalid_fields: Dict[str, str] = {}
    for key, raw in merged.items():
        rule = _CONFIG_RULES.get(key)
        if rule is None:
            errors[key] = "no validation rule is defined for this field"
            invalid_fields[key] = f"Invalid {key}: no validation rule is defined"
            continue
        macro, render = rule
        try:
            rendered = render(raw, board)
        except ValueError as exc:
            err_text = str(exc)
            errors[key] = err_text
            clean_reason = (
                err_text[len(key) + 1 :].strip()
                if err_text.startswith(f"{key}:")
                else err_text
            )
            if key in ai_validator._SENSITIVE_CONFIG_KEYS:
                invalid_fields[key] = f"Invalid {key}: {clean_reason}"
            else:
                shown = json.dumps(raw) if isinstance(raw, str) else repr(raw)
                invalid_fields[key] = f"Invalid {key}: {shown} — {clean_reason}"
            continue
        # A boolean flag renders to "" ; emit a #define only when true, so a
        # `relay_active_low: false` request does not leave a defined macro that
        # relay_mod.h would read as "active low".
        if rendered == "" and raw is False:
            continue
        defines.append((macro, rendered))

    if errors:
        detail_msg = "; ".join(invalid_fields.values())
        raise HTTPException(
            status_code=400,
            detail={
                "error": detail_msg,
                "detail": detail_msg,
                "invalid_fields": invalid_fields,
                "fields": errors,
            },
        )

    pin_errors, _pin_log = ai_validator.check_pin_conflicts(board, feature_ids, merged)
    if pin_errors:
        pin_invalid: Dict[str, str] = {}
        for key in merged:
            if not is_pin_config_key(key):
                continue
            key_pat = re.compile(rf"\b{re.escape(key)}\b")
            matched = [issue for issue in pin_errors if key_pat.search(issue)]
            if matched:
                pin_invalid[key] = f"Invalid {key}: {matched[0]}"
        if not pin_invalid:
            pin_invalid["gpio_pins"] = "; ".join(pin_errors)
        detail_msg = "; ".join(pin_errors)
        raise HTTPException(
            status_code=400,
            detail={
                "error": "GPIO pin conflict",
                "detail": detail_msg,
                "issues": pin_errors,
                "invalid_fields": pin_invalid,
            },
        )

    return ResolvedBuild(
        board,
        feature_ids,
        partition,
        defines,
        merged_config=merged,
        custom_rule_prompt=getattr(req, "custom_rule_prompt", None),
    )


# --------------------------------------------------------------------------- #
# Code generation
# --------------------------------------------------------------------------- #


_ALLOWED_PIO_SECTION_RE = re.compile(r"^\[(?:platformio|env:[A-Za-z0-9_.\-]{1,64})\]$")
_ALLOWED_PIO_PLATFORMIO_KEYS = frozenset({"libdeps_dir"})
_ALLOWED_PIO_ENV_KEYS = frozenset(
    {
        "platform",
        "board",
        "framework",
        "monitor_speed",
        "upload_speed",
        "build_unflags",
        "build_flags",
        "board_build.variant",
        "board_upload.flash_size",
        "board_build.partitions",
        "lib_ignore",
        "lib_deps",
    }
)


def validate_platformio_ini(ini_text: str) -> str:
    """Enforce a strict section & key allowlist on generated platformio.ini.

    Blocks `extra_scripts`, `upload_command`, arbitrary INI keys, shell command
    prefixes (`!`), backticks, and shell/variable substitutions (`$(`, `${`).
    """
    if "\x00" in ini_text:
        raise ValueError("platformio.ini contains NUL byte")

    section: Optional[str] = None
    for lineno, raw_line in enumerate(ini_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        if stripped.startswith("["):
            if not _ALLOWED_PIO_SECTION_RE.fullmatch(stripped):
                raise ValueError(
                    f"platformio.ini line {lineno}: disallowed section {stripped!r}"
                )
            section = stripped
            continue

        if section is None:
            raise ValueError(
                f"platformio.ini line {lineno}: key/value outside section"
            )

        is_cont = raw_line[:1].isspace()
        if is_cont:
            val = stripped
            if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*\s*=", val):
                raise ValueError(
                    f"platformio.ini line {lineno}: disallowed indented key assignment in {val!r}"
                )
        elif "=" in raw_line:
            key, val = raw_line.split("=", 1)
            key = key.strip()
            val = val.strip()
            allowed_keys = (
                _ALLOWED_PIO_PLATFORMIO_KEYS
                if section == "[platformio]"
                else _ALLOWED_PIO_ENV_KEYS
            )
            if key not in allowed_keys:
                raise ValueError(
                    f"platformio.ini line {lineno}: disallowed key {key!r} in {section}"
                )
        else:
            raise ValueError(
                f"platformio.ini line {lineno}: malformed INI line {stripped!r}"
            )

        if val.startswith("!") or any(tok in val for tok in ("`", "$(", "${")):
            raise ValueError(
                f"platformio.ini line {lineno}: unsafe shell hook or expansion in {val!r}"
            )

    return ini_text


def render_platformio_ini(
    resolved: ResolvedBuild,
    catalog: Dict[str, Any],
    *,
    extra_flags: Optional[Sequence[str]] = None,
    extra_lib_deps: Optional[Sequence[str]] = None,
) -> str:
    """Render platformio.ini.

    Every interpolated token originates from features_catalog.json or validated
    forged module specs (`_RE_IDENT` / `normalize_lib_dep`), shares a persistent
    `libdeps_dir` cache, and passes `validate_platformio_ini()` strict key allowlist.
    """
    board = resolved.board
    by_id = {f["id"]: f for f in catalog["features"]}

    flags: List[str] = []
    for fid in resolved.feature_ids:
        flag = by_id[fid]["flag"]
        if not _RE_IDENT.fullmatch(flag):
            raise CatalogError(f"feature '{fid}' has unsafe flag {flag!r}")
        flags.append(f"-D {flag}")
    for flag in extra_flags or ():
        cleaned = str(flag).strip()
        if not _RE_IDENT.fullmatch(cleaned):
            raise CatalogError(f"forged module has unsafe flag {cleaned!r}")
        tok = f"-D {cleaned}"
        if tok not in flags:
            flags.append(tok)

    is_esp32 = board["chip_family"] in ESP32_FAMILIES
    libs: List[str] = []
    for fid in resolved.feature_ids:
        for lib in by_id[fid].get("lib_deps", []) or []:
            if not is_esp32 and lib.startswith("madhephaestus/ESP32Servo"):
                # servo_mod.h uses the bundled ESP8266 core <Servo.h>.
                continue
            # Registry spec: owner/Name@constraint
            if not re.fullmatch(
                r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\- ]+@[A-Za-z0-9_.^<>=*\-]+", lib
            ):
                raise CatalogError(f"feature '{fid}' has unsafe lib_dep {lib!r}")
            if lib not in libs:
                libs.append(lib)
    for lib in extra_lib_deps or ():
        norm = ai_module_forge.normalize_lib_dep(str(lib))
        if norm and norm not in libs:
            libs.append(norm)

    pio_board = str(board.get("pio_board") or board["board_id"])
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", pio_board):
        raise CatalogError(f"board '{board['board_id']}' has unsafe pio_board {pio_board!r}")
    arduino_variant = board.get("arduino_variant")
    if arduino_variant is not None and not re.fullmatch(
        r"[A-Za-z0-9_.\-]{1,64}", str(arduino_variant)
    ):
        raise CatalogError(
            f"board '{board['board_id']}' has unsafe arduino_variant {arduino_variant!r}"
        )
    arduino_define = str(board.get("arduino_define") or "").strip()

    lines = [
        "; AUTO-GENERATED by backend/compiler.py -- do not edit.",
        "[platformio]",
        f"libdeps_dir = {SHARED_LIBDEPS_DIR.as_posix()}",
        "",
        f"[env:{board['board_id']}]",
        f"platform = {board['platform']}",
        f"board = {pio_board}",
        f"framework = {board['framework']}",
        "monitor_speed = 115200",
        "upload_speed = 921600",
        "build_unflags = -std=gnu++11",
        "build_flags =",
        "    -std=gnu++17",
    ]
    if board.get("pio_board") and board.get("cdc_on_boot"):
        lines.append("    -D ARDUINO_USB_CDC_ON_BOOT=1")
    if board.get("pio_board") and arduino_define and _RE_IDENT.fullmatch(arduino_define):
        lines.append(f"    -D {arduino_define}")
    lines += [f"    {flag}" for flag in flags]

    if board.get("pio_board") and arduino_variant:
        lines.append(f"board_build.variant = {arduino_variant}")
    if board.get("pio_board") and isinstance(board.get("flash_size_mb"), int):
        lines.append(f"board_upload.flash_size = {board['flash_size_mb']}MB")

    if is_esp32:
        lines += ["lib_ignore =", "    RPAsyncTCP", "    ESPAsyncTCP"]
    else:
        lines += ["lib_ignore =", "    RPAsyncTCP", "    AsyncTCP"]

    # Partition tables are an ESP32-only concept. ESP8266 uses a fixed flash
    # layout driven by the linker script, so emitting board_build.partitions for
    # it is at best ignored and at worst a hard build error. Every ESP32 family
    # (S2/S3/C2/C3/C5/C6) uses the same partition-table mechanism.
    if board["chip_family"] in ESP32_FAMILIES:
        lines.append(f"board_build.partitions = {resolved.partition['file']}")

    if libs:
        lines.append("lib_deps =")
        lines += [f"    {lib}" for lib in libs]
    return validate_platformio_ini("\n".join(lines) + "\n")


def render_user_config(
    resolved: ResolvedBuild,
    custom_rule_prompt: Optional[str] = None,
) -> str:
    """Render src/user_config.h from already-validated, already-escaped macros.

    `resolved.defines` contains only canonical tokens produced by the typed rules
    in _CONFIG_RULES. Optional `custom_rule_prompt` is escaped via `cpp_escape()`
    (`\\`, `\"`, `\\n`, `\\r`) so multi-line or quoted AI behavior rules cannot
    break C++ preprocessor syntax.
    """
    out = [
        "#pragma once",
        "// AUTO-GENERATED by backend/compiler.py -- do not edit or commit.",
        "",
    ]
    for macro, rendered in resolved.defines:
        # An empty rendered value is a boolean flag: emit a bare #define.
        out.append(cpp_define(macro, rendered).rstrip())
    prompt_val = (
        custom_rule_prompt
        if custom_rule_prompt is not None
        else getattr(resolved, "custom_rule_prompt", None)
    )
    if (
        isinstance(prompt_val, str)
        and prompt_val.strip()
        and not any(m == "AI_CUSTOM_RULE_PROMPT" for m, _ in resolved.defines)
    ):
        out.append(cpp_define("AI_CUSTOM_RULE_PROMPT", cpp_escape(prompt_val.strip())).rstrip())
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


# Consolidated into backend/sim_verify.py; aliases kept for callers/tests.
find_esptool = sim_verify.find_esptool
qemu_binary = sim_verify.find_qemu


class BuildFailure(Exception):
    """Compilation failed for a reason attributable to the request."""

    def __init__(self, message: str, log: str = "", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.log = log
        self.status = status


def _cleanup_job_artifacts(job_id: str) -> None:
    for path in OUTPUT_DIR.glob(f"{job_id}.*"):
        try:
            path.unlink()
        except OSError:
            pass


def simulate_in_qemu(
    project_dir: Path,
    board_id: str,
    chip_family: str,
    enabled_features: Optional[List[str]] = None,
    *,
    output_dir: Optional[Path] = None,
    artifacts: Optional[Dict[str, str]] = None,
    ota_capable: bool = False,
    max_app_bytes: Optional[int] = None,
    flash_size_mb: int = 4,
    cdc_on_boot: bool = False,
) -> Dict[str, Any]:
    """Run static check, image/partition checks, and 4s QEMU boot test.

    Can be invoked directly with `(project_dir, board_id, chip_family)` after
    `pio run` succeeds, or from `compile_firmware()` with copied `artifacts` in
    `output_dir`. Produces a 4 MB `qemu_flash.bin` inside `project_dir` and
    checks serial UART for `Guru Meditation Error`, `Backtrace:`, or
    `invalid header`.
    """
    build_dir = project_dir / ".pio" / "build" / board_id
    src_dir = output_dir or build_dir
    if artifacts is None:
        resolved_artifacts: Dict[str, str] = {}
        if (build_dir / "firmware.bin").is_file():
            resolved_artifacts["app"] = "firmware.bin"
        if board_flash.is_esp32(chip_family):
            for key, filename, _offset in board_flash.boot_artifacts(chip_family):
                if (build_dir / filename).is_file():
                    resolved_artifacts[key] = filename
            if (build_dir / "boot_app0.bin").is_file():
                resolved_artifacts["boot_app0"] = "boot_app0.bin"
    else:
        resolved_artifacts = artifacts

    flash_bytes = max(4, int(flash_size_mb or 4)) * 1024 * 1024
    return sim_verify.verify_build(
        project_dir,
        env_name=board_id,
        chip_family=chip_family,
        output_dir=src_dir,
        artifacts=resolved_artifacts,
        run_boot=True,
        ota_capable=ota_capable,
        max_app_bytes=max_app_bytes,
        flash_size_bytes=flash_bytes,
        cdc_on_boot=cdc_on_boot,
    )


def _create_source_zip(
    project_dir: Path,
    feature_ids: List[str],
    catalog: Dict[str, Any],
    zip_dst: Path,
) -> List[str]:
    """Bundle a clean standalone PlatformIO ZIP with only selected modules.

    Includes platformio.ini, src/main.cpp, src/user_config.h, shared
    src/modules/device_state.h, and the module headers owned by `feature_ids`.
    Returns the POSIX archive paths written.
    """
    by_id = {f["id"]: f for f in catalog["features"]}
    src_root = (project_dir / "src").resolve()

    candidates: List[Tuple[Path, str]] = [
        (project_dir / "platformio.ini", "platformio.ini"),
        (project_dir / "src" / "main.cpp", "src/main.cpp"),
        (project_dir / "src" / "user_config.h", "src/user_config.h"),
    ]
    shared_state = project_dir / "src" / "modules" / "device_state.h"
    if shared_state.is_file():
        candidates.append((shared_state, "src/modules/device_state.h"))

    ai_rule_hdr = project_dir / "src" / "modules" / "ai_custom_rule_mod.h"
    if ai_rule_hdr.is_file():
        candidates.append((ai_rule_hdr, "src/modules/ai_custom_rule_mod.h"))

    # Include any forged custom_*_mod.h files generated for this isolated workspace build.
    modules_dir = (src_root / "modules").resolve()
    if modules_dir.is_dir():
        for custom_hdr in sorted(modules_dir.glob("custom_*_mod.h")):
            arc = f"src/modules/{custom_hdr.name}"
            if arc not in {a for _p, a in candidates}:
                candidates.append((custom_hdr, arc))

    seen_arcs = {arc for _p, arc in candidates}
    for fid in feature_ids:
        feat = by_id.get(fid)
        if not feat:
            continue
        rel_mod = feat.get("module")
        if not rel_mod or not isinstance(rel_mod, str):
            continue
        mod_path = (src_root / rel_mod).resolve()
        if src_root not in mod_path.parents or not mod_path.is_file():
            continue
        arcname = f"src/{Path(rel_mod).as_posix().lstrip('/')}"
        if arcname not in seen_arcs:
            seen_arcs.add(arcname)
            candidates.append((mod_path, arcname))

    written: List[str] = []
    with zipfile.ZipFile(zip_dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path, arcname in candidates:
            if file_path.is_file():
                zf.write(file_path, arcname=arcname)
                written.append(arcname)
    return written


def _inject_custom_rule_header(project_dir: Path, custom_header_source: Optional[str]) -> None:
    """Write validated AI custom rule header into isolated project_dir and wire main.cpp."""
    if not custom_header_source:
        return
    hdr_path = project_dir / "src" / "modules" / "ai_custom_rule_mod.h"
    hdr_path.write_text(custom_header_source, encoding="utf-8")
    main_path = project_dir / "src" / "main.cpp"
    main_src = main_path.read_text(encoding="utf-8")
    main_src = main_src.replace(
        '#include "modules/device_state.h"',
        '#include "modules/device_state.h"\n#include "modules/ai_custom_rule_mod.h"',
        1,
    )
    main_src = main_src.replace(
        '  Serial.println(F("=== setup complete ==="));',
        '  ai_custom_rule_mod::begin();\n  Serial.println(F("=== setup complete ==="));',
        1,
    )
    main_src = main_src.replace(
        "  delay(2);  // yield to the Wi-Fi/BLE/OTA stacks",
        "  ai_custom_rule_mod::loop();\n  delay(2);  // yield to the Wi-Fi/BLE/OTA stacks",
        1,
    )
    main_path.write_text(main_src, encoding="utf-8")


def _inject_forged_modules(
    project_dir: Path,
    forged_modules: Optional[Sequence[Dict[str, Any]]],
) -> Tuple[List[str], List[str]]:
    """Write validated forged custom_<slug>_mod.h files and wire main.cpp cleanly."""
    extra_flags: List[str] = []
    extra_libs: List[str] = []
    if not forged_modules:
        return extra_flags, extra_libs

    modules_dir = (project_dir / "src" / "modules").resolve()
    main_path = project_dir / "src" / "main.cpp"
    main_src = main_path.read_text(encoding="utf-8")

    for mod in forged_modules:
        slug = str(mod.get("slug") or "")
        code = str(mod.get("code") or "")
        validated = ai_module_forge.validate_forged_header(code, slug)
        if validated is None:
            raise BuildFailure(f"Forged module '{slug}' failed C++ security sandbox", status=400)
        hdr_path = (modules_dir / f"custom_{slug}_mod.h").resolve()
        if hdr_path.parent != modules_dir:
            raise BuildFailure("Invalid forged module path", status=400)
        hdr_path.write_text(validated, encoding="utf-8")
        main_src = ai_module_forge.inject_module_into_main(main_src, mod)
        extra_flags.append(str(mod["flag"]))
        for lib in mod.get("lib_deps") or []:
            norm = ai_module_forge.normalize_lib_dep(str(lib))
            if norm and norm not in extra_libs:
                extra_libs.append(norm)

    main_path.write_text(main_src, encoding="utf-8")
    return extra_flags, extra_libs


_ACTIVE_JOBS_LOCK = threading.Lock()
_ACTIVE_JOBS: Dict[str, Dict[str, Any]] = {}
_RE_CANCEL_JOB_ID = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def _register_job(job_id: str) -> threading.Event:
    cancel_ev = threading.Event()
    with _ACTIVE_JOBS_LOCK:
        _ACTIVE_JOBS[job_id] = {
            "job_id": job_id,
            "processes": [],
            "cancel_event": cancel_ev,
            "cancelled": False,
        }
    return cancel_ev


def _register_job_process(job_id: str, proc: Any) -> None:
    if proc is None:
        return
    terminate_now = False
    with _ACTIVE_JOBS_LOCK:
        entry = _ACTIVE_JOBS.get(job_id)
        if entry is not None:
            entry["processes"].append(proc)
            terminate_now = bool(entry.get("cancelled") or entry["cancel_event"].is_set())
    if terminate_now:
        sim_verify._terminate_proc_tree(proc)


def _unregister_job(job_id: str) -> None:
    with _ACTIVE_JOBS_LOCK:
        _ACTIVE_JOBS.pop(job_id, None)


def compile_firmware(
    resolved: ResolvedBuild,
    catalog: Dict[str, Any],
    *,
    custom_header_source: Optional[str] = None,
    forged_modules: Optional[Sequence[Dict[str, Any]]] = None,
    on_progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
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
    env_name = str(board.get("pio_board") or board["board_id"])
    chip_family = board["chip_family"]
    temp_dir = Path(tempfile.mkdtemp(prefix="esp_build_"))
    job_id = uuid.uuid4().hex
    cancel_event = _register_job(job_id)
    if on_progress is not None:
        on_progress("job_started", {"job_id": job_id, "board_id": board["board_id"]})

    try:
        SHARED_LIBDEPS_DIR.mkdir(parents=True, exist_ok=True)
        project_dir = temp_dir / "proj"
        shutil.copytree(
            BASE_CORE,
            project_dir,
            ignore=shutil.ignore_patterns(".pio", "__pycache__"),
        )

        _inject_custom_rule_header(project_dir, custom_header_source)
        extra_flags, extra_libs = _inject_forged_modules(project_dir, forged_modules)
        try:
            pio_ini_text = validate_platformio_ini(
                render_platformio_ini(
                    resolved,
                    catalog,
                    extra_flags=extra_flags,
                    extra_lib_deps=extra_libs,
                )
            )
        except ValueError as exc:
            raise BuildFailure(str(exc), status=400) from exc
        user_cfg_text = render_user_config(resolved)
        (project_dir / "platformio.ini").write_text(pio_ini_text, encoding="utf-8")
        (project_dir / "src" / "user_config.h").write_text(user_cfg_text, encoding="utf-8")
        main_cpp_text = (project_dir / "src" / "main.cpp").read_text(encoding="utf-8")

        launcher = pio_launcher()
        if not launcher:
            raise BuildFailure(
                "PlatformIO not found; run: pip install -U platformio", status=500
            )

        collected_lines: List[str] = []
        try:
            proc = subprocess.Popen(
                launcher,                   # fixed argv list, never a string
                cwd=str(project_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                shell=False,                # explicit: never a shell
                env={**os.environ, "PLATFORMIO_SETTING_ENABLE_TELEMETRY": "No"},
            )
            _register_job_process(job_id, proc)
        except FileNotFoundError as exc:
            raise BuildFailure(
                "PlatformIO not found; run: pip install -U platformio", status=500
            ) from exc

        pio_done = threading.Event()

        def _pump_pio() -> None:
            stream = getattr(proc, "stdout", None)
            if stream is None:
                pio_done.set()
                return
            try:
                iterator = iter(stream.readline, "") if hasattr(stream, "readline") else iter(stream)
                for raw_line in iterator:
                    clean = str(raw_line).rstrip("\r\n")
                    collected_lines.append(clean)
                    if on_progress is not None and clean:
                        on_progress("pio_line", {"job_id": job_id, "line": clean})
            except (OSError, ValueError):
                pass
            finally:
                pio_done.set()

        reader = threading.Thread(target=_pump_pio, name=f"pio-{job_id[:8]}", daemon=True)
        reader.start()

        deadline = time.monotonic() + float(BUILD_TIMEOUT_SECONDS)
        while not pio_done.is_set():
            if cancel_event.is_set():
                sim_verify._terminate_proc_tree(proc)
                raise BuildFailure(
                    "build cancelled by user",
                    log="\n".join(collected_lines)[-MAX_PIO_LOG_CHARS:],
                    status=499,
                )
            if time.monotonic() >= deadline:
                sim_verify._terminate_proc_tree(proc)
                raise BuildFailure(
                    f"build exceeded {BUILD_TIMEOUT_SECONDS}s",
                    log="\n".join(collected_lines)[-MAX_PIO_LOG_CHARS:],
                    status=504,
                )
            pio_done.wait(timeout=0.15)

        if cancel_event.is_set():
            sim_verify._terminate_proc_tree(proc)
            raise BuildFailure(
                "build cancelled by user",
                log="\n".join(collected_lines)[-MAX_PIO_LOG_CHARS:],
                status=499,
            )

        try:
            rc = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            sim_verify._terminate_proc_tree(proc)
            rc = -1

        if rc != 0:
            combined = "\n".join(collected_lines)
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

        if on_progress is not None:
            on_progress(
                "compiled",
                {
                    "job_id": job_id,
                    "size_bytes": bin_dst.stat().st_size,
                    "partition": resolved.partition["file"],
                },
            )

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

        # --- Simulation & verification step ----------------------------- #
        # Runs pio check (--skip-packages), esptool image-info, binary
        # partition-table / slot-limit validation, and 4s QEMU boot test (or
        # clean fallback when QEMU is unavailable for the host or SoC).
        max_app_bytes = ai_validator.partition_app_limit(
            resolved.partition["file"], chip_family
        )
        flash_mb = int(board.get("flash_size_mb") or 4)
        sim_verify.set_active_verify_hooks(
            cancel_event=cancel_event,
            on_process=lambda p: _register_job_process(job_id, p),
            on_uart_line=(
                (lambda ln: on_progress("uart", {"job_id": job_id, "line": ln}))
                if on_progress is not None
                else None
            ),
        )
        try:
            simulation = simulate_in_qemu(
                project_dir,
                env_name,
                chip_family,
                resolved.feature_ids,
                output_dir=OUTPUT_DIR,
                artifacts=artifacts,
                ota_capable=bool(resolved.partition.get("ota_capable")),
                max_app_bytes=max_app_bytes,
                flash_size_mb=flash_mb,
                cdc_on_boot=bool(board.get("cdc_on_boot")),
            )
        finally:
            sim_verify.clear_active_verify_hooks()
        if cancel_event.is_set():
            _cleanup_job_artifacts(job_id)
            raise BuildFailure("build cancelled by user", status=499)
        simulation["size_bytes"] = bin_dst.stat().st_size
        simulation["pio_log"] = collected_lines[-120:]
        if not simulation["ok"]:
            _cleanup_job_artifacts(job_id)
            raise BuildFailure(
                "firmware compiled but failed simulation verification: "
                + simulation["summary"],
                log="\n".join(simulation["log"])[-MAX_PIO_LOG_CHARS:],
                status=400,
            )

        # Persist merged 4MB full flash binary (bootloader + partitions + boot_app0 + app).
        full_dst = OUTPUT_DIR / f"{job_id}.full.bin"
        qemu_flash_src = project_dir / "qemu_flash.bin"
        if flash_mb <= 4 and qemu_flash_src.is_file():
            shutil.copy2(qemu_flash_src, full_dst)
        else:
            merged_path, _merge_log = sim_verify.merge_flash_image_file(
                project_dir=project_dir,
                chip_family=chip_family,
                artifacts=artifacts,
                output_dir=OUTPUT_DIR,
                ota_capable=bool(resolved.partition.get("ota_capable")),
                flash_size=4 * 1024 * 1024,
                out_filename="full_flash_4mb.bin",
            )
            if merged_path is not None and merged_path.is_file():
                shutil.copy2(merged_path, full_dst)
        if full_dst.is_file():
            artifacts["full_image"] = full_dst.name

        # Bundle clean standalone PlatformIO project ZIP: platformio.ini,
        # src/main.cpp, src/user_config.h, device_state.h, and only selected modules.
        zip_dst = OUTPUT_DIR / f"{job_id}.zip"
        written_zip = _create_source_zip(project_dir, resolved.feature_ids, catalog, zip_dst)
        artifacts["source_zip"] = zip_dst.name
        module_files: List[Dict[str, str]] = []
        for arc in written_zip:
            if arc.startswith("src/modules/") and arc.endswith(".h"):
                src_f = (project_dir / arc).resolve()
                if project_dir.resolve() in src_f.parents and src_f.is_file():
                    module_files.append(
                        {"path": arc, "content": src_f.read_text(encoding="utf-8", errors="replace")}
                    )
        simulation["source_preview"] = {
            "platformio_ini": pio_ini_text,
            "user_config_h": ai_validator._redact_user_config(user_cfg_text),
            "main_cpp": main_cpp_text,
            "modules": written_zip,
            "module_files": module_files,
        }
        if on_progress is not None:
            on_progress("simulated", simulation)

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
                        "checks": simulation.get("checks", []),
                    },
                }
            ),
            encoding="utf-8",
        )
        return job_id, simulation
    finally:
        _unregister_job(job_id)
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


def _validation_stage(
    resolved: ResolvedBuild, validation_log: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Stage 1. Report catalog validation, pin/partition/C++ rules, and AI review."""
    board = resolved.board
    log = [
        f"board {board['board_id']} ({board.get('chip_family', '?')}) "
        f"from features_catalog.json",
        f"features resolved: {', '.join(resolved.feature_ids) or 'none'}",
        f"partition rule -> {resolved.partition['file']} "
        f"({'OTA-capable' if resolved.partition.get('ota_capable') else 'single slot'})",
        f"{len(resolved.defines)} config macro(s) validated and rendered",
    ]
    if validation_log:
        log.extend(validation_log)
    return _stage(
        STAGE_VALIDATE,
        "AI Rule Validation",
        "success",
        f"{len(resolved.feature_ids)} feature(s) · {resolved.partition['file']}",
        log,
    )


def _compile_stage(resolved: ResolvedBuild, simulation: Dict[str, Any]) -> Dict[str, Any]:
    size_bytes = simulation.get("size_bytes")
    size_note = f" ({size_bytes:,} B)" if isinstance(size_bytes, int) else ""
    pio_tail = [str(ln) for ln in (simulation.get("pio_log") or []) if str(ln).strip()][-30:]
    return _stage(
        STAGE_COMPILE,
        "PlatformIO Compile",
        "success",
        f"firmware.bin built{size_note} · {resolved.partition['file']}",
        pio_tail
        + [
            f"pio run ({resolved.board['board_id']})",
            f"partition table {resolved.partition['file']} applied",
            *(
                [f"firmware.bin size: {size_bytes:,} bytes"]
                if isinstance(size_bytes, int)
                else []
            ),
        ],
    )


def _boot_stage(simulation: Dict[str, Any]) -> Dict[str, Any]:
    """Stage 4. Preserve "skipped" cleanly for unsupported QEMU targets/chips."""
    status = simulation["status"]
    ui_status = {"passed": "success", "failed": "error", "skipped": "skipped"}[status]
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
        summary = "Ready to flash (image & partition verified)"
    return _stage(
        STAGE_FLASH,
        "Ready to Flash",
        "success",
        summary,
        [
            f"manifest   /api/manifest/{job_id}.json",
            f"bin        /api/bin/{job_id}.bin",
            f"full-image /api/full-image/{job_id}.bin",
            f"source-zip /api/source-zip/{job_id}.zip",
        ],
    )


def build_pipeline(
    resolved: ResolvedBuild,
    job_id: str,
    simulation: Dict[str, Any],
    validation_log: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """The four console stages, in order."""
    return [
        _validation_stage(resolved, validation_log),
        _compile_stage(resolved, simulation),
        _boot_stage(simulation),
        _flash_stage(job_id, simulation),
    ]


def build_response(
    resolved: ResolvedBuild,
    job_id: str,
    simulation: Dict[str, Any],
    validation_log: Optional[List[str]] = None,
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
        "full_image_url": f"/api/full-image/{job_id}.bin",
        "source_zip_url": f"/api/source-zip/{job_id}.zip",
        "size_bytes": simulation.get("size_bytes"),
        "uart_log": (simulation.get("uart") or "")[-8192:],
        "simulation": {
            "status": simulation["status"],
            "summary": simulation["summary"],
            "machine": simulation["machine"],
            "checks": simulation.get("checks", []),
            "uart_log": (simulation.get("uart") or "")[-8192:],
        },
        "stages": build_pipeline(resolved, job_id, simulation, validation_log),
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
    """Expose the catalog dynamically so newly synced boards/modules show up live."""
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse(catalog, headers={"Cache-Control": "no-store"})


@app.post("/api/build", status_code=201)
def build(req: BuildRequest) -> JSONResponse:
    """Validate, compile, verify/simulate, store artifacts, return the job."""
    return _run_build(req)


@app.post("/api/build/{job_id}/cancel")
def cancel_build(job_id: str) -> JSONResponse:
    """Terminate active pio.exe and qemu-system-*.exe processes for `job_id`."""
    if not _RE_CANCEL_JOB_ID.fullmatch(job_id):
        raise HTTPException(status_code=400, detail="invalid job id")
    with _ACTIVE_JOBS_LOCK:
        entry = _ACTIVE_JOBS.get(job_id)
        if entry is None:
            raise HTTPException(
                status_code=404,
                detail=f"Active build job '{job_id}' not found",
            )
        entry["cancelled"] = True
        entry["cancel_event"].set()
        procs = list(entry["processes"])
    killed = 0
    for proc in procs:
        sim_verify._terminate_proc_tree(proc)
        killed += 1
    return JSONResponse(
        status_code=200,
        content={
            "job_id": job_id,
            "cancelled": True,
            "terminated_processes": killed,
            "status": "cancelled",
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/ai-validate-and-build", status_code=201)
def ai_validate_and_build(req: AiBuildRequest, request: Request) -> JSONResponse:
    """Validate pins, partition limits, C++ syntax & AI rules, then compile & verify.

    Reads optional AI provider credentials (`provider`, `base_url`, `api_key`,
    `model` or `X-AI-*` headers) from request headers, applies SSRF protections,
    runs deterministic + optional AI pre-flight checks before compiling, then
    runs PlatformIO compile + `pio check` + `esptool image-info`/partition check
    + QEMU boot test.
    """
    try:
        creds = ai_validator.extract_ai_credentials(request.headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": str(exc)}) from exc

    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    resolved = resolve_request(req, catalog, allow_unbuildable=True)
    platformio_ini = render_platformio_ini(resolved, catalog)
    user_config_source = render_user_config(resolved)

    rule_errors, validation_log = ai_validator.run_deterministic_rules(
        board=resolved.board,
        feature_ids=resolved.feature_ids,
        partition=resolved.partition,
        merged_config=resolved.merged_config,
        catalog=catalog,
        user_config_source=user_config_source,
    )
    if rule_errors:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "AI rule validation failed",
                "issues": rule_errors,
                "validation_log": validation_log,
            },
        )

    if creds is not None:
        try:
            verdict = ai_validator.call_ai_reviewer(
                creds=creds,
                board=resolved.board,
                feature_ids=resolved.feature_ids,
                partition=resolved.partition,
                merged_config=resolved.merged_config,
                user_config_source=user_config_source,
                platformio_ini=platformio_ini,
                custom_rule_prompt=req.custom_rule_prompt,
            )
        except ValueError as exc:
            logger.warning("AI validation error for %s: %s", creds.provider, exc)
            raise HTTPException(
                status_code=400,
                detail={
                    "error": f"AI provider validation failed: {exc}",
                    "validation_log": validation_log,
                },
            ) from exc

        validation_log.append(
            f"AI reviewer ({creds.provider}/{creds.model}): {verdict['summary']}"
        )
        if not verdict["approved"]:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": f"AI rule check rejected build: {verdict['summary']}",
                    "issues": verdict["issues"] or [verdict["summary"]],
                    "validation_log": validation_log,
                },
            )
    else:
        note = "AI provider headers omitted; deterministic pin, partition, and C++ checks passed"
        if req.custom_rule_prompt:
            note += " (custom_rule_prompt requires AI headers for LLM evaluation)"
        validation_log.append(note)

    if req.dry_run:
        return _dry_run_response(resolved, platformio_ini, user_config_source, validation_log)

    if resolved.board.get("buildable", True) is False:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "board is not buildable on this host",
                "board_id": resolved.board["board_id"],
                "notes": resolved.board.get("notes", ""),
                "validation_log": validation_log,
            },
        )

    return _compile_and_respond(resolved, catalog, validation_log=validation_log)


@app.get("/api/m5burner/search")
def m5burner_search(
    q: str = Query(default="", max_length=120),
    board: Optional[str] = Query(default=None, max_length=64),
    category: Optional[str] = Query(default=None, max_length=40),
    limit: int = Query(default=12, ge=1, le=200),
    strict_board: bool = Query(default=True),
    sort_by: str = Query(default="rank", pattern="^(rank|downloads)$"),
) -> JSONResponse:
    """Query the live M5Burner feed (with local fallback), filtered & ranked by downloads/likes."""
    try:
        catalog = load_catalog()
    except CatalogError:
        catalog = None
    res = m5burner_ai.search_m5burner(
        q=q,
        board_id=board,
        category=category,
        limit=limit,
        catalog=catalog,
        strict_board=strict_board,
        sort_by=sort_by,
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


def _run_or_stream_pipeline(
    wants_stream: bool,
    runner: Callable[[Callable[[Dict[str, Any]], None]], Dict[str, Any]],
):
    """Run a multi-stage synthesis/compile pipeline synchronously (201) or via NDJSON stream."""
    if not wants_stream:
        try:
            result = runner(lambda _e: None)
        except BuildFailure as exc:
            detail: Dict[str, Any] = {"error": exc.message}
            if exc.log:
                detail["log_tail"] = exc.log
            raise HTTPException(status_code=exc.status, detail=detail) from exc
        return JSONResponse(status_code=201, content=result)

    ev_queue: queue.SimpleQueue[Optional[Dict[str, Any]]] = queue.SimpleQueue()

    def worker() -> None:
        try:
            result = runner(ev_queue.put)
            ev_queue.put({"type": "complete", "payload": result})
        except HTTPException as exc:
            err_payload: Dict[str, Any] = {
                "type": "error",
                "status": exc.status_code,
                "detail": exc.detail,
            }
            if isinstance(exc.detail, dict) and any(
                k in exc.detail for k in ("missing_fields", "invalid_fields", "issues", "fields")
            ):
                issues = exc.detail.get("issues")
                err_payload["detail"] = (
                    exc.detail.get("detail")
                    or ("; ".join(str(x) for x in issues) if isinstance(issues, list) and issues else None)
                    or exc.detail.get("error")
                    or "Build validation failed"
                )
                if "missing_fields" in exc.detail:
                    err_payload["missing_fields"] = exc.detail["missing_fields"]
                if "invalid_fields" in exc.detail:
                    err_payload["invalid_fields"] = exc.detail["invalid_fields"]
                elif isinstance(exc.detail.get("fields"), dict):
                    err_payload["invalid_fields"] = exc.detail["fields"]
                if "issues" in exc.detail:
                    err_payload["issues"] = exc.detail["issues"]
            ev_queue.put(err_payload)
        except BuildFailure as exc:
            detail: Dict[str, Any] = {"error": exc.message}
            if exc.log:
                detail["log_tail"] = exc.log
            ev_queue.put({"type": "error", "status": exc.status, "detail": detail})
        except Exception as exc:  # pragma: no cover - defensive stream guard
            logger.exception("pipeline stream error")
            ev_queue.put({"type": "error", "status": 500, "detail": {"error": str(exc)}})
        finally:
            ev_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def ndjson_gen():
        while True:
            item = ev_queue.get()
            if item is None:
                break
            yield json.dumps(item) + "\n"

    return StreamingResponse(
        ndjson_gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _execute_discover_and_merge(
    req: AiDiscoverMergeRequest,
    creds: Optional[ai_validator.AiCredentials],
    catalog: Dict[str, Any],
    emit: Callable[[Dict[str, Any]], None],
    *,
    force_forge_functions: Optional[Sequence[str]] = None,
    max_retries: int = ai_module_forge.MAX_SELF_HEAL_RETRIES,
) -> Dict[str, Any]:
    """Run all 5 discovery -> synthesis/forge -> compile/heal -> QEMU -> release stages."""
    board = resolve_board(req.board_id, catalog)
    if board is None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown board_id",
                "invalid": req.board_id,
                "valid": sorted(catalog["boards"]),
            },
        )
    if board.get("buildable", True) is False:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "board is not buildable on this host",
                "board_id": board["board_id"],
                "notes": board.get("notes", ""),
            },
        )

    # --- Step 1: M5Burner + GitHub Reference Lookup --------------------- #
    parsed_fns = m5burner_ai.parse_requested_functions(req.requested_functions)
    if not parsed_fns and req.features:
        by_id = {f["id"]: f for f in catalog["features"]}
        parsed_fns = [by_id[fid]["name"] for fid in req.features if fid in by_id]

    emit({
        "type": "stage",
        "stage": 1,
        "id": "discover",
        "status": "running",
        "summary": "Querying M5Burner & GitHub source references...",
        "log": [],
    })
    references, disc_logs = m5burner_ai.discover_top_references(
        parsed_fns, board["board_id"], catalog
    )

    custom_targets = list(force_forge_functions or [])
    if not custom_targets:
        custom_targets = [
            fn for fn in parsed_fns if ai_module_forge.is_custom_forge_needed(fn, catalog)
        ]

    github_contexts: List[Tuple[str, Dict[str, Any], List[str], List[str]]] = []
    seen_ref_urls = {r.get("github") for r in references if r.get("github")}
    for fn in custom_targets[:2]:
        gh_ref, gh_files, gh_libs, gh_logs = ai_module_forge.lookup_github_reference(
            fn, board["board_id"], catalog
        )
        disc_logs.extend(gh_logs)
        github_contexts.append((fn, gh_ref, gh_files, gh_libs))
        gh_url = gh_ref.get("github")
        if gh_url and gh_url not in seen_ref_urls:
            seen_ref_urls.add(gh_url)
            references.insert(
                0,
                {
                    "fid": f"gh_{ai_module_forge.make_module_slug(fn)}",
                    "name": gh_ref.get("name") or fn,
                    "author": gh_ref.get("author") or "GitHub OSS",
                    "category": gh_ref.get("category") or "custom",
                    "description": gh_ref.get("description") or f"GitHub source reference for {fn}",
                    "github": gh_url,
                    "downloads": int(gh_ref.get("downloads") or 0),
                    "likes": gh_ref.get("likes"),
                    "tags": [fn],
                    "matched_functions": [fn],
                    "source": "github",
                },
            )

    s1 = _stage(
        "discover",
        "M5Burner + GitHub Repo Discovery",
        "success",
        f"{len(references)} reference(s) ranked without downloading .bin files",
        disc_logs,
    )
    emit({"type": "discovery", "references": references})
    emit({"type": "stage", "stage": 1, **s1})

    # --- Step 2: AI Multi-Function / Custom Module Synthesis ------------ #
    emit({
        "type": "stage",
        "stage": 2,
        "id": "merge",
        "status": "running",
        "summary": "Synthesizing C++ drivers, dependencies, and safe GPIO layout...",
        "log": [],
    })
    unsupported = _UNSUPPORTED_FEATURES_BY_CHIP.get(board["chip_family"], frozenset())
    synth = m5burner_ai.synthesize_functions(
        board=board,
        catalog=catalog,
        requested_functions=parsed_fns,
        explicit_features=req.features,
        user_config=req.config,
        custom_rule_prompt=req.custom_rule_prompt,
        references=references,
        unsupported_features=unsupported,
        creds=creds,
    )

    forged_modules: List[Dict[str, Any]] = []
    forge_logs: List[str] = []
    seen_slugs = set()
    for fn, gh_ref, gh_files, gh_libs in github_contexts:
        forged, flogs = ai_module_forge.synthesize_custom_module(
            requested_function=fn,
            board=board,
            github_ref=gh_ref,
            github_files=gh_files,
            discovered_libs=gh_libs,
            custom_rule_prompt=req.custom_rule_prompt,
            creds=creds,
        )
        if forged["slug"] not in seen_slugs:
            seen_slugs.add(forged["slug"])
            forged_modules.append(forged)
        forge_logs.extend(flogs)
        emit({
            "type": "forge_module",
            "slug": forged["slug"],
            "filename": forged["filename"],
            "github_url": forged["github_url"],
            "lib_deps": forged["lib_deps"],
        })

    merged_req = BuildRequest(
        board_id=board["board_id"],
        features=synth["feature_ids"],
        config=synth["config"],
        platform=req.platform,
    )
    try:
        resolved = resolve_request(merged_req, catalog)
        pio_ini = render_platformio_ini(
            resolved,
            catalog,
            extra_flags=[m["flag"] for m in forged_modules],
            extra_lib_deps=[lib for m in forged_modules for lib in (m.get("lib_deps") or [])],
        )
        user_cfg = render_user_config(resolved)
        rule_errors, rule_logs = ai_validator.run_deterministic_rules(
            board=resolved.board,
            feature_ids=resolved.feature_ids,
            partition=resolved.partition,
            merged_config=resolved.merged_config,
            catalog=catalog,
            user_config_source=user_cfg,
        )
        merge_logs = list(synth["logs"]) + forge_logs + rule_logs
        if rule_errors:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "synthesized configuration failed validation",
                    "issues": rule_errors,
                    "validation_log": merge_logs,
                },
            )
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            issues = exc.detail.get("issues")
            err_summary = (
                exc.detail.get("detail")
                or ("; ".join(str(x) for x in issues) if isinstance(issues, list) and issues else None)
                or exc.detail.get("error")
                or "Stage 2 merge validation failed"
            )
            missing_list = exc.detail.get("missing_fields")
            invalid_dict = exc.detail.get("invalid_fields")
            issue_list = exc.detail.get("issues")
        else:
            err_summary = str(exc.detail)
            missing_list = None
            invalid_dict = None
            issue_list = None
        err_logs = list(synth["logs"]) + forge_logs
        if isinstance(invalid_dict, dict) and invalid_dict:
            err_logs.extend(str(msg) for msg in invalid_dict.values())
        elif isinstance(missing_list, list) and missing_list:
            err_logs.append(f"Missing required config fields: {', '.join(map(str, missing_list))}")
        if isinstance(issue_list, list) and not (isinstance(invalid_dict, dict) and invalid_dict):
            err_logs.extend(str(item) for item in issue_list)
        emit({
            "type": "stage",
            "stage": 2,
            "id": "merge",
            "status": "error",
            "summary": err_summary,
            "log": err_logs,
        })
        raise
    forge_note = f" + {len(forged_modules)} forged C++ module(s)" if forged_modules else ""
    s2 = _stage(
        "merge",
        "AI C++ Function Forge & Merge",
        "success",
        f"{len(resolved.feature_ids)} module(s){forge_note} · {resolved.partition['file']}",
        merge_logs,
    )
    emit({"type": "synthesis", "features": resolved.feature_ids, "partition": resolved.partition["file"]})
    emit({"type": "stage", "stage": 2, **s2})

    # --- Step 3 & 4: Self-Healing PlatformIO Compile -> QEMU Boot Test -- #
    emit({
        "type": "stage",
        "stage": 3,
        "id": "compile",
        "status": "running",
        "summary": f"Compiling {board['board_id']} via PlatformIO" + (" (self-healing armed)..." if forged_modules else "..."),
        "log": [f"pio run ({board['board_id']})"],
    })

    streamed_uart_count = 0

    def on_compile_progress(event: str, data: Dict[str, Any]) -> None:
        nonlocal streamed_uart_count
        if event == "job_started":
            emit({"type": "job", "job_id": data.get("job_id")})
        elif event == "pio_line":
            ln = str(data.get("line") or "")
            if ln:
                emit({"type": "pio_stdout", "stage": 3, "line": ln, "job_id": data.get("job_id")})
        elif event == "uart":
            ln = str(data.get("line") or "")
            if ln:
                streamed_uart_count += 1
                emit({"type": "uart", "line": ln, "job_id": data.get("job_id")})
        elif event == "compiled":
            sz = data.get("size_bytes")
            s3_done = _stage(
                "compile",
                "PlatformIO Compile" + (" (Self-Healing)" if forged_modules else ""),
                "success",
                f"firmware.bin built ({sz:,} B) · {data.get('partition')}",
                [f"pio run ({board['board_id']})", f"firmware.bin size: {sz:,} bytes"],
            )
            emit({"type": "stage", "stage": 3, **s3_done})
            chip = board["chip_family"]
            matched_mb = min(16, max(4, int(board.get("flash_size_mb") or 4)))
            boot_summary = (
                f"Booting {matched_mb} MB image in QEMU ({chip})..."
                if chip in sim_verify.QEMU_MACHINES
                else f"Verifying image & partitions ({chip}; QEMU skipped)..."
            )
            emit({
                "type": "stage",
                "stage": 4,
                "id": "boot",
                "status": "running",
                "summary": boot_summary,
                "log": ["Running pio check, esptool image-info, and QEMU boot verification..."],
            })

    repair_logs: List[str] = []
    if forged_modules:
        primary_forged = forged_modules[0]
        # Note: if 2 custom targets were forged together cleanly, include secondary modules in extra_mods via compile wrapper
        if len(forged_modules) > 1:
            extra_tail = forged_modules[1:]

            def compile_multi(res_b, cat, *, custom_header_source=None, forged_modules=None, on_progress=None):
                combined = list(forged_modules or []) + extra_tail
                return compile_firmware(
                    res_b,
                    cat,
                    custom_header_source=custom_header_source,
                    forged_modules=combined,
                    on_progress=on_progress,
                )

            compile_runner = compile_multi
        else:
            compile_runner = compile_firmware

        job_id, simulation, healed_primary, repair_logs = ai_module_forge.forge_compile_and_heal(
            compile_fn=compile_runner,
            resolved=resolved,
            catalog=catalog,
            forged_module=primary_forged,
            custom_header_source=synth["custom_header_source"],
            creds=creds,
            max_retries=max_retries,
            on_progress=on_compile_progress,
            emit=emit,
        )
        forged_modules[0] = healed_primary
    else:
        job_id, simulation = compile_firmware(
            resolved,
            catalog,
            custom_header_source=synth["custom_header_source"],
            on_progress=on_compile_progress,
        )

    s3 = _compile_stage(resolved, simulation)
    if repair_logs:
        s3["log"] = list(s3.get("log") or []) + repair_logs
    s4 = _boot_stage(simulation)
    emit({"type": "stage", "stage": 4, **s4})
    if streamed_uart_count == 0:
        for ln in (simulation.get("uart") or "").splitlines()[-40:]:
            if ln.strip():
                emit({"type": "uart", "line": ln.rstrip()})

    # --- Step 5: Artifact Release --------------------------------------- #
    s5 = _flash_stage(job_id, simulation)
    emit({"type": "stage", "stage": 5, **s5})

    resp = build_response(resolved, job_id, simulation, validation_log=merge_logs)
    resp["references"] = references
    preview = dict(
        simulation.get("source_preview")
        or {
            "platformio_ini": pio_ini,
            "user_config_h": user_cfg,
            "main_cpp": (BASE_CORE / "src" / "main.cpp").read_text(encoding="utf-8"),
            "modules": [],
        }
    )
    if "user_config_h" in preview:
        preview["user_config_h"] = ai_validator._redact_user_config(
            str(preview["user_config_h"])
        )
    if forged_modules:
        mod_files = list(preview.get("module_files") or [])
        seen_paths = {mf.get("path") for mf in mod_files if isinstance(mf, dict)}
        for fm in forged_modules:
            arc = f"src/{fm['module_relpath']}"
            if arc not in seen_paths:
                mod_files.append({"path": arc, "content": fm["code"]})
        preview["module_files"] = mod_files
    resp["source_preview"] = preview
    resp["forged_modules"] = forged_modules
    resp["forged_module"] = forged_modules[0] if forged_modules else None
    resp["repair_logs"] = repair_logs
    resp["synthesized"] = {
        "requested_functions": synth["requested_functions"],
        "selected_features": resolved.feature_ids,
        "partition": resolved.partition["file"],
        "ai_used": synth["ai_used"] or any(fm.get("ai_used") for fm in forged_modules),
        "summary": synth["summary"],
        "config": ai_validator._redact_config_dict(resolved.merged_config),
    }
    resp["stages"] = [s1, s2, s3, s4, s5]
    return resp


@app.post("/api/ai-discover-and-merge", status_code=201)
def ai_discover_and_merge(
    req: AiDiscoverMergeRequest,
    request: Request,
    stream: bool = Query(default=False),
):
    """5-step M5Burner + GitHub discovery -> AI C++ forge/merge -> self-heal compile -> QEMU -> artifacts."""
    try:
        creds = ai_validator.extract_ai_credentials(request.headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": str(exc)}) from exc

    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    wants_stream = stream or (
        "application/x-ndjson" in (request.headers.get("accept") or "").lower()
    )
    return _run_or_stream_pipeline(
        wants_stream,
        lambda emit: _execute_discover_and_merge(req, creds, catalog, emit),
    )


@app.post("/api/ai-forge-module", status_code=201)
def ai_forge_module(
    req: AiForgeModuleRequest,
    request: Request,
    stream: bool = Query(default=False),
):
    """GitHub-backed AI custom C++ module forge + 3-attempt self-healing compile & QEMU verification."""
    try:
        creds = ai_validator.extract_ai_credentials(request.headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": str(exc)}) from exc

    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    merge_req = AiDiscoverMergeRequest(
        board_id=req.board_id,
        features=req.features,
        config=req.config,
        platform=req.platform,
        custom_rule_prompt=req.custom_rule_prompt,
        requested_functions=[req.requested_function],
    )
    wants_stream = stream or (
        "application/x-ndjson" in (request.headers.get("accept") or "").lower()
    )
    return _run_or_stream_pipeline(
        wants_stream,
        lambda emit: _execute_discover_and_merge(
            merge_req,
            creds,
            catalog,
            emit,
            force_forge_functions=[req.requested_function],
            max_retries=req.max_retries,
        ),
    )


def _finalize_pipeline_payload(
    *,
    resolved: ResolvedBuild,
    job_id: str,
    simulation: Dict[str, Any],
    pio_ini: str,
    user_cfg: str,
    merge_logs: List[str],
    repair_logs: List[str],
    references: List[Dict[str, Any]],
    forged_modules: List[Dict[str, Any]],
    requested_functions: List[str],
    ai_used: bool,
    summary: str,
    stages: List[Dict[str, Any]],
    emit: Callable[[Dict[str, Any]], None],
    emit_uart: bool = True,
) -> Dict[str, Any]:
    """Assemble Stages 3-5, redact secrets in previews, and attach artifacts."""
    s3, s4, s5 = stages[2], stages[3], stages[4]
    emit({"type": "stage", "stage": 4, **s4})
    if emit_uart:
        for ln in (simulation.get("uart") or "").splitlines()[-40:]:
            if ln.strip():
                emit({"type": "uart", "line": ln.rstrip()})
    emit({"type": "stage", "stage": 5, **s5})

    resp = build_response(resolved, job_id, simulation, validation_log=merge_logs)
    resp["references"] = references
    preview = dict(
        simulation.get("source_preview")
        or {
            "platformio_ini": pio_ini,
            "user_config_h": user_cfg,
            "main_cpp": (BASE_CORE / "src" / "main.cpp").read_text(encoding="utf-8"),
            "modules": [],
        }
    )
    if "user_config_h" in preview:
        preview["user_config_h"] = ai_validator._redact_user_config(
            str(preview["user_config_h"])
        )
    if forged_modules:
        mod_files = list(preview.get("module_files") or [])
        seen_paths = {mf.get("path") for mf in mod_files if isinstance(mf, dict)}
        for fm in forged_modules:
            arc = f"src/{fm['module_relpath']}"
            if arc not in seen_paths:
                mod_files.append({"path": arc, "content": fm["code"]})
        preview["module_files"] = mod_files
    resp["source_preview"] = preview
    resp["forged_modules"] = forged_modules
    resp["forged_module"] = forged_modules[0] if forged_modules else None
    resp["repair_logs"] = repair_logs
    resp["synthesized"] = {
        "requested_functions": requested_functions,
        "selected_features": resolved.feature_ids,
        "partition": resolved.partition["file"],
        "ai_used": ai_used,
        "summary": summary,
        "config": ai_validator._redact_config_dict(resolved.merged_config),
    }
    resp["stages"] = [stages[0], stages[1], s3, s4, s5]
    return resp


def _execute_merge_selected_functions(
    req: MergeSelectedFunctionsRequest,
    creds: Optional[ai_validator.AiCredentials],
    catalog: Dict[str, Any],
    emit: Callable[[Dict[str, Any]], None],
) -> Dict[str, Any]:
    """Cross-firmware split-function merge: catalog #ifdef modules + GitHub-backed AI forge + compile + QEMU."""
    board = resolve_board(req.board_id, catalog)
    if board is None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unknown board_id",
                "invalid": req.board_id,
                "valid": sorted(catalog["boards"]),
            },
        )
    if board.get("buildable", True) is False:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "board is not buildable on this host",
                "board_id": board["board_id"],
                "notes": board.get("notes", ""),
            },
        )

    by_id = {f["id"]: f for f in catalog["features"]}

    # --- Step 1: Collect parent firmware references & GitHub contexts --- #
    emit({
        "type": "stage",
        "stage": 1,
        "id": "discover",
        "status": "running",
        "summary": "Resolving cross-firmware parent repos & GitHub module references...",
        "log": [],
    })

    disc_logs: List[str] = []
    references_by_key: Dict[str, Dict[str, Any]] = {}
    catalog_requests: List[str] = []
    forge_items: List[m5burner_splitter.SelectedSplitFunctionInput] = []
    forge_meta_entries: List[Dict[str, Any]] = []
    merged_sources_meta: List[Dict[str, Any]] = []

    for item in req.selected_functions:
        fw_name = (item.source_firmware_name or "M5Burner Custom").strip()
        gh_url = m5burner_ai._sanitize_github_url(
            item.source_github
            or ((item.forge_spec or {}).get("github_url") if isinstance(item.forge_spec, dict) else "")
        )
        ref_key = (item.source_fid or fw_name).lower()
        if ref_key not in references_by_key:
            references_by_key[ref_key] = {
                "fid": item.source_fid or re.sub(r"[^a-z0-9]+", "_", fw_name.lower()).strip("_")[:48] or "ref",
                "name": fw_name,
                "author": item.source_author or "Community",
                "category": item.category or "custom",
                "description": f"Cross-firmware source for {item.function_name}",
                "github": gh_url,
                "downloads": int(item.downloads or 0),
                "likes": None,
                "tags": [],
                "matched_functions": [item.function_name],
                "source": "splitter",
            }
        else:
            mf = references_by_key[ref_key]["matched_functions"]
            if item.function_name not in mf:
                mf.append(item.function_name)

        if item.mapped_module_id:
            if item.mapped_module_id not in by_id:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "unknown mapped_module_id",
                        "invalid": item.mapped_module_id,
                        "func_id": item.func_id,
                    },
                )
            if item.mapped_module_id not in catalog_requests:
                catalog_requests.append(item.mapped_module_id)
            merged_sources_meta.append({
                "func_id": item.func_id,
                "function_name": item.function_name,
                "source_firmware_name": fw_name,
                "source_github": gh_url,
                "mode": "catalog",
                "mapped_module_id": item.mapped_module_id,
            })
        else:
            forge_items.append(item)
            meta_entry: Dict[str, Any] = {
                "func_id": item.func_id,
                "function_name": item.function_name,
                "source_firmware_name": fw_name,
                "source_github": gh_url,
                "mode": "forged",
                "mapped_module_id": None,
            }
            forge_meta_entries.append(meta_entry)
            merged_sources_meta.append(meta_entry)

    references = sorted(
        references_by_key.values(),
        key=lambda r: int(r.get("downloads") or 0),
        reverse=True,
    )
    disc_logs.append(
        f"Cherry-picked {len(req.selected_functions)} function(s) across {len(references)} M5Burner firmware(s): "
        + ", ".join(r["name"] for r in references)
    )
    disc_logs.append(
        f"Plan: {len(catalog_requests)} catalog #ifdef module(s) + {len(forge_items)} custom AI-forged module(s)"
    )

    github_contexts: List[Tuple[m5burner_splitter.SelectedSplitFunctionInput, str, Dict[str, Any], List[str], List[str]]] = []
    used_slugs: set[str] = set()
    for idx, f_item in enumerate(forge_items):
        spec = f_item.forge_spec if isinstance(f_item.forge_spec, dict) else {}
        requested_fn = str(spec.get("requested_function") or f_item.function_name).strip()[:240]
        raw_slug = str(spec.get("slug") or ai_module_forge.make_module_slug(requested_fn)).strip().lower()
        unique_slug = m5burner_splitter.allocate_unique_slug(raw_slug, used_slugs)
        parent_gh = m5burner_ai._sanitize_github_url(
            f_item.source_github or spec.get("github_url")
        )
        gh_ref, gh_files, gh_libs, gh_logs = ai_module_forge.lookup_github_reference(
            requested_fn,
            board["board_id"],
            catalog,
            explicit_github_url=parent_gh or None,
            source_firmware_name=f_item.source_firmware_name,
            source_author=f_item.source_author,
            downloads=f_item.downloads,
        )
        for lib in spec.get("suggested_lib_deps") or []:
            norm = ai_module_forge.normalize_lib_dep(str(lib))
            if norm and norm not in gh_libs:
                gh_libs.append(norm)
        disc_logs.extend(gh_logs)
        github_contexts.append((f_item, unique_slug, gh_ref, gh_files, gh_libs))
        forge_meta_entries[idx]["forged_slug"] = unique_slug

    s1 = _stage(
        "discover",
        "Cross-Firmware Selection & GitHub Context",
        "success",
        f"{len(references)} source firmware(s) · {len(catalog_requests)} catalog + {len(forge_items)} forged",
        disc_logs,
    )
    emit({"type": "discovery", "references": references})
    emit({"type": "stage", "stage": 1, **s1})

    # --- Step 2: Catalog Mapping + Defaults + AI Custom Module Forge ---- #
    emit({
        "type": "stage",
        "stage": 2,
        "id": "merge",
        "status": "running",
        "summary": "Merging catalog #ifdef modules, GPIOs & forging custom C++ drivers...",
        "log": [],
    })

    unsupported = _UNSUPPORTED_FEATURES_BY_CHIP.get(board["chip_family"], frozenset())
    combined_explicit = list(dict.fromkeys([*catalog_requests, *req.features]))
    feature_ids, map_logs = m5burner_ai._deterministic_map_features(
        [],
        combined_explicit,
        None,
        board,
        catalog,
        unsupported,
    )

    if not feature_ids and not github_contexts:
        raise HTTPException(
            status_code=400,
            detail={
                "error": f"No selected functions are supported on {board['chip_family']}",
                "issues": map_logs or ["All selected functions were incompatible with target chip"],
            },
        )

    merged_config, cfg_warnings = m5burner_ai._synthesize_safe_config(
        board, feature_ids, catalog, req.config
    )
    # Auto-fill safe lab defaults for any omitted required network/service fields
    # when merging cherry-picked M5Burner functions so builds compile cleanly out-of-the-box.
    splitter_service_defaults: Dict[str, str] = {
        "wifi_ssid": "ESP-Studio-Lab",
        "wifi_pass": "configureme123",
        "mqtt_broker": "test.mosquitto.org",
        "webhook_url": "https://httpbin.org/post",
        "ws_host": "echo.websocket.events",
        "ota_password": "otapassword1",
    }
    auto_filled_network: List[str] = []
    for fid in feature_ids:
        for req_k in by_id[fid].get("config_fields", []) or []:
            if req_k in splitter_service_defaults and (
                req_k not in merged_config or str(merged_config[req_k]).strip() == ""
            ):
                merged_config[req_k] = splitter_service_defaults[req_k]
                auto_filled_network.append(req_k)

    synth_logs = list(map_logs) + list(cfg_warnings)
    if auto_filled_network:
        synth_logs.append(
            "Applied splitter lab defaults for omitted field(s): "
            + ", ".join(auto_filled_network)
            + " (update before field deployment)"
        )

    custom_header_source: Optional[str] = None
    ai_used = False
    summary_text = (
        f"Cross-firmware merge ({len(feature_ids)} catalog + {len(github_contexts)} forged modules)"
    )

    if req.custom_rule_prompt and creds is not None:
        custom_synth = m5burner_ai.synthesize_functions(
            board=board,
            catalog=catalog,
            requested_functions=[fn.function_name for fn in req.selected_functions],
            explicit_features=feature_ids,
            user_config=merged_config,
            custom_rule_prompt=req.custom_rule_prompt,
            references=references,
            unsupported_features=unsupported,
            creds=creds,
        )
        custom_header_source = custom_synth.get("custom_header_source")
        ai_used = bool(custom_synth.get("ai_used"))
        if custom_synth.get("summary"):
            summary_text = str(custom_synth["summary"])[:220]
        synth_logs.extend(custom_synth.get("logs") or [])
        feature_ids = custom_synth["feature_ids"]
        merged_config = custom_synth["config"]

    forged_modules: List[Dict[str, Any]] = []
    forge_logs: List[str] = []
    for f_item, unique_slug, gh_ref, gh_files, gh_libs in github_contexts:
        spec = f_item.forge_spec if isinstance(f_item.forge_spec, dict) else {}
        requested_fn = str(spec.get("requested_function") or f_item.function_name).strip()[:240]
        forged, flogs = ai_module_forge.synthesize_custom_module(
            requested_function=requested_fn,
            board=board,
            github_ref=gh_ref,
            github_files=gh_files,
            discovered_libs=gh_libs,
            custom_rule_prompt=req.custom_rule_prompt,
            creds=creds,
            slug_override=unique_slug,
        )
        forged_modules.append(forged)
        forge_logs.extend(flogs)
        emit({
            "type": "forge_module",
            "slug": forged["slug"],
            "filename": forged["filename"],
            "github_url": forged["github_url"],
            "lib_deps": forged["lib_deps"],
        })

    merged_req = BuildRequest(
        board_id=board["board_id"],
        features=feature_ids,
        config=merged_config,
        platform=req.platform,
    )
    try:
        resolved = resolve_request(merged_req, catalog)
        pio_ini = render_platformio_ini(
            resolved,
            catalog,
            extra_flags=[m["flag"] for m in forged_modules],
            extra_lib_deps=[lib for m in forged_modules for lib in (m.get("lib_deps") or [])],
        )
        user_cfg = render_user_config(resolved)
        rule_errors, rule_logs = ai_validator.run_deterministic_rules(
            board=resolved.board,
            feature_ids=resolved.feature_ids,
            partition=resolved.partition,
            merged_config=resolved.merged_config,
            catalog=catalog,
            user_config_source=user_cfg,
        )
        merge_logs = synth_logs + forge_logs + rule_logs
        if rule_errors:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "merged cross-firmware configuration failed validation",
                    "issues": rule_errors,
                    "validation_log": merge_logs,
                },
            )
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            issues = exc.detail.get("issues")
            err_summary = (
                exc.detail.get("detail")
                or ("; ".join(str(x) for x in issues) if isinstance(issues, list) and issues else None)
                or exc.detail.get("error")
                or "Stage 2 merge validation failed"
            )
            missing_list = exc.detail.get("missing_fields")
            invalid_dict = exc.detail.get("invalid_fields")
            issue_list = exc.detail.get("issues")
        else:
            err_summary = str(exc.detail)
            missing_list = None
            invalid_dict = None
            issue_list = None
        err_logs = synth_logs + forge_logs
        if isinstance(invalid_dict, dict) and invalid_dict:
            err_logs.extend(str(msg) for msg in invalid_dict.values())
        elif isinstance(missing_list, list) and missing_list:
            err_logs.append(f"Missing required config fields: {', '.join(map(str, missing_list))}")
        if isinstance(issue_list, list) and not (isinstance(invalid_dict, dict) and invalid_dict):
            err_logs.extend(str(x) for x in issue_list)
        emit({
            "type": "stage",
            "stage": 2,
            "id": "merge",
            "status": "error",
            "summary": err_summary,
            "log": err_logs,
        })
        raise

    forge_note = f" + {len(forged_modules)} forged C++ module(s)" if forged_modules else ""
    s2 = _stage(
        "merge",
        "AI C++ Function Forge & Merge",
        "success",
        f"{len(resolved.feature_ids)} catalog module(s){forge_note} · {resolved.partition['file']}",
        merge_logs,
    )
    emit({"type": "synthesis", "features": resolved.feature_ids, "partition": resolved.partition["file"]})
    emit({"type": "stage", "stage": 2, **s2})

    # --- Step 3 & 4: Self-Healing PlatformIO Compile -> QEMU Boot Test -- #
    emit({
        "type": "stage",
        "stage": 3,
        "id": "compile",
        "status": "running",
        "summary": f"Compiling unified {board['board_id']} .bin via PlatformIO" + (" (self-healing armed)..." if forged_modules else "..."),
        "log": [f"pio run ({board['board_id']})"],
    })

    streamed_uart_count = 0

    def on_compile_progress(event: str, data: Dict[str, Any]) -> None:
        nonlocal streamed_uart_count
        if event == "job_started":
            emit({"type": "job", "job_id": data.get("job_id")})
        elif event == "pio_line":
            ln = str(data.get("line") or "")
            if ln:
                emit({"type": "pio_stdout", "stage": 3, "line": ln, "job_id": data.get("job_id")})
        elif event == "uart":
            ln = str(data.get("line") or "")
            if ln:
                streamed_uart_count += 1
                emit({"type": "uart", "line": ln, "job_id": data.get("job_id")})
        elif event == "compiled":
            sz = data.get("size_bytes")
            s3_done = _stage(
                "compile",
                "PlatformIO Compile" + (" (Self-Healing)" if forged_modules else ""),
                "success",
                f"firmware.bin built ({sz:,} B) · {data.get('partition')}",
                [f"pio run ({board['board_id']})", f"firmware.bin size: {sz:,} bytes"],
            )
            emit({"type": "stage", "stage": 3, **s3_done})
            chip = board["chip_family"]
            matched_mb = min(16, max(4, int(board.get("flash_size_mb") or 4)))
            boot_summary = (
                f"Booting {matched_mb} MB image in QEMU ({chip})..."
                if chip in sim_verify.QEMU_MACHINES
                else f"Verifying image & partitions ({chip}; QEMU skipped)..."
            )
            emit({
                "type": "stage",
                "stage": 4,
                "id": "boot",
                "status": "running",
                "summary": boot_summary,
                "log": ["Running pio check, esptool image-info, and QEMU boot verification..."],
            })

    repair_logs: List[str] = []
    if forged_modules:
        job_id, simulation, forged_modules, repair_logs = ai_module_forge.forge_compile_and_heal_many(
            compile_fn=compile_firmware,
            resolved=resolved,
            catalog=catalog,
            forged_modules=forged_modules,
            custom_header_source=custom_header_source,
            creds=creds,
            max_retries=req.max_retries,
            on_progress=on_compile_progress,
            emit=emit,
        )
    else:
        job_id, simulation = compile_firmware(
            resolved,
            catalog,
            custom_header_source=custom_header_source,
            on_progress=on_compile_progress,
        )

    s3 = _compile_stage(resolved, simulation)
    if repair_logs:
        s3["log"] = list(s3.get("log") or []) + repair_logs
    s4 = _boot_stage(simulation)
    s5 = _flash_stage(job_id, simulation)

    resp = _finalize_pipeline_payload(
        resolved=resolved,
        job_id=job_id,
        simulation=simulation,
        pio_ini=pio_ini,
        user_cfg=user_cfg,
        merge_logs=merge_logs,
        repair_logs=repair_logs,
        references=references,
        forged_modules=forged_modules,
        requested_functions=[fn.function_name for fn in req.selected_functions],
        ai_used=ai_used or any(fm.get("ai_used") for fm in forged_modules),
        summary=summary_text,
        stages=[s1, s2, s3, s4, s5],
        emit=emit,
        emit_uart=(streamed_uart_count == 0),
    )
    resp["merged_sources"] = merged_sources_meta
    return resp


@app.post("/api/m5burner/merge-selected-functions", status_code=201)
def m5burner_merge_selected_functions(
    req: MergeSelectedFunctionsRequest,
    request: Request,
    stream: bool = Query(default=False),
):
    """Merge cherry-picked functions across multiple M5Burner firmwares into one verified .bin."""
    try:
        creds = ai_validator.extract_ai_credentials(request.headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": str(exc)}) from exc

    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    wants_stream = stream or (
        "application/x-ndjson" in (request.headers.get("accept") or "").lower()
    )
    return _run_or_stream_pipeline(
        wants_stream,
        lambda emit: _execute_merge_selected_functions(req, creds, catalog, emit),
    )


@app.post("/api/catalog/save-custom-module")
def save_custom_module(req: SaveCustomModuleRequest) -> JSONResponse:
    """Persist a verified custom_<slug>_mod.h into firmware_core and register it in features_catalog.json."""
    if not ai_module_forge._RE_SLUG.fullmatch(req.slug):
        raise HTTPException(status_code=400, detail={"error": "invalid custom module slug"})

    validated_code = ai_module_forge.validate_forged_header(req.code, req.slug)
    if validated_code is None:
        raise HTTPException(
            status_code=400,
            detail={"error": "module header failed C++ security/syntax validation"},
        )

    flag = (req.flag or f"FEATURE_CUSTOM_{req.slug.upper()}").strip().upper()
    if not re.fullmatch(r"FEATURE_CUSTOM_[A-Z0-9_]{2,40}", flag):
        raise HTTPException(status_code=400, detail={"error": "invalid custom feature macro flag"})

    clean_libs: List[str] = []
    for raw_lib in req.lib_deps:
        norm = ai_module_forge.normalize_lib_dep(raw_lib)
        if norm is None:
            raise HTTPException(
                status_code=400,
                detail={"error": f"unsafe or unsupported PlatformIO lib_dep {raw_lib!r}"},
            )
        if norm not in clean_libs:
            clean_libs.append(norm)

    gh_url = m5burner_ai._sanitize_github_url(req.github_url) if req.github_url else ""

    try:
        catalog = load_catalog()
    except CatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    feature_id = f"custom_{req.slug}"
    modules_dir = (BASE_CORE / "src" / "modules").resolve()
    modules_dir.mkdir(parents=True, exist_ok=True)
    hdr_path = (modules_dir / f"custom_{req.slug}_mod.h").resolve()
    if hdr_path.parent != modules_dir:
        raise HTTPException(status_code=400, detail={"error": "invalid target header path"})

    mod_meta = {
        "slug": req.slug,
        "flag": flag,
        "module_relpath": f"modules/custom_{req.slug}_mod.h",
        "namespace": f"custom_{req.slug}_mod",
        "init_fn": f"init_{req.slug}",
        "tick_fn": f"tick_{req.slug}",
    }

    # 1. Write custom_<slug>_mod.h into firmware_core/src/modules/
    hdr_path.write_text(validated_code, encoding="utf-8")

    # 2. Wire idempotently into firmware_core/src/main.cpp
    main_path = BASE_CORE / "src" / "main.cpp"
    if main_path.is_file():
        updated_main = ai_module_forge.inject_module_into_main(
            main_path.read_text(encoding="utf-8"), mod_meta
        )
        main_path.write_text(updated_main, encoding="utf-8")

    # 3. Register / update entry in features_catalog.json
    new_entry: Dict[str, Any] = {
        "id": feature_id,
        "name": req.name.strip()[:80],
        "category": req.category.strip()[:40],
        "flag": flag,
        "module": f"modules/custom_{req.slug}_mod.h",
        "requires": [],
        "lib_deps": clean_libs,
        "config_fields": [],
        "optional_config_fields": [],
        "pin_type": None,
        "description": req.description.strip() or f"AI-forged module ({req.slug})",
        "forged": True,
        **({"source_repo": gh_url} if gh_url else {}),
    }
    features_list = [f for f in catalog["features"] if f.get("id") != feature_id]
    features_list.append(new_entry)
    catalog["features"] = features_list
    CATALOG_PATH.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")

    return JSONResponse(
        {
            "saved": True,
            "feature_id": feature_id,
            "flag": flag,
            "module_path": f"firmware_core/src/modules/custom_{req.slug}_mod.h",
            "lib_deps": clean_libs,
            "github_url": gh_url,
            "feature": new_entry,
        },
        status_code=200,
    )


def _dry_run_response(
    resolved: ResolvedBuild,
    platformio_ini: str,
    user_config_source: str,
    validation_log: List[str],
) -> JSONResponse:
    """Return full validation, pin resolution, and rendered sources without invoking pio run or QEMU."""
    return JSONResponse(
        status_code=200,
        content={
            "status": "dry_run_ok",
            "board_id": resolved.board["board_id"],
            "chip_family": resolved.board["chip_family"],
            "features": resolved.feature_ids,
            "partition": resolved.partition["file"],
            "ota_capable": bool(resolved.partition.get("ota_capable")),
            "resolved_config": dict(resolved.merged_config),
            "defines": [[macro, val] for macro, val in resolved.defines],
            "user_config_h": user_config_source,
            "platformio_ini": platformio_ini,
            "validation_log": validation_log,
            "stages": [_validation_stage(resolved, validation_log)],
        },
    )


def _run_build(req: BuildRequest) -> JSONResponse:
    """Shared implementation for /api/build."""
    try:
        catalog = load_catalog()
    except CatalogError as exc:
        logger.error("catalog unusable: %s", exc)
        raise HTTPException(
            status_code=503, detail="feature catalog unavailable"
        ) from exc

    resolved = resolve_request(req, catalog)
    platformio_ini = render_platformio_ini(resolved, catalog)
    user_config_source = render_user_config(resolved)
    rule_errors, validation_log = ai_validator.run_deterministic_rules(
        board=resolved.board,
        feature_ids=resolved.feature_ids,
        partition=resolved.partition,
        merged_config=resolved.merged_config,
        catalog=catalog,
        user_config_source=user_config_source,
    )
    if rule_errors:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "pre-compile validation failed",
                "issues": rule_errors,
                "validation_log": validation_log,
            },
        )
    if req.dry_run:
        return _dry_run_response(resolved, platformio_ini, user_config_source, validation_log)
    return _compile_and_respond(resolved, catalog, validation_log=validation_log)


def _compile_and_respond(
    resolved: ResolvedBuild,
    catalog: Dict[str, Any],
    validation_log: Optional[List[str]] = None,
) -> JSONResponse:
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
        content=build_response(resolved, job_id, simulation, validation_log=validation_log),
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


@app.get("/api/full-image/{job_id}.bin")
def get_full_image(job_id: str) -> FileResponse:
    """Serve the merged 4MB full flash image (bootloader + partitions + app)."""
    path = _artifact_path(job_id, ".full.bin")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=f"{job_id}-full-4mb.bin",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.get("/api/source-zip/{job_id}.zip")
def get_source_zip(job_id: str) -> FileResponse:
    """Serve the clean PlatformIO ZIP archive for a compiled job."""
    path = _artifact_path(job_id, ".zip")
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"esp-firmware-{job_id[:12]}.zip",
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
