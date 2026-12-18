"""TDD regression and security tests for backend pipeline blockers 1-5."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_module_forge  # noqa: E402
import ai_validator  # noqa: E402
import compiler  # noqa: E402
import m5burner_ai  # noqa: E402
import sim_verify  # noqa: E402
import sync_espressif_boards  # noqa: E402


# --------------------------------------------------------------------------- #
# 1. Exact Field Validation & Auto-Default Backfill
# --------------------------------------------------------------------------- #


def test_optional_pin_auto_and_empty_coerce_to_default_or_none():
    catalog = compiler.load_catalog()

    # ir_tx_pin: "Auto" on M5StickC Plus2 resolves to built-in GPIO19 instead of failing
    req = compiler.BuildRequest(
        board_id="m5stack-stickc-plus2",
        features=["ir_remote"],
        config={"ir_tx_pin": "Auto", "ir_rx_pin": ""},
    )
    resolved = compiler.resolve_request(req, catalog)
    assert resolved.merged_config["ir_tx_pin"] == 19
    assert "ir_rx_pin" not in resolved.merged_config

    # ir_rx_pin: "Auto" coerces cleanly to None/omitted without error
    req_rx = compiler.BuildRequest(
        board_id="esp32dev",
        features=["ir_remote"],
        config={"ir_tx_pin": "auto", "ir_rx_pin": "AUTO"},
    )
    resolved_rx = compiler.resolve_request(req_rx, catalog)
    assert isinstance(resolved_rx.merged_config.get("ir_tx_pin"), int)
    assert "ir_rx_pin" not in resolved_rx.merged_config

    # Also verify m5burner_ai._synthesize_safe_config handles "Auto" on optional pins
    synth_cfg, _ = m5burner_ai._synthesize_safe_config(
        catalog["boards"]["m5stack-stickc-plus2"],
        ["ir_remote"],
        catalog,
        {"ir_tx_pin": "Auto", "ir_rx_pin": "Auto"},
    )
    assert synth_cfg["ir_tx_pin"] == 19
    assert "ir_rx_pin" not in synth_cfg


def test_invalid_field_emits_exact_field_name_and_reason_in_400_and_stage2_stream():
    client = TestClient(compiler.app)

    # Invalid optional pin override value (non-Auto string)
    res = client.post(
        "/api/build",
        json={
            "board_id": "esp32dev",
            "features": ["ir_remote"],
            "config": {"ir_tx_pin": "bad_pin"},
        },
    )
    assert res.status_code == 400
    body = res.json()
    assert "invalid_fields" in body
    assert "ir_tx_pin" in body["invalid_fields"]
    assert "Invalid ir_tx_pin:" in body["detail"]
    assert "bad_pin" in body["detail"]

    # If a catalog marks a pin field strictly required with no default and receives "Auto",
    # it must emit Invalid <field>: "Auto" in both HTTP 400 JSON and Stage 2 stream log.
    cat_custom = compiler.load_catalog()
    ir_feat = next(f for f in cat_custom["features"] if f["id"] == "ir_remote")
    ir_feat["config_fields"] = ["ir_tx_pin"]
    ir_feat["optional_config_fields"] = ["ir_rx_pin"]
    ir_feat["config_field_meta"]["ir_tx_pin"] = {"required": True, "default": None}
    ir_feat["config_defaults"] = {}

    with pytest.raises(HTTPException) as exc:
        compiler.resolve_request(
            compiler.BuildRequest(
                board_id="esp32dev",
                features=["ir_remote"],
                config={"ir_tx_pin": "Auto"},
            ),
            cat_custom,
        )
    assert exc.value.status_code == 400
    assert "ir_tx_pin" in exc.value.detail["invalid_fields"]
    assert "Invalid ir_tx_pin:" in exc.value.detail["detail"]
    assert "Auto" in exc.value.detail["detail"]

    # Streaming Stage 2 must emit exact field name + reason in both stage 2 log and error event
    s_res = client.post(
        "/api/ai-discover-and-merge?stream=1",
        json={
            "board_id": "esp32dev",
            "requested_functions": [],
            "features": ["wifi", "dht22"],
            "config": {"wifi_ssid": "LabNet", "wifi_pass": "short", "dht_pin": 99},
        },
    )
    assert s_res.status_code == 200
    events = [json.loads(ln) for ln in s_res.text.splitlines() if ln.strip()]
    stage2_err = next(
        (e for e in events if e.get("type") == "stage" and e.get("stage") == 2 and e.get("status") == "error"),
        None,
    )
    assert stage2_err is not None
    joined_log = "\n".join(stage2_err["log"])
    assert "wifi_pass" in joined_log
    assert "dht_pin" in joined_log
    err_ev = next((e for e in events if e.get("type") == "error"), None)
    assert err_ev is not None
    assert "wifi_pass" in err_ev.get("invalid_fields", {})
    assert "dht_pin" in err_ev.get("invalid_fields", {})
    # Sensitive value must never leak into error details
    assert "short" not in err_ev["detail"]


# --------------------------------------------------------------------------- #
# 2. UART0 Pin Protection & Cross-Field Pin Check
# --------------------------------------------------------------------------- #


def test_uart0_pins_excluded_from_auto_assign_and_xiao_lora_cs_is_41():
    catalog = compiler.load_catalog()

    # XIAO_ESP32S3 default lora_cs_pin must be 41 (matching Wio-SX1262)
    req_xiao = compiler.BuildRequest(
        board_id="seeed_xiao_esp32s3",
        features=["lora_radio"],
        config={"lora_cs_pin": "Auto"},
    )
    res_xiao = compiler.resolve_request(req_xiao, catalog)
    assert res_xiao.merged_config["lora_cs_pin"] == 41

    # Auto-assign on ESP32-S3 must never assign UART0 pins 43 or 44
    req_s3 = compiler.BuildRequest(
        board_id="seeed_xiao_esp32s3",
        features=["dht22", "relay", "servo", "neopixel", "tft", "sd_logger", "lora_radio"],
        config={},
    )
    res_s3 = compiler.resolve_request(req_s3, catalog)
    assigned_s3 = {
        v for k, v in res_s3.merged_config.items()
        if compiler.is_pin_config_key(k) and isinstance(v, int)
    }
    assert 43 not in assigned_s3
    assert 44 not in assigned_s3
    assert res_s3.merged_config["lora_cs_pin"] == 41

    # Auto-assign on classic ESP32 must never assign UART0 pins 1 or 3 (even if board safe_gpio listed them)
    cat_esp32 = compiler.load_catalog()
    cat_esp32["boards"]["esp32dev"]["safe_gpio"] = [1, 3, 4, 5, 13, 14]
    req_e32 = compiler.BuildRequest(
        board_id="esp32dev",
        features=["dht22", "relay"],
        config={},
    )
    res_e32 = compiler.resolve_request(req_e32, cat_esp32)
    assert res_e32.merged_config["dht_pin"] not in (1, 3)
    assert res_e32.merged_config["relay_pin"] not in (1, 3)

    # sync_espressif_boards must declare UART0 pins and XIAO Wio-SX1262 GPIO 41
    assert set(sync_espressif_boards.CHIP_FAMILIES["ESP32"].get("uart0_gpio", [])) == {1, 3}
    assert set(sync_espressif_boards.CHIP_FAMILIES["ESP32-S3"].get("uart0_gpio", [])) == {43, 44}


def test_module_configuration_pin_overrides_validated_with_feature_pins():
    client = TestClient(compiler.app)

    # Optional Module Configuration pin override (lora_dio1_pin) colliding with assigned feature pin (dht_pin)
    res_conflict = client.post(
        "/api/build",
        json={
            "board_id": "esp32dev",
            "features": ["dht22", "lora_radio"],
            "config": {"dht_pin": 4, "lora_dio1_pin": 4},
        },
    )
    assert res_conflict.status_code == 400
    body = res_conflict.json()
    assert "dht_pin" in body["detail"] and "lora_dio1_pin" in body["detail"]
    assert "invalid_fields" in body

    # Explicit extra Module Configuration pin override (cc1101_cs) colliding with tft_cs_pin must also fail
    res_extra = client.post(
        "/api/build",
        json={
            "board_id": "seeed_xiao_esp32s3",
            "features": ["tft"],
            "config": {"tft_cs_pin": 7, "tft_dc_pin": 8, "cc1101_cs": 7},
        },
    )
    assert res_extra.status_code == 400
    body_extra = res_extra.json()
    assert "cc1101_cs" in body_extra["detail"] and "tft_cs_pin" in body_extra["detail"]


# --------------------------------------------------------------------------- #
# 3. Live Line-by-Line pio run & QEMU Streaming + Cancel Endpoint
# --------------------------------------------------------------------------- #


def test_live_pio_popen_streaming_and_cancel_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(compiler, "pio_launcher", lambda: ["fake-pio", "run"])

    # 1) Verify compile_firmware streams live Popen stdout lines via on_progress
    class _FakePioProc:
        def __init__(self, *args, **kwargs):
            self.pid = 424242
            self._lines = [
                "Processing esp32dev (platform: espressif32)\n",
                "Compiling .pio/build/esp32dev/src/main.cpp.o\n",
                "Linking .pio/build/esp32dev/firmware.elf\n",
                "Building .pio/build/esp32dev/firmware.bin\n",
            ]
            self._idx = 0
            self.returncode = 0
            self._cwd = Path(kwargs["cwd"])
            bdir = self._cwd / ".pio" / "build" / "esp32dev"
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / "firmware.bin").write_bytes(b"APP")
            (bdir / "bootloader.bin").write_bytes(b"BOOT")
            (bdir / "partitions.bin").write_bytes(b"PART")

            class _Stdout:
                def __init__(self, lines):
                    self._lines = iter(lines)

                def readline(self):
                    return next(self._lines, "")

                def close(self):
                    pass

            self.stdout = _Stdout(self._lines)

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

    orig_popen = compiler.subprocess.Popen

    def _popen_dispatch(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args", [])
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "fake-pio":
            return _FakePioProc(*args, **kwargs)
        return orig_popen(*args, **kwargs)

    monkeypatch.setattr(compiler.subprocess, "Popen", _popen_dispatch)
    monkeypatch.setattr(sim_verify, "find_esptool", lambda: None)
    monkeypatch.setattr(
        compiler,
        "simulate_in_qemu",
        lambda *a, **kw: {
            "ok": True,
            "status": "passed",
            "summary": "ESP32 booted in QEMU",
            "machine": "esp32",
            "uart": "=== firmware_core boot ===\n=== setup complete ===\n",
            "log": ["[passed] ok"],
            "checks": [],
        },
    )

    seen_pio_lines = []

    def progress(ev, data):
        if ev == "pio_line":
            seen_pio_lines.append(data["line"])

    catalog = compiler.load_catalog()
    resolved = compiler.resolve_request(
        compiler.BuildRequest(board_id="esp32dev", features=[], config={}),
        catalog,
    )
    job_id, _sim = compiler.compile_firmware(resolved, catalog, on_progress=progress)
    assert len(seen_pio_lines) == 4
    assert "Compiling .pio/build/esp32dev/src/main.cpp.o" in seen_pio_lines

    # 2) Verify POST /api/build/{job_id}/cancel terminates active pio.exe & qemu-system-*.exe
    killed_procs = []

    class _FakeCancelProc:
        def __init__(self, pid: int, name: str):
            self.pid = pid
            self.name = name
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            killed_procs.append((self.name, "terminate"))
            self._rc = -15

        def kill(self):
            killed_procs.append((self.name, "kill"))
            self._rc = -9

    active_id = "0123456789abcdef0123456789abcdef"
    cancel_ev = compiler._register_job(active_id)
    pio_proc = _FakeCancelProc(11111, "pio.exe")
    qemu_proc = _FakeCancelProc(22222, "qemu-system-xtensa.exe")
    compiler._register_job_process(active_id, pio_proc)
    compiler._register_job_process(active_id, qemu_proc)
    try:
        client = TestClient(compiler.app)
        c_res = client.post(f"/api/build/{active_id}/cancel")
        assert c_res.status_code == 200, c_res.text
        c_body = c_res.json()
        assert c_body["cancelled"] is True
        assert c_body["job_id"] == active_id
        assert cancel_ev.is_set()
        assert any(name == "pio.exe" for name, _ in killed_procs)
        assert any(name == "qemu-system-xtensa.exe" for name, _ in killed_procs)

        # Non-existent active job returns 404
        assert client.post("/api/build/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/cancel").status_code == 404
    finally:
        compiler._unregister_job(active_id)


# --------------------------------------------------------------------------- #
# 4. QEMU Hard Timeout, Chip/Flash Matching & Clean Skip
# --------------------------------------------------------------------------- #


def test_qemu_chip_skip_flash_matching_and_hard_25s_timeout(monkeypatch, tmp_path):
    # Unsupported chips must be cleanly skipped with exact summary and still allow Stage 5
    for chip in ("ESP32-C5", "ESP32-H2", "ESP32-P4", "ESP8266"):
        assert chip not in sim_verify.QEMU_MACHINES
        res = sim_verify.boot_test_file(chip, tmp_path / "missing.bin")
        assert res.status == "skipped"
        assert "Skipped — QEMU unsupported for this chip" in res.summary

    # Stage 4 skips cleanly while Stage 5 stays unlocked for unsupported chips
    boot_stage = compiler._boot_stage(
        {
            "status": "skipped",
            "summary": "Skipped — QEMU unsupported for this chip (ESP32-C5).",
            "log": ["[skipped] Simulation boot test: Skipped — QEMU unsupported for this chip (ESP32-C5)."],
            "uart": "",
        }
    )
    assert boot_stage["status"] == "skipped"
    assert "Skipped — QEMU unsupported for this chip" in boot_stage["summary"]
    flash_stage = compiler._flash_stage("0123456789abcdef0123456789abcdef", {"status": "skipped"})
    assert flash_stage["status"] == "success"

    # Flash size matching (4MB vs 8MB vs 16MB, and clamping 32MB -> 16MB)
    assert sim_verify.match_qemu_flash_bytes(4) == 4 * 1024 * 1024
    assert sim_verify.match_qemu_flash_bytes(8) == 8 * 1024 * 1024
    assert sim_verify.match_qemu_flash_bytes(16) == 16 * 1024 * 1024
    assert sim_verify.match_qemu_flash_bytes(32) == 16 * 1024 * 1024

    # Hard 25s wall-clock cap: passing timeout=90 must be clamped to <= 25s
    assert sim_verify.QEMU_HARD_TIMEOUT_SECONDS == 25
    recorded_timeout = {}

    def fake_watch(proc, chip_family, timeout, cdc_on_boot=False, **kwargs):
        recorded_timeout["value"] = timeout
        return sim_verify.CheckResult("Simulation boot test", "failed", "timeout test", [])

    fake_qemu = tmp_path / "qemu-system-xtensa.exe"
    fake_qemu.write_bytes(b"")
    flash_file = tmp_path / "qemu_flash.bin"
    flash_file.write_bytes(b"\xff" * (8 * 1024 * 1024))

    class _DummyQemu:
        pid = 98765
        stdout = None

        def poll(self):
            return 0

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(sim_verify, "find_qemu", lambda _c: fake_qemu)
    monkeypatch.setattr(sim_verify.subprocess, "Popen", lambda *a, **kw: _DummyQemu())
    monkeypatch.setattr(sim_verify, "_watch_boot", fake_watch)

    sim_verify.boot_test_file("ESP32-S3", flash_file, timeout=90)
    assert recorded_timeout["value"] <= 25


# --------------------------------------------------------------------------- #
# 5. C++ String Escaping, platformio.ini Allowlist, Shared Cache & Forge )
# --------------------------------------------------------------------------- #


def test_cpp_escaping_for_special_chars_in_wifi_pass_and_custom_rule():
    # Special characters \, ", \n, \r must be escaped properly
    escaped = compiler.cpp_escape('a\\b"c\nd\re')
    assert escaped == '"a\\\\b\\"c\\nd\\re"'

    # Wi-Fi password with quotes and backslashes must pass validation and produce valid C++
    catalog = compiler.load_catalog()
    req = compiler.BuildRequest(
        board_id="esp32dev",
        features=["wifi"],
        config={"wifi_ssid": 'Lab"Net\\1', "wifi_pass": 'P@ss"word\\123'},
    )
    resolved = compiler.resolve_request(req, catalog)
    uc = compiler.render_user_config(
        resolved,
        custom_rule_prompt='Rule line 1: use "GPIO 4"\nRule line 2: path C:\\temp\r\n#endif',
    )
    assert '#define WIFI_SSID "Lab\\"Net\\\\1"' in uc
    assert '#define WIFI_PASS "P@ss\\"word\\\\123"' in uc
    assert "\\nRule line 2: path C:\\\\temp\\r\\n#endif" in uc

    # Real C++17 preprocessor + syntax check must pass cleanly
    errs, _ = ai_validator.check_cpp_syntax(["wifi"], catalog, uc)
    assert errs == [], errs

    # Custom header validator in m5burner_ai must not falsely reject "..." ellipsis strings
    hdr = (
        "#pragma once\n"
        "#include <Arduino.h>\n"
        "namespace ai_custom_rule_mod {\n"
        '  inline void begin() { Serial.println("Booting..."); }\n'
        "  inline void loop() {}\n"
        "}\n"
    )
    assert m5burner_ai._validate_custom_header(hdr) is not None


def test_platformio_ini_strict_allowlist_and_shared_libdeps_cache():
    catalog = compiler.load_catalog()
    resolved = compiler.resolve_request(
        compiler.BuildRequest(board_id="esp32dev", features=["oled"], config={}),
        catalog,
    )
    ini = compiler.render_platformio_ini(resolved, catalog)
    assert "[platformio]" in ini
    assert "libdeps_dir =" in ini
    assert compiler.validate_platformio_ini(ini) == ini

    # extra_scripts and shell hooks must be blocked by strict allowlist
    with pytest.raises(ValueError):
        compiler.validate_platformio_ini(ini + "\nextra_scripts = pre:pwn.py\n")

    with pytest.raises(ValueError):
        compiler.validate_platformio_ini(ini + "\nupload_command = cmd.exe /c whoami\n")

    with pytest.raises(ValueError):
        compiler.validate_platformio_ini(
            "[env:esp32dev]\nplatform = espressif32\nboard = esp32dev\nframework = arduino\n"
            "build_flags =\n    !python -c 'import os'\n"
        )


def test_forge_log_has_closing_paren_in_ref(monkeypatch):
    catalog = compiler.load_catalog()
    monkeypatch.setattr(ai_module_forge, "_fetch_github_text", lambda _u, _m: None)
    forged, logs = ai_module_forge.synthesize_custom_module(
        requested_function="mQuickJS JavaScript interpreter from Bruce",
        board=catalog["boards"]["esp32dev"],
        github_ref={"name": "Bruce", "github": "https://github.com/BruceDevices/firmware"},
        github_files=["src/core/interpreter.h"],
        discovered_libs=[],
    )
    assert any(
        f"[forge] Generated src/modules/{forged['filename']} (ref: " in ln and ln.endswith(")")
        for ln in logs
    ), logs
