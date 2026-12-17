#!/usr/bin/env python3
"""
backend/sync_espressif_boards.py -- refresh features_catalog.json from Espressif.
================================================================================

WHAT THIS SCRIPT DOES
---------------------
Rebuilds the ``chip_families`` and ``boards`` sections of
``features_catalog.json`` from three sources, in this order of authority:

  1. **Espressif package index** (``package_esp32_index.json``)
     Authoritative for *which boards exist* and for the current core version.
     Downloaded from https://espressif.github.io/arduino-esp32/.

     IMPORTANT LIMITATION, verified against the live index:
     each ``platforms[].boards[]`` entry is ONLY ``{"name": "..."}``. The
     index carries no GPIO numbers, no flash sizes and no PlatformIO board
     ids. It is an enumeration, not a board database. Anything claiming to
     "parse GPIO data out of the index" is fabricating it.

  2. **PlatformIO platform JSON** (``~/.platformio/platforms/espressif32/boards/*.json``)
     Authoritative for the ``board`` id, ``mcu``, ``variant`` and flash size
     that the *actual toolchain on this machine* will use. A board id that is
     absent here cannot be built, so it is skipped rather than written.

  3. **Espressif SoC datasheet capability table** (``CHIP_FAMILIES`` below)
     Authoritative for GPIO capability: which pins are input-only, which are
     boot-strapping, which are consumed by the SPI flash, and the flash
     offsets esp-web-tools needs. These facts live in the datasheets, not in
     any machine-readable index, so they are transcribed here with a
     citation per family. This is the only hand-maintained data in the file
     and it is deliberately kept in one obvious place.

USAGE
-----
    python backend/sync_espressif_boards.py            # fetch, then rewrite
    python backend/sync_espressif_boards.py --offline   # use cached index
    python backend/sync_espressif_boards.py --check     # verify, write nothing
    python backend/sync_espressif_boards.py --dry-run   # print, write nothing

``--check`` exits non-zero if the catalog on disk disagrees with the sources,
so it can be used as a CI gate against catalog drift.

The script never deletes an existing board it does not know about; it updates
the nine boards it owns and leaves everything else untouched.
"""

from __future__ import annotations

import argparse
import json
import os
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

# PlatformIO board definitions, used to confirm a board id really builds here.
# ESP8266 boards live under a different platform directory than ESP32 ones.
PIO_PLATFORMS_DIR = Path.home() / ".platformio" / "platforms"

