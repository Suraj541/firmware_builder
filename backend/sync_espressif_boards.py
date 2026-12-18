#!/usr/bin/env python3
"""
backend/sync_espressif_boards.py -- refresh features_catalog.json from PlatformIO & Espressif.
==============================================================================================

Scans ALL installed PlatformIO `.json` board manifests in:
  - `~/.platformio/platforms/espressif32/boards/*.json` (ESP32, S2, S3, C3, C5, C6, H2)
  - `~/.platformio/platforms/espressif8266/boards/*.json` (ESP8266)
and cross-references the Espressif package index + SoC datasheet GPIO tables (`CHIP_FAMILIES`)
to populate `chip_family`, `vendor`, `flash_size_mb`, `cdc_on_boot`, `safe_gpio`,
`input_only_gpio`, `blocked_strapping_gpio`, `flash_reserved_gpio`, and `default_i2c`
while preserving hand-curated `built_in_pins` and board notes from the existing catalog.

USAGE
-----
    python backend/sync_espressif_boards.py            # fetch index + scan all PIO boards
    python backend/sync_espressif_boards.py --offline  # use cached index + scan all PIO boards
    python backend/sync_espressif_boards.py --check    # verify drift, write nothing
    python backend/sync_espressif_boards.py --dry-run  # print summary, write nothing
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
CATALOG_PATH = PROJECT_ROOT / "features_catalog.json"
CACHE_PATH = PROJECT_ROOT / ".cache" / "package_esp32_index.json"
INDEX_URL = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"

PIO_PLATFORMS_DIR = Path.home() / ".platformio" / "platforms"
ARDUINO_ESP32_PKG_DIR = Path.home() / ".platformio" / "packages" / "framework-arduinoespressif32"
ARDUINO_BOARDS_TXT = ARDUINO_ESP32_PKG_DIR / "boards.txt"
ARDUINO_VARIANTS_DIR = ARDUINO_ESP32_PKG_DIR / "variants"

# Base PlatformIO board JSONs installed for each Espressif MCU so boards defined
# in Arduino-ESP32 boards.txt without a standalone PlatformIO JSON (e.g. XIAO_ESP32C5,
# XIAO_ESP32S3_Plus) remain buildable via board_build.variant override.
_DEFAULT_PIO_BOARD_BY_MCU: Dict[str, Optional[str]] = {
    "esp32": "esp32dev",
    "esp32s2": "esp32-s2-saola-1",
    "esp32s3": "esp32-s3-devkitc-1",
    "esp32c3": "esp32-c3-devkitm-1",
    "esp32c5": "esp32-c5-devkitc-1",
    "esp32c6": "esp32-c6-devkitc-1",
    "esp32h2": "esp32-h2-devkitm-1",
    "esp32p4": None,
}

MCU_TO_FAMILY: Dict[str, str] = {
    "esp32": "ESP32",
    "esp32s2": "ESP32-S2",
    "esp32s3": "ESP32-S3",
    "esp32c3": "ESP32-C3",
    "esp32c5": "ESP32-C5",
    "esp32c6": "ESP32-C6",
    "esp32h2": "ESP32-H2",
    "esp32p4": "ESP32-P4",
    "esp8266": "ESP8266",
}

CHIP_FAMILIES: Dict[str, Dict[str, Any]] = {
    "ESP32": {
        "chipFamily": "ESP32",
        "serialType": "uart",
        "flash_offset": 0x10000,
        "safe_gpio": [4, 5, 13, 14, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33],
        "input_only_gpio": [34, 35, 36, 39],
        "blocked_strapping_gpio": [0, 2, 12, 15],
        "default_i2c": {"sda": 21, "scl": 22},
        "flash_reserved_gpio": [6, 7, 8, 9, 10, 11],
        "uart0_gpio": [1, 3],
    },
    "ESP32-S2": {
        "chipFamily": "ESP32-S2",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17,
                      18, 19, 20, 21, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42],
        "input_only_gpio": [46],
        "blocked_strapping_gpio": [0, 45, 46],
        "default_i2c": {"sda": 8, "scl": 9},
        "flash_reserved_gpio": [26, 27, 28, 29, 30, 31, 32],
        "uart0_gpio": [43, 44],
    },
    "ESP32-S3": {
        "chipFamily": "ESP32-S3",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18,
                      21, 38, 39, 40, 41, 42, 47, 48],
        "input_only_gpio": [46],
        "blocked_strapping_gpio": [0, 3, 45, 46],
        "default_i2c": {"sda": 8, "scl": 9},
        "flash_reserved_gpio": [26, 27, 28, 29, 30, 31, 32],
        "uart0_gpio": [43, 44],
    },
    "ESP32-C3": {
        "chipFamily": "ESP32-C3",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 3, 4, 5, 6, 7, 10, 20, 21],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [2, 8, 9],
        "default_i2c": {"sda": 4, "scl": 5},
        "flash_reserved_gpio": [12, 13, 14, 15, 16, 17],
    },
    "ESP32-C5": {
        "chipFamily": "ESP32-C5",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 23, 24, 25],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [2, 3, 27, 28],
        "default_i2c": {"sda": 0, "scl": 1},
        "flash_reserved_gpio": [16, 17, 18, 19, 20, 21, 22],
    },
    "ESP32-C6": {
        "chipFamily": "ESP32-C6",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 2, 3, 6, 7, 10, 11, 12, 13, 14, 18, 19, 20, 21, 22, 23],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [4, 5, 8, 9, 15],
        "default_i2c": {"sda": 23, "scl": 22},
        "flash_reserved_gpio": [24, 25, 26, 27, 28, 29, 30],
    },
    "ESP32-H2": {
        "chipFamily": "ESP32-H2",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 4, 5, 10, 11, 12, 13, 14, 22, 23, 24, 26, 27],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [2, 3, 8, 9, 25],
        "default_i2c": {"sda": 12, "scl": 22},
        "flash_reserved_gpio": [15, 16, 17, 18, 19, 20, 21],
    },
    "ESP32-P4": {
        "chipFamily": "ESP32-P4",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16,
                      17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
                      32, 33, 49, 50, 51, 52, 53, 54],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [34, 35, 36, 37, 38],
        "default_i2c": {"sda": 7, "scl": 8},
        "flash_reserved_gpio": [39, 40, 41, 42, 43, 44, 45, 46, 47, 48],
    },
    "ESP8266": {
        "chipFamily": "ESP8266",
        "serialType": "uart",
        "flash_offset": 0x0,
        "safe_gpio": [4, 5, 12, 13, 14],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [0, 2, 15],
        "default_i2c": {"sda": 4, "scl": 5},
        "flash_reserved_gpio": [6, 7, 8, 9, 10, 11],
    },
}

# Representative boards checked against the Espressif package index.
BOARD_MAP: List[Dict[str, Any]] = [
    {
        "index_name": "ESP32 Dev Board",
        "catalog_id": "esp32dev",
        "name": "ESP32 DevKit V1",
        "chip_family": "ESP32",
        "platformio_board_id": "esp32dev",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-S2 Dev Board",
        "catalog_id": "esp32-s2-saola-1",
        "name": "ESP32-S2 Saola-1",
        "chip_family": "ESP32-S2",
        "platformio_board_id": "esp32-s2-saola-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-S3 Dev Board",
        "catalog_id": "esp32-s3-devkitc-1",
        "name": "ESP32-S3 DevKitC-1",
        "chip_family": "ESP32-S3",
        "platformio_board_id": "esp32-s3-devkitc-1",
        "flash_size_mb": 8,
    },
    {
        "index_name": "ESP32-C3 Dev Board",
        "catalog_id": "esp32-c3-devkitm-1",
        "name": "ESP32-C3 DevKitM-1",
        "chip_family": "ESP32-C3",
        "platformio_board_id": "esp32-c3-devkitm-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-C5 Dev Board",
        "catalog_id": "esp32-c5-devkitc-1",
        "name": "ESP32-C5 DevKitC-1",
        "chip_family": "ESP32-C5",
        "platformio_board_id": "esp32-c5-devkitc-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-C6 Dev Board",
        "catalog_id": "esp32-c6-devkitc-1",
        "name": "ESP32-C6 DevKitC-1",
        "chip_family": "ESP32-C6",
        "platformio_board_id": "esp32-c6-devkitc-1",
        "flash_size_mb": 8,
    },
    {
        "index_name": "ESP32-H2 Dev Board",
        "catalog_id": "esp32-h2-devkitm-1",
        "name": "ESP32-H2 DevKitM-1",
        "chip_family": "ESP32-H2",
        "platformio_board_id": "esp32-h2-devkitm-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-P4 Dev Board",
        "catalog_id": "esp32p4",
        "name": "ESP32-P4 Function EV Board",
        "chip_family": "ESP32-P4",
        "platformio_board_id": None,
        "flash_size_mb": 16,
        "buildable": False,
        "notes": (
            "No PlatformIO board definition in installed espressif32 platform; "
            "update platform-espressif32 to build for ESP32-P4."
        ),
    },
    {
        "index_name": "Arduino Nano ESP32",
        "catalog_id": "arduino_nano_esp32",
        "name": "Arduino Nano ESP32",
        "chip_family": "ESP32-S3",
        "platformio_board_id": "arduino_nano_esp32",
        "flash_size_mb": 16,
    },
]

_CURATED_INDEX_HINTS: Dict[str, str] = {
    item["platformio_board_id"]: item["index_name"]
    for item in BOARD_MAP
    if item.get("platformio_board_id") and item.get("index_name")
}

_VENDOR_ALIASES: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("seeed", "xiao"), "Seeed Studio"),
    (("m5stack", "m5stick"), "M5Stack"),
    (("lilygo", "ttgo"), "LilyGO"),
    (("waveshare",), "Waveshare"),
    (("heltec",), "Heltec"),
    (("adafruit",), "Adafruit"),
    (("sparkfun",), "SparkFun"),
    (("wemos", "lolin"), "WEMOS / LOLIN"),
    (("dfrobot",), "DFRobot"),
    (("olimex",), "OLIMEX"),
    (("arduino",), "Arduino"),
    (("unexpected maker", "feathers2", "feathers3", "tinys2", "tinys3", "pros3"), "Unexpected Maker"),
    (("bharat",), "BharatPi"),
    (("cyd", "2432s028", "sunton"), "Sunton / CYD"),
    (("espressif",), "Espressif"),
)


def _is_seeed_board(
    board_id: str, name: str, raw_vendor: Optional[str], filename: str = ""
) -> bool:
    """Return True if vendor/id/filename/name identifies a Seeed Studio / XIAO board."""
    rv = str(raw_vendor or "").strip().lower()
    if rv == "seeed" or "seeed" in rv:
        return True
    haystack = f"{board_id} {filename} {name}".lower()
    return "seeed" in haystack or "xiao" in haystack


def _normalize_vendor(
    board_id: str, name: str, raw_vendor: Optional[str], filename: str = ""
) -> str:
    if _is_seeed_board(board_id, name, raw_vendor, filename=filename):
        return "Seeed Studio"
    combined = f"{raw_vendor or ''} {name} {filename} {board_id}".lower()
    for needles, label in _VENDOR_ALIASES:
        if any(n in combined for n in needles):
            return label
    cleaned = str(raw_vendor or "").strip()
    return cleaned if cleaned else "Community / Other"


_XIAO_CANONICAL_NAMES: Dict[str, str] = {
    "xiao_esp32c3": "Seeed Studio XIAO_ESP32C3 (ESP32-C3)",
    "xiao_esp32c5": "Seeed Studio XIAO_ESP32C5 (ESP32-C5)",
    "xiao_esp32c6": "Seeed Studio XIAO_ESP32C6 (ESP32-C6)",
    "xiao_esp32s3": "Seeed Studio XIAO_ESP32S3 (ESP32-S3)",
    "xiao_esp32s3_plus": "Seeed Studio XIAO_ESP32S3_PLUS (ESP32-S3)",
}


def _normalize_seeed_name(
    board_id: str,
    display_name: str,
    variant: str = "",
    arduino_board_id: str = "",
) -> str:
    """Normalize Seeed Studio / XIAO display names so canonical XIAO_* tags appear."""
    keys = (
        arduino_board_id.strip().lower(),
        variant.strip().lower(),
        board_id.strip().lower().removeprefix("seeed_"),
        re.sub(r"[^a-z0-9]+", "", display_name.lower()),
    )
    for k in keys:
        if k in _XIAO_CANONICAL_NAMES:
            return _XIAO_CANONICAL_NAMES[k]
    for canon_key, label in _XIAO_CANONICAL_NAMES.items():
        if canon_key.replace("_", "") in keys[-1]:
            return label
    cleaned = display_name.strip()
    if cleaned and "seeed" not in cleaned.lower():
        return f"Seeed Studio {cleaned}"
    return cleaned or board_id


def fetch_index(offline: bool) -> Dict[str, Any]:
    """Load the Espressif package index, downloading it unless --offline."""
    if offline:
        if not CACHE_PATH.is_file():
            return {"packages": [{"name": "esp32", "platforms": [{"version": "cached-pio", "boards": [{"name": "ESP32 Dev Board"}]}]}]}
        with CACHE_PATH.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(INDEX_URL, timeout=30) as response:
            raw = response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        if CACHE_PATH.is_file():
            print(f"warning: download failed ({exc}); using cached index", file=sys.stderr)
            with CACHE_PATH.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        raise SystemExit(f"could not download {INDEX_URL}: {exc}") from exc

    CACHE_PATH.write_bytes(raw)
    return json.loads(raw)


def _version_key(version: str) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", version)
    return tuple(int(p) for p in parts)


def parse_index(index: Dict[str, Any]) -> Dict[str, Any]:
    packages = index.get("packages")
    if not isinstance(packages, list) or not packages:
        raise SystemExit("index has no 'packages' array")
    esp32 = next((p for p in packages if p.get("name") == "esp32"), None)
    if esp32 is None:
        raise SystemExit("index has no package named 'esp32'")
    platforms = esp32.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        raise SystemExit("esp32 package has no 'platforms' array")

    newest = max(platforms, key=lambda p: _version_key(p.get("version", "0")))
    version = newest.get("version", "unknown")
    names = {
        board["name"]
        for board in (newest.get("boards") or [])
        if isinstance(board, dict) and board.get("name")
    }
    if not names:
        raise SystemExit(f"esp32 {version} lists no board names")
    return {"version": version, "boards": names}


def _flash_mb(board_json: Optional[Dict[str, Any]], fallback: int = 4) -> int:
    if board_json:
        raw = (board_json.get("upload") or {}).get("flash_size") or ""
        match = re.match(r"(\d+)\s*(MB|M)", str(raw), re.IGNORECASE)
        if match:
            return int(match.group(1))
        max_sz = (board_json.get("upload") or {}).get("maximum_size")
        if isinstance(max_sz, int) and max_sz > 0:
            return max(4, min(32, round(max_sz / (1024 * 1024))))
    return fallback


def _detect_cdc_on_boot(board_json: Dict[str, Any], family: str) -> bool:
    extra = " ".join(str(x) for x in ((board_json.get("build") or {}).get("extra_flags") or []))
    if "ARDUINO_USB_CDC_ON_BOOT=1" in extra:
        return True
    if "ARDUINO_USB_CDC_ON_BOOT=0" in extra:
        return False
    return False


def scan_pio_boards(
    platform: str,
    existing_boards: Dict[str, Any],
    index_names: set,
) -> Dict[str, Dict[str, Any]]:
    """Scan all `.json` manifests under `~/.platformio/platforms/<platform>/boards/`."""
    boards_dir = PIO_PLATFORMS_DIR / platform / "boards"
    discovered: Dict[str, Dict[str, Any]] = {}
    if not boards_dir.is_dir():
        return discovered

    for json_path in sorted(boards_dir.glob("*.json")):
        board_id = json_path.stem
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", board_id):
            continue
        try:
            manifest = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        build_cfg = manifest.get("build") or {}
        raw_mcu = str(build_cfg.get("mcu") or ("esp8266" if platform == "espressif8266" else "esp32")).lower()
        family = MCU_TO_FAMILY.get(raw_mcu)
        if not family or family not in CHIP_FAMILIES:
            continue

        caps = CHIP_FAMILIES[family]
        frameworks = manifest.get("frameworks") or []
        supports_arduino = "arduino" in frameworks
        prev = existing_boards.get(board_id) or {}

        display_name = str(manifest.get("name") or board_id).strip()
        variant = str(build_cfg.get("variant") or "").strip()
        # Preserve richer hand-curated name & built-in peripheral metadata when present.
        if prev.get("built_in_pins") and prev.get("name"):
            display_name = str(prev["name"])

        vendor = _normalize_vendor(
            board_id, display_name, manifest.get("vendor"), filename=json_path.name
        )
        if vendor == "Seeed Studio":
            display_name = _normalize_seeed_name(board_id, display_name, variant=variant)
        flash_mb = _flash_mb(manifest, int(prev.get("flash_size_mb") or 4))
        cdc_on_boot = bool(prev.get("cdc_on_boot")) or _detect_cdc_on_boot(manifest, family)

        has_curated = bool(prev.get("built_in_pins"))
        uart0_pins = sorted(caps.get("uart0_gpio", []))
        base_safe = (
            list(prev["safe_gpio"])
            if has_curated and prev.get("safe_gpio")
            else caps["safe_gpio"]
        )
        safe_gpio = sorted(p for p in base_safe if p not in set(uart0_pins))
        built_in = copy.deepcopy(prev.get("built_in_pins")) if isinstance(prev.get("built_in_pins"), dict) else {}
        if board_id in ("seeed_xiao_esp32s3", "xiao_esp32s3_plus"):
            if 41 not in safe_gpio:
                safe_gpio = sorted(set(safe_gpio) | {41})
            built_in.setdefault("lora_cs", 41)
            built_in.setdefault("lora", {"cs": 41, "dio1": 39, "rst": 42, "busy": 40})
        entry: Dict[str, Any] = {
            "name": display_name,
            "vendor": vendor,
            "platform": platform,
            "board_id": board_id,
            "framework": "arduino",
            "chip_family": family,
            "flash_size_mb": flash_mb,
            "safe_gpio": safe_gpio,
            "input_only_gpio": list(prev["input_only_gpio"]) if has_curated and prev.get("input_only_gpio") is not None else sorted(caps["input_only_gpio"]),
            "blocked_strapping_gpio": list(prev["blocked_strapping_gpio"]) if has_curated and prev.get("blocked_strapping_gpio") is not None else sorted(caps["blocked_strapping_gpio"]),
            "flash_reserved_gpio": list(prev["flash_reserved_gpio"]) if has_curated and prev.get("flash_reserved_gpio") is not None else sorted(caps.get("flash_reserved_gpio", [])),
            "uart0_reserved_gpio": uart0_pins,
            "uart0_gpio": uart0_pins,
            "default_i2c": prev["default_i2c"] if has_curated and prev.get("default_i2c") else caps["default_i2c"],
            "buildable": supports_arduino,
        }
        if variant:
            entry["arduino_variant"] = variant
        if cdc_on_boot:
            entry["cdc_on_boot"] = True
        if built_in:
            entry["built_in_pins"] = built_in
        idx_name = _CURATED_INDEX_HINTS.get(board_id) or prev.get("espressif_index_name")
        if idx_name:
            entry["espressif_index_name"] = idx_name
            entry["in_espressif_index"] = idx_name in index_names
        if not supports_arduino:
            entry["notes"] = f"Frameworks {frameworks} in PlatformIO manifest (Arduino framework missing)."
        elif prev.get("notes"):
            entry["notes"] = prev["notes"]

        discovered[board_id] = entry

    return discovered


def _read_variant_i2c(variant: str, caps: Dict[str, Any]) -> Dict[str, int]:
    """Read SDA/SCL pin numbers from Arduino-ESP32 variants/<variant>/pins_arduino.h."""
    if not variant or not ARDUINO_VARIANTS_DIR.is_dir():
        return dict(caps["default_i2c"])
    pins_h = ARDUINO_VARIANTS_DIR / variant / "pins_arduino.h"
    if not pins_h.is_file():
        return dict(caps["default_i2c"])
    try:
        src = pins_h.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return dict(caps["default_i2c"])

    found: Dict[str, int] = {}
    for axis in ("SDA", "SCL"):
        m = re.search(rf"(?:static\s+const\s+uint8_t\s+|#define\s+){axis}\s*(?:=\s*)?(\d+)", src)
        if m:
            found[axis.lower()] = int(m.group(1))
    if "sda" in found and "scl" in found and found["sda"] != found["scl"]:
        forbidden = set(caps.get("blocked_strapping_gpio", [])) | set(caps.get("flash_reserved_gpio", []))
        if found["sda"] not in forbidden and found["scl"] not in forbidden:
            return found
    return dict(caps["default_i2c"])


def _arduino_flash_mb(props: Dict[str, str], fallback: int = 4) -> int:
    candidates = [props.get("build.flash_size", "")]
    for k, v in props.items():
        if k.startswith("menu.FlashSize.") and k.endswith(".build.flash_size"):
            candidates.append(v)
    for raw in candidates:
        m = re.match(r"(\d+)\s*(MB|M)", str(raw).strip(), re.IGNORECASE)
        if m:
            return int(m.group(1))
    max_sz = props.get("upload.maximum_size", "")
    if max_sz.isdigit() and int(max_sz) > 0:
        return max(4, min(32, round(int(max_sz) / (1024 * 1024))))
    return fallback


def parse_arduino_boards_txt(
    pio_boards: Dict[str, Dict[str, Any]],
    existing_boards: Dict[str, Any],
) -> Tuple[Dict[str, Dict[str, Any]], int, int]:
    """Parse Arduino-ESP32 `boards.txt` and merge/append boards missing from PlatformIO JSONs."""
    if not ARDUINO_BOARDS_TXT.is_file():
        return {}, 0, 0

    raw_entries: Dict[str, Dict[str, str]] = {}
    for line in ARDUINO_BOARDS_TXT.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if "." not in key:
            continue
        slug, rest = key.split(".", 1)
        raw_entries.setdefault(slug.strip(), {})[rest.strip()] = val.strip()

    # Lookup tables from already-scanned PlatformIO JSON manifests.
    pio_by_id_lower: Dict[str, str] = {bid.lower(): bid for bid in pio_boards}
    pio_by_variant_lower: Dict[str, str] = {}
    for bid, b in pio_boards.items():
        var = str(b.get("arduino_variant") or "").strip().lower()
        if var and var not in pio_by_variant_lower:
            pio_by_variant_lower[var] = bid

    added: Dict[str, Dict[str, Any]] = {}
    total_named = 0
    for slug, props in raw_entries.items():
        if "name" not in props:
            continue
        total_named += 1
        raw_mcu = props.get("build.mcu", "").strip().lower()
        family = MCU_TO_FAMILY.get(raw_mcu)
        if not family or family not in CHIP_FAMILIES:
            continue

        variant = props.get("build.variant", "").strip()
        arduino_board_define = props.get("build.board", "").strip()
        raw_name = props.get("name", slug).strip()

        matched_id = (
            pio_by_id_lower.get(slug.lower())
            or pio_by_id_lower.get(f"seeed_{slug.lower()}")
            or (pio_by_variant_lower.get(variant.lower()) if variant else None)
        )
        if matched_id:
            target = pio_boards[matched_id]
            target.setdefault("arduino_board_id", slug)
            if variant and not target.get("arduino_variant"):
                target["arduino_variant"] = variant
            if _is_seeed_board(matched_id, raw_name, target.get("vendor"), filename=slug):
                target["vendor"] = "Seeed Studio"
                target["name"] = _normalize_seeed_name(
                    matched_id, str(target.get("name") or raw_name), variant=variant, arduino_board_id=slug
                )
            continue

        board_id = re.sub(r"[^A-Za-z0-9_.\-]+", "_", slug).strip("_.").lower()
        if not board_id or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", board_id):
            continue
        if board_id in pio_boards or board_id in added:
            continue

        caps = CHIP_FAMILIES[family]
        prev = existing_boards.get(board_id) or {}
        vendor = _normalize_vendor(board_id, raw_name, None, filename=slug)
        display_name = raw_name
        if vendor == "Seeed Studio":
            display_name = _normalize_seeed_name(
                board_id, raw_name, variant=variant, arduino_board_id=slug
            )

        base_pio_board = _DEFAULT_PIO_BOARD_BY_MCU.get(raw_mcu)
        if raw_mcu == "esp32s3" and "xiao" in slug.lower() and "seeed_xiao_esp32s3" in pio_boards:
            base_pio_board = "seeed_xiao_esp32s3"

        flash_mb = _arduino_flash_mb(props, int(prev.get("flash_size_mb") or 4))
        cdc_on_boot = bool(prev.get("cdc_on_boot")) or (props.get("build.cdc_on_boot") == "1")
        i2c = _read_variant_i2c(variant, caps)

        # Preserve safe GPIO superset including documented variant I2C pins when non-strapping.
        uart0_pins = set(caps.get("uart0_gpio", []))
        safe_pins = set(caps["safe_gpio"]) - uart0_pins
        forbidden = set(caps.get("blocked_strapping_gpio", [])) | set(caps.get("flash_reserved_gpio", [])) | set(caps.get("input_only_gpio", [])) | uart0_pins
        for pin in i2c.values():
            if pin not in forbidden:
                safe_pins.add(pin)
        if board_id in ("seeed_xiao_esp32s3", "xiao_esp32s3_plus"):
            safe_pins.add(41)

        entry: Dict[str, Any] = {
            "name": display_name,
            "vendor": vendor,
            "platform": "espressif32",
            "board_id": board_id,
            "framework": "arduino",
            "chip_family": family,
            "flash_size_mb": flash_mb,
            "safe_gpio": sorted(safe_pins),
            "input_only_gpio": sorted(caps["input_only_gpio"]),
            "blocked_strapping_gpio": sorted(caps["blocked_strapping_gpio"]),
            "flash_reserved_gpio": sorted(caps.get("flash_reserved_gpio", [])),
            "uart0_reserved_gpio": sorted(uart0_pins),
            "uart0_gpio": sorted(uart0_pins),
            "default_i2c": i2c,
            "buildable": base_pio_board is not None,
            "arduino_board_id": slug,
        }
        if board_id in ("seeed_xiao_esp32s3", "xiao_esp32s3_plus"):
            entry["built_in_pins"] = {
                "lora_cs": 41,
                "lora": {"cs": 41, "dio1": 39, "rst": 42, "busy": 40},
            }
        if base_pio_board:
            entry["pio_board"] = base_pio_board
        if variant:
            entry["arduino_variant"] = variant
        if arduino_board_define:
            entry["arduino_define"] = f"ARDUINO_{arduino_board_define}"
        if cdc_on_boot:
            entry["cdc_on_boot"] = True
        if base_pio_board is None:
            entry["notes"] = f"Arduino-ESP32 {family} definition ({slug}); PlatformIO JSON not installed."

        added[board_id] = entry

    return added, total_named, len(added)


def build_chip_families() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name, caps in CHIP_FAMILIES.items():
        out[name] = {
            "chipFamily": caps["chipFamily"],
            "serialType": caps["serialType"],
            "flash_offset": caps["flash_offset"],
            "safe_gpio": sorted(caps["safe_gpio"]),
            "input_only_gpio": sorted(caps["input_only_gpio"]),
            "blocked_strapping_gpio": sorted(caps["blocked_strapping_gpio"]),
            "flash_reserved_gpio": sorted(caps.get("flash_reserved_gpio", [])),
            "uart0_reserved_gpio": sorted(caps.get("uart0_gpio", [])),
            "uart0_gpio": sorted(caps.get("uart0_gpio", [])),
            "default_i2c": caps["default_i2c"],
        }
    return out


def build_catalog(
    existing: Dict[str, Any], index_info: Dict[str, Any]
) -> Dict[str, Any]:
    index_names = index_info["boards"]
    existing_boards = dict(existing.get("boards") or {})
    catalog = dict(existing)
    catalog["$schema_version"] = existing.get("$schema_version", "3.0")

    esp32_boards = scan_pio_boards("espressif32", existing_boards, index_names)
    esp8266_boards = scan_pio_boards("espressif8266", existing_boards, index_names)
    all_pio = {**esp32_boards, **esp8266_boards}
    arduino_extra, arduino_total, arduino_added = parse_arduino_boards_txt(
        all_pio, existing_boards
    )

    boards: Dict[str, Any] = {}
    # Order featured & canonical devkits first cleanly, then all scanned boards sorted by ID.
    priority_ids = [
        "m5stack-stickc-plus2",
        "m5stack-cardputer",
        "m5stack-core2",
        "lilygo-t-display-s3",
        "seeed_xiao_esp32s3",
        "xiao_esp32s3_plus",
        "seeed_xiao_esp32c3",
        "xiao_esp32c5",
        "seeed_xiao_esp32c6",
        "esp32dev",
        "esp32-s3-devkitc-1",
        "esp32-s2-saola-1",
        "esp32-c3-devkitm-1",
        "esp32-c5-devkitc-1",
        "esp32-c6-devkitc-1",
        "esp32-h2-devkitm-1",
        "arduino_nano_esp32",
        "nodemcuv2",
    ]
    all_scanned = {**all_pio, **arduino_extra}
    for bid in priority_ids:
        if bid in all_scanned:
            boards[bid] = all_scanned[bid]

    for bid in sorted(all_scanned):
        if bid not in boards:
            boards[bid] = all_scanned[bid]

    # Ensure unbuildable / special reference entries (such as esp32p4) remain documented.
    for entry in BOARD_MAP:
        cid = entry["catalog_id"]
        if cid not in boards:
            family = entry["chip_family"]
            caps = CHIP_FAMILIES[family]
            boards[cid] = {
                "name": entry["name"],
                "vendor": "Espressif",
                "platform": "espressif32",
                "board_id": entry["platformio_board_id"] or cid,
                "framework": "arduino",
                "chip_family": family,
                "flash_size_mb": entry.get("flash_size_mb", 4),
                "safe_gpio": sorted(caps["safe_gpio"]),
                "input_only_gpio": sorted(caps["input_only_gpio"]),
                "blocked_strapping_gpio": sorted(caps["blocked_strapping_gpio"]),
                "flash_reserved_gpio": sorted(caps.get("flash_reserved_gpio", [])),
                "uart0_gpio": sorted(caps.get("uart0_gpio", [])),
                "default_i2c": caps["default_i2c"],
                "buildable": bool(entry.get("buildable", False)),
                "espressif_index_name": entry.get("index_name"),
                "in_espressif_index": entry.get("index_name") in index_names,
                **({"notes": entry["notes"]} if entry.get("notes") else {}),
            }

    catalog["boards"] = boards
    catalog["chip_families"] = build_chip_families()
    catalog["board_sync"] = {
        "source": INDEX_URL,
        "espressif_index_version": index_info["version"],
        "index_board_names": sorted(index_names),
        "espressif32_manifest_count": len(esp32_boards),
        "espressif8266_manifest_count": len(esp8266_boards),
        "arduino_boards_txt_count": arduino_total,
        "arduino_boards_txt_added": arduino_added,
        "generated_by": "backend/sync_espressif_boards.py",
        "note": (
            "Scans all installed PlatformIO espressif32 & espressif8266 board JSON manifests "
            "plus Arduino-ESP32 boards.txt (mapping variants and newer Seeed XIAO boards) "
            "while preserving curated built_in_pins."
        ),
    }
    return catalog


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync features_catalog.json board data from all installed PlatformIO manifests."
    )
    parser.add_argument("--offline", action="store_true", help="use cached Espressif index")
    parser.add_argument("--check", action="store_true", help="report drift and exit non-zero")
    parser.add_argument("--dry-run", action="store_true", help="print summary without writing")
    args = parser.parse_args(argv)

    if not CATALOG_PATH.is_file():
        raise SystemExit(f"catalog not found: {CATALOG_PATH}")
    with CATALOG_PATH.open("r", encoding="utf-8") as fh:
        existing = json.load(fh)

    index_info = parse_index(fetch_index(args.offline))
    updated = build_catalog(existing, index_info)

    unbuildable = [
        bid for bid, b in updated["boards"].items() if not b.get("buildable", True)
    ]
    print(f"Espressif index version : {index_info['version']}")
    print(f"espressif32 manifests   : {updated['board_sync']['espressif32_manifest_count']}")
    print(f"espressif8266 manifests : {updated['board_sync']['espressif8266_manifest_count']}")
    print(f"Total catalog boards    : {len(updated['boards'])}")
    print(f"Chip families           : {len(updated['chip_families'])}")
    if unbuildable:
        print(f"Non-Arduino/unbuildable : {', '.join(sorted(unbuildable))}")

    if args.check:
        drift = json.dumps(existing, sort_keys=True) != json.dumps(updated, sort_keys=True)
        print("DRIFT DETECTED" if drift else "catalog is up to date")
        return 1 if drift else 0

    if args.dry_run:
        return 0

    with CATALOG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(updated, fh, indent=2)
        fh.write("\n")
    print(f"wrote {CATALOG_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
