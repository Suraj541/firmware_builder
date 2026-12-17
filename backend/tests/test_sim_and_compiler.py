"""Tests for backend/compiler.py and backend/sim_verify.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compiler  # noqa: E402
import sim_verify  # noqa: E402


def test_qemu_binaries_resolve_from_tools():
    xtensa_sim = sim_verify.find_qemu("ESP32")
    riscv_sim = sim_verify.find_qemu("ESP32-C3")
    assert xtensa_sim is not None and xtensa_sim.name.startswith("qemu-system-xtensa")
    assert riscv_sim is not None and riscv_sim.name.startswith("qemu-system-riscv32")

    xtensa_cmp = compiler.qemu_binary("ESP32")
    riscv_cmp = compiler.qemu_binary("ESP32-C3")
    assert xtensa_cmp is not None and xtensa_cmp.is_file()
    assert riscv_cmp is not None and riscv_cmp.is_file()


def test_sim_verify_judge_boot_always_returns_check_result():
    passed = sim_verify._judge_boot(
        f"{sim_verify.BOOT_BANNER}\n{sim_verify.BOOT_SETUP_DONE}\n", "ESP32"
    )
    assert passed.status == "passed"

    banner_only = sim_verify._judge_boot(f"{sim_verify.BOOT_BANNER}\n", "ESP32")
    assert banner_only.status == "passed"

    phy_skip = sim_verify._judge_boot("abort() at phy_module_has_clock_bits", "ESP32")
    assert phy_skip.status == "skipped"

    panic = sim_verify._judge_boot("Guru Meditation Error: Core 0 panic'ed", "ESP32")
    assert panic.status == "failed"

    reset_only = sim_verify._judge_boot("rst:0x1 (POWERON_RESET),boot:0x13", "ESP32")
    assert reset_only.status == "failed"

    empty = sim_verify._judge_boot("", "ESP32")
    assert empty.status == "failed"


def test_compiler_injects_default_i2c_for_all_i2c_modules():
    catalog = compiler.load_catalog()
    req = compiler.BuildRequest(
        board_id="esp32dev",
        features=["oled", "bme280", "mpu6050"],
        config={},
    )
    resolved = compiler.resolve_request(req, catalog)
    defines = dict(resolved.defines)
    assert defines["OLED_SDA"] == "21"
    assert defines["OLED_SCL"] == "22"
    assert defines["BME_SDA"] == "21"
    assert defines["BME_SCL"] == "22"
    assert defines["MPU_SDA"] == "21"
    assert defines["MPU_SCL"] == "22"


def test_health_and_catalog_endpoints():
    health = compiler.health()
    assert health["status"] == "ok"
    assert "esp32dev" in health["boards"]

    resp = compiler.get_catalog()
    assert resp.status_code == 200
    data = json.loads(resp.body)
    assert "boards" in data and "features" in data
