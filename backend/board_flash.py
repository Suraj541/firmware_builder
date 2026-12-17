"""backend/board_flash.py -- per-chip ESP boot/flash layout.

The esp-web-tools manifest must describe every image a *blank* chip needs and
the exact flash offset for each one. Those offsets are NOT uniform across the
ESP32 family. They come from the Arduino framework's own build script, which is
authoritative for espressif32 9.x:

    framework-arduinoespressif32/tools/platformio-build.py
        BOOTLOADER_OFFSETS = {
            "esp32": "0x1000",  "esp32s2": "0x1000",
            "esp32s3": "0x0",   "esp32c2": "0x0", "esp32c3": "0x0",
            "esp32c5": "0x2000","esp32c6": "0x0", "esp32h2": "0x0",
            "esp32p4": "0x2000",
        }
        FLASH_EXTRA_IMAGES = [(bootloader_off, bootloader.bin),
                              ("0x8000", partitions.bin),
                              ("0xe000", boot_app0.bin)]

Flashing every family's bootloader at 0x1000 (or omitting the boot images
altogether) produces a board that enumerates but never boots: the ROM loader
reads, say, ESP32-S3's flash at 0x0 and finds no image. This module centralises
the rule so both the file-copy step and the manifest builder agree.

ESP8266 is different: Arduino's linker wraps eboot + app into one combined
`firmware.bin` flashed at 0x0, and it has no partition table or otadata.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# chip_family (catalog) -> PlatformIO `build.mcu` (used to look up the offset)
CHIP_MCU = {
    "ESP32": "esp32",
    "ESP32-S2": "esp32s2",
    "ESP32-S3": "esp32s3",
    "ESP32-C2": "esp32c2",
    "ESP32-C3": "esp32c3",
    "ESP32-C5": "esp32c5",
    "ESP32-C6": "esp32c6",
    "ESP32-H2": "esp32h2",
    "ESP32-P4": "esp32p4",
}

# Second-stage bootloader offset per MCU (Arduino framework, espressif32 9.x).
BOOTLOADER_OFFSETS = {
    "esp32": 0x1000,
    "esp32s2": 0x1000,
    "esp32s3": 0x0,
    "esp32c2": 0x0,
    "esp32c3": 0x0,
    "esp32c5": 0x2000,
    "esp32c6": 0x0,
    "esp32h2": 0x0,
    "esp32p4": 0x2000,
}

# The application image always starts at app0 after the 0x8000 partition table.
APP_OFFSET = 0x10000
PARTITIONS_OFFSET = 0x8000
BOOT_APP0_OFFSET = 0xE000

# Families that boot via bootloader + partition table (i.e. every ESP32).
ESP32_FAMILIES = frozenset(CHIP_MCU)


def is_esp32(chip_family: str) -> bool:
    return chip_family in CHIP_MCU


def bootloader_offset(chip_family: str) -> Optional[int]:
    """Flash offset of the second-stage bootloader, or None for ESP8266."""
    mcu = CHIP_MCU.get(chip_family)
    return BOOTLOADER_OFFSETS.get(mcu) if mcu else None


def needs_boot_app0(chip_family: str, ota_capable: bool) -> bool:
    """boot_app0.bin seeds otadata so an OTA layout boots app0.

    On a single-slot huge_app.csv table the 0xe000 region is otadata *by
    layout* but there is no app1; the seed is harmless and Arduino still flashes
    it, but it is only meaningful when the table has an ota subtype. Keeping the
    rule explicit avoids flashing 8 KB of otadata into a factory-only build.
    """
    return is_esp32(chip_family) and ota_capable


def boot_artifacts(chip_family: str) -> List[Tuple[str, str, int]]:
    """(artifact key, build-dir file name, offset) for the extra images."""
    parts = [
        ("bootloader", "bootloader.bin", bootloader_offset(chip_family) or 0),
        ("partitions", "partitions.bin", PARTITIONS_OFFSET),
    ]
    return parts


def flash_layout(
    chip_family: str, artifacts: Dict[str, str], ota_capable: bool
) -> List[Tuple[str, int]]:
    """Ordered (filename, offset) list for the esp-web-tools manifest.

    `artifacts` maps keys ("app", "bootloader", "partitions", "boot_app0") to
    file names under OUTPUT_DIR. Only files actually present are emitted, so a
    legacy job compiled before this rule still produces a flashable (if
    app-only) manifest instead of a 404.
    """
    app = artifacts.get("app")
    layout: List[Tuple[str, int]] = []
    if not app:
        return layout

    if not is_esp32(chip_family):
        # ESP8266: single combined image at the start of flash.
        return [(app, 0x0)]

    boot = artifacts.get("bootloader")
    parts = artifacts.get("partitions")
    boot_app0 = artifacts.get("boot_app0")

    if boot and parts and (not needs_boot_app0(chip_family, ota_capable) or boot_app0):
        layout.append((boot, bootloader_offset(chip_family) or 0))
        layout.append((parts, PARTITIONS_OFFSET))
        if needs_boot_app0(chip_family, ota_capable) and boot_app0:
            layout.append((boot_app0, BOOT_APP0_OFFSET))
        layout.append((app, APP_OFFSET))
        return layout

    # Degraded: only the app image exists (old job). Flash it where it belongs.
    return [(app, APP_OFFSET)]


def framework_boot_app0() -> Optional[Path]:
    """Locate boot_app0.bin inside the installed Arduino framework package."""
    packages = Path.home() / ".platformio" / "packages"
    for p in sorted(packages.glob("framework-arduinoespressif32*")):
        candidate = p / "tools" / "partitions" / "boot_app0.bin"
        if candidate.is_file():
            return candidate
    return None


def chip_family_supported(chip_family: str) -> bool:
    return chip_family == "ESP8266" or chip_family in CHIP_MCU