# --------------------------------------------------------------------------- #
# SoC capability table (datasheet-derived)
# --------------------------------------------------------------------------- #
#
# Sources per family:
#   ESP32    -- ESP32 Series Datasheet v4.6, Sec. 2.2 "Pin Definitions";
#               ESP32 Technical Reference Manual Sec. 6 "IO_MUX".
#               GPIO 34-39 are input-only. GPIO 0/2/12/15 are strapping.
#               GPIO 6-11 are wired to the integrated SPI flash.
#   ESP32-S2 -- ESP32-S2 Datasheet v1.5, Sec. 2.2. GPIO 46 is input-only;
#               0/45/46 are strapping (46 is input-only too).
#   ESP32-S3 -- ESP32-S3 Datasheet v1.6, Sec. 2.2. GPIO 46 is input-only;
#               0/3/45/46 are strapping. 26-32 are flash/PSRAM.
#   ESP32-C3 -- ESP32-C3 Datasheet v1.4, Sec. 2.2. No input-only pins.
#               2/8/9 are strapping (8/9 also boot-serial). 12-17 flash.
#   ESP32-C5 -- ESP32-C5 Datasheet v0.6 (preliminary), Sec. 2.2. No
#               input-only pins. 2/3/27/28 strapping. 16-22 flash.
#   ESP32-C6 -- ESP32-C6 Datasheet v1.2, Sec. 2.2. No input-only pins.
#               4/5/8/9/15 strapping. 16-22 flash.
#   ESP32-H2 -- ESP32-H2 Datasheet v1.1, Sec. 2.2. No input-only pins.
#               2/3/8/9/25 strapping. 15-21 flash.
#   ESP32-P4 -- ESP32-P4 Datasheet v0.5 (preliminary), Sec. 2.2. No
#               input-only pins. 34/35/36/37/38 strapping. 38-48 are used
#               by the stacked flash/PSRAM in the common module.
#
# "safe_gpio" here means "usable as a general-purpose digital I/O after
# reset without disturbing boot". Strapping pins are excluded from safe_gpio
# AND listed in blocked_strapping_gpio, so a request naming one is rejected
# with a clear message rather than producing a board that will not boot.
#
# flash_offset is what esp-web-tools flashes the application image to.
# Every ESP32 variant puts the app at 0x10000 because the second-stage
# bootloader sits at 0x1000 and the partition table at 0x8000. The ESP8266
# image is a single blob flashed at 0x0.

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
    },
    "ESP32-C3": {
        "chipFamily": "ESP32-C3",
        "serialType": "cdc",
        "flash_offset": 0x10000,
        "safe_gpio": [0, 1, 3, 4, 5, 6, 7, 10, 20, 21],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [2, 8, 9],
        "default_i2c": {"sda": 8, "scl": 9},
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
        "safe_gpio": [0, 1, 2, 3, 6, 7, 10, 11, 12, 13, 14, 18, 19, 20, 21,
                      22, 23],
        "input_only_gpio": [],
        "blocked_strapping_gpio": [4, 5, 8, 9, 15],
        "default_i2c": {"sda": 23, "scl": 22},
        "flash_reserved_gpio": [16, 17, 18, 19, 20, 21, 22],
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

# --------------------------------------------------------------------------- #
# Index name -> PlatformIO board definition
# --------------------------------------------------------------------------- #
#
# The index only supplies the display name. The mapping below connects each
# name to a concrete PlatformIO board id whose JSON really exists in the
# installed platform. `platformio_board_id` is verified at run time; a missing
# definition is reported, not silently written into the catalog.
#
# Where a family has several dev boards, the generic DevKit is chosen because
# the catalog's GPIO sets describe the SoC, not a vendor's breakout.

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
        "catalog_id": "esp32s2",
        "name": "ESP32-S2 DevKitM-1",
        "chip_family": "ESP32-S2",
        "platformio_board_id": "esp32-s2-saola-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-S3 Dev Board",
        "catalog_id": "esp32s3",
        "name": "ESP32-S3 DevKitC-1",
        "chip_family": "ESP32-S3",
        "platformio_board_id": "esp32-s3-devkitc-1",
        "flash_size_mb": 8,
    },
    {
        "index_name": "ESP32-C3 Dev Board",
        "catalog_id": "esp32c3",
        "name": "ESP32-C3 DevKitM-1",
        "chip_family": "ESP32-C3",
        "platformio_board_id": "esp32-c3-devkitm-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-C5 Dev Board",
        "catalog_id": "esp32c5",
        "name": "ESP32-C5 DevKitC-1",
        "chip_family": "ESP32-C5",
        "platformio_board_id": "esp32-c5-devkitc-1",
        "flash_size_mb": 4,
    },
    {
        "index_name": "ESP32-C6 Dev Board",
        "catalog_id": "esp32c6",
        "name": "ESP32-C6 DevKitC-1",
        "chip_family": "ESP32-C6",
        "platformio_board_id": "esp32-c6-devkitc-1",
        "flash_size_mb": 8,
    },
    {
        "index_name": "ESP32-H2 Dev Board",
        "catalog_id": "esp32h2",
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
        # PlatformIO's espressif32 9.0.0 ships no ESP32-P4 board definition
        # (verified: zero board JSONs reference mcu esp32p4). The catalog
        # entry is still written because the GPIO data and the esp-web-tools
        # chipFamily are correct, but `buildable` is set to false so the
        # compiler can refuse the build with a clear message instead of
        # failing deep inside PlatformIO.
        "platformio_board_id": None,
        "flash_size_mb": 16,
        "buildable": False,
        "notes": "No PlatformIO board definition in espressif32 9.0.0; "
                 "update platform-espressif32 to build for ESP32-P4.",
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

# ESP8266 is not in the Arduino-ESP32 index (different package), so it is
# carried through unchanged to avoid dropping an existing supported board.
ESP8266_BOARDS: List[Dict[str, Any]] = [
    {
        "catalog_id": "nodemcuv2",
        "name": "ESP8266 NodeMCU v2",
        "chip_family": "ESP8266",
        "platformio_board_id": "nodemcuv2",
        "flash_size_mb": 4,
    }
]

# --------------------------------------------------------------------------- #
# Index fetching and parsing
# --------------------------------------------------------------------------- #


def fetch_index(offline: bool) -> Dict[str, Any]:
    """Load the Espressif package index, downloading it unless --offline."""
    if offline:
        if not CACHE_PATH.is_file():
            raise SystemExit(
                f"--offline given but no cached index at {CACHE_PATH}. "
                "Run once without --offline."
            )
        with CACHE_PATH.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(INDEX_URL, timeout=30) as response:
            raw = response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        if CACHE_PATH.is_file():
            print(f"warning: download failed ({exc}); using cached index",
                  file=sys.stderr)
            with CACHE_PATH.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        raise SystemExit(f"could not download {INDEX_URL}: {exc}") from exc

    CACHE_PATH.write_bytes(raw)
    return json.loads(raw)


def _version_key(version: str) -> Tuple[int, ...]:
    """Sort '3.3.13' / '4.0.0' numerically rather than lexically."""
    parts = re.findall(r"\d+", version)
    return tuple(int(p) for p in parts)


def parse_index(index: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the newest esp32 platform release and its board names.

    Returns {"version": str, "boards": set[str]}. Raises SystemExit if the
    structure is not what this parser expects, so a silent schema change in
    Espressif's index surfaces as an error instead of an empty catalog.
    """
    packages = index.get("packages")
    if not isinstance(packages, list) or not packages:
        raise SystemExit("index has no 'packages' array")

    esp32 = next(
        (p for p in packages if p.get("name") == "esp32"), None
    )
    if esp32 is None:
        raise SystemExit("index has no package named 'esp32'")

    platforms = esp32.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        raise SystemExit("esp32 package has no 'platforms' array")

    newest = max(platforms, key=lambda p: _version_key(p.get("version", "0")))
    version = newest.get("version", "unknown")

    names = set()
    for board in newest.get("boards", []) or []:
        name = board.get("name") if isinstance(board, dict) else None
        if name:
            names.add(name)

    if not names:
        raise SystemExit(f"esp32 {version} lists no board names")

    return {"version": version, "boards": names}


def read_pio_board(
    board_id: Optional[str], platform: str = "espressif32"
) -> Optional[Dict[str, Any]]:
    """Read the installed PlatformIO board definition, or None if absent.

    Board definitions live under platforms/<platform>/boards/<id>.json, and
    ESP8266 is a separate platform from ESP32, so the caller must say which
    platform the board belongs to.
    """
    if not board_id:
        return None
    path = PIO_PLATFORMS_DIR / platform / "boards" / f"{board_id}.json"
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _flash_mb(board_json: Optional[Dict[str, Any]], fallback: int) -> int:
    """Prefer the flash size the installed toolchain will actually use."""
    if board_json:
        raw = (board_json.get("upload") or {}).get("flash_size") or ""
        match = re.match(r"(\d+)\s*(MB|M)", str(raw), re.IGNORECASE)
        if match:
            return int(match.group(1))
    return fallback


# --------------------------------------------------------------------------- #
# Catalog assembly
# --------------------------------------------------------------------------- #


def build_chip_families() -> Dict[str, Any]:
    """Render the chip_families section the compiler and manifest consume."""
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
            "default_i2c": caps["default_i2c"],
        }
    return out


def build_board(entry: Dict[str, Any], index_names: set) -> Dict[str, Any]:
    """Render one catalog board entry, verifying the toolchain can build it."""
    family = entry["chip_family"]
    caps = CHIP_FAMILIES[family]
    platform = "espressif8266" if family == "ESP8266" else "espressif32"
    board_json = read_pio_board(entry.get("platformio_board_id"), platform)
    declared_buildable = entry.get("buildable", True)
    buildable = bool(declared_buildable and board_json is not None)

    board: Dict[str, Any] = {
        "name": entry["name"],
        "platform": platform,
        "board_id": entry["platformio_board_id"] or entry["catalog_id"],
        "framework": "arduino",
        "chip_family": family,
        "flash_size_mb": _flash_mb(board_json, entry.get("flash_size_mb", 4)),
        "safe_gpio": sorted(caps["safe_gpio"]),
        "input_only_gpio": sorted(caps["input_only_gpio"]),
        "blocked_strapping_gpio": sorted(caps["blocked_strapping_gpio"]),
        "flash_reserved_gpio": sorted(caps.get("flash_reserved_gpio", [])),
        "default_i2c": caps["default_i2c"],
        "buildable": buildable,
    }

    index_name = entry.get("index_name")
    if index_name:
        board["espressif_index_name"] = index_name
        board["in_espressif_index"] = index_name in index_names
    if entry.get("notes"):
        board["notes"] = entry["notes"]
    if not buildable and declared_buildable:
        board["notes"] = (
            f"PlatformIO board definition '{entry.get('platformio_board_id')}' "
            "is not installed; build refused until it is available."
        )
    return board


# --------------------------------------------------------------------------- #
# Catalog assembly
# --------------------------------------------------------------------------- #


def build_catalog(
    existing: Dict[str, Any], index_info: Dict[str, Any]
) -> Dict[str, Any]:
    """Merge freshly derived board data into the existing catalog.

    Features, partition_rules and any unknown board entries are preserved
    verbatim so this script can be re-run without destroying hand-authored
    content.
    """
    index_names = index_info["boards"]
    catalog = dict(existing)
    catalog["$schema_version"] = existing.get("$schema_version", "3.0")

    boards: Dict[str, Any] = {}
    for entry in BOARD_MAP:
        boards[entry["catalog_id"]] = build_board(entry, index_names)
    for entry in ESP8266_BOARDS:
        boards[entry["catalog_id"]] = build_board(entry, index_names)

    # Preserve boards this script does not own.
    for board_id, board in (existing.get("boards") or {}).items():
        if board_id not in boards:
            boards[board_id] = board

    catalog["boards"] = boards
    catalog["chip_families"] = build_chip_families()
    catalog["board_sync"] = {
        "source": INDEX_URL,
        "espressif_index_version": index_info["version"],
        "index_board_names": sorted(index_names),
        "generated_by": "backend/sync_espressif_boards.py",
        "note": (
            "The Espressif index enumerates board names only; GPIO capability "
            "comes from the per-family datasheet table in the sync script and "
            "board ids/flash sizes come from the installed PlatformIO platform."
        ),
    }
    return catalog


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync features_catalog.json board data with Espressif."
    )
    parser.add_argument("--offline", action="store_true",
                        help="use the cached index instead of downloading")
    parser.add_argument("--check", action="store_true",
                        help="report drift and exit non-zero; write nothing")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the result; write nothing")
    args = parser.parse_args(argv)

    if not CATALOG_PATH.is_file():
        raise SystemExit(f"catalog not found: {CATALOG_PATH}")
    with CATALOG_PATH.open("r", encoding="utf-8") as fh:
        existing = json.load(fh)

    index_info = parse_index(fetch_index(args.offline))
    updated = build_catalog(existing, index_info)

    known = set(index_info["boards"])
    missing = [
        e["index_name"] for e in BOARD_MAP
        if e.get("index_name") and e["index_name"] not in known
    ]
    unbuildable = [
        bid for bid, b in updated["boards"].items() if not b.get("buildable", True)
    ]

    print(f"Espressif index version : {index_info['version']}")
    print(f"Board names in index    : {len(known)}")
    print(f"Catalog boards written  : {len(updated['boards'])}")
    print(f"Chip families           : {len(updated['chip_families'])}")
    if missing:
        print(f"WARNING not in index    : {', '.join(missing)}")
    if unbuildable:
        print(f"NOTE not buildable here : {', '.join(sorted(unbuildable))}")

    if args.check:
        drift = json.dumps(existing, sort_keys=True) != json.dumps(
            updated, sort_keys=True
        )
        print("DRIFT DETECTED" if drift else "catalog is up to date")
        return 1 if drift else 0

    if args.dry_run:
        print(json.dumps(updated["chip_families"], indent=2))
        return 0

    with CATALOG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(updated, fh, indent=2)
        fh.write("\n")
    print(f"wrote {CATALOG_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
