"""Tests for backend/board_flash.py -- per-chip boot/flash layout.

The expected offsets are copied from the Arduino framework build script
(framework-arduinoespressif32/tools/platformio-build.py, BOOTLOADER_OFFSETS),
not from this module, so the test fails if the module drifts.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import board_flash as bf  # noqa: E402

# Ground truth from platformio-build.py.
EXPECTED_BOOTLOADER = {
    "ESP32": 0x1000,
    "ESP32-S2": 0x1000,
    "ESP32-S3": 0x0,
    "ESP32-C3": 0x0,
    "ESP32-C6": 0x0,
    "ESP32-C5": 0x2000,
    "ESP32-H2": 0x0,
    "ESP32-P4": 0x2000,
}


def test_every_catalog_chip_has_an_offset():
    import json

    catalog = json.loads(
        (Path(__file__).resolve().parents[2] / "features_catalog.json").read_text(encoding="utf-8")
    )
    families = {b["chip_family"] for b in catalog["boards"].values()} - {"ESP8266"}
    assert families <= set(bf.CHIP_MCU), families - set(bf.CHIP_MCU)
    for family in families:
        assert bf.bootloader_offset(family) is not None


def test_bootloader_offsets_match_platformio():
    for family, expected in EXPECTED_BOOTLOADER.items():
        assert bf.bootloader_offset(family) == expected, family


def test_esp8266_has_no_second_stage_offset():
    assert bf.bootloader_offset("ESP8266") is None
    assert bf.is_esp32("ESP8266") is False


def test_esp32_families_are_all_esp32():
    assert "ESP32" in bf.ESP32_FAMILIES
    assert "ESP8266" not in bf.ESP32_FAMILIES
    assert all(f.startswith("ESP32") for f in bf.ESP32_FAMILIES)


def _artifacts():
    return {
        "app": "job.bin",
        "bootloader": "job.bootloader.bin",
        "partitions": "job.partitions.bin",
        "boot_app0": "job.boot_app0.bin",
    }


def test_s3_bootloader_is_flashed_at_zero():
    layout = bf.flash_layout("ESP32-S3", _artifacts(), ota_capable=False)
    offsets = [off for _, off in layout]
    assert offsets[0] == 0x0, "ESP32-S3 bootloader must go to 0x0"
    assert offsets == [0x0, 0x8000, 0x10000]


def test_c5_bootloader_is_flashed_at_0x2000():
    layout = bf.flash_layout("ESP32-C5", _artifacts(), ota_capable=False)
    assert layout[0][1] == 0x2000


def test_classic_esp32_bootloader_at_0x1000_with_ota_seed():
    layout = bf.flash_layout("ESP32", _artifacts(), ota_capable=True)
    assert [off for _, off in layout] == [0x1000, 0x8000, 0xE000, 0x10000]


def test_single_slot_build_omits_boot_app0():
    layout = bf.flash_layout("ESP32", _artifacts(), ota_capable=False)
    assert [off for _, off in layout] == [0x1000, 0x8000, 0x10000]


def test_esp8266_is_single_image_at_zero():
    layout = bf.flash_layout("ESP8266", _artifacts(), ota_capable=False)
    assert layout == [("job.bin", 0x0)]


def test_app_only_job_still_flashes_at_app_offset():
    layout = bf.flash_layout("ESP32-S3", {"app": "old.bin"}, ota_capable=False)
    assert layout == [("old.bin", 0x10000)]
