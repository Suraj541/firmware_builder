"""Tests for ESP32 variant support, AI rule validation, SSRF defense, and sim_verify."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_validator  # noqa: E402
import board_flash  # noqa: E402
import compiler  # noqa: E402
import sim_verify  # noqa: E402


def _fake_request(headers: dict[str, str] | None = None):
    return SimpleNamespace(
        headers=headers or {},
        url=SimpleNamespace(scheme="http", hostname="localhost", port=8000),
    )


def test_all_esp32_variants_resolve_and_render_ini():
    catalog = compiler.load_catalog()
    variants = [
        ("esp32", "ESP32", "esp32dev"),
        ("esp32s2", "ESP32-S2", "esp32-s2-saola-1"),
        ("esp32s3", "ESP32-S3", "esp32-s3-devkitc-1"),
        ("esp32c3", "ESP32-C3", "esp32-c3-devkitm-1"),
        ("esp32c6", "ESP32-C6", "esp32-c6-devkitc-1"),
        ("esp32h2", "ESP32-H2", "esp32-h2-devkitm-1"),
        ("esp32-h2-devkitm-1", "ESP32-H2", "esp32-h2-devkitm-1"),
        ("esp32p4", "ESP32-P4", "esp32p4"),
    ]
    for requested, expected_family, expected_pio_board in variants:
        board = compiler.resolve_board(requested, catalog)
        assert board is not None
        i2c = set((board.get("default_i2c") or {}).values())
        safe_dht = next(p for p in board["safe_gpio"] if p not in i2c)
        req = compiler.BuildRequest(
            board_id=requested,
            features=["dht22", "oled"],
            config={"dht_pin": safe_dht},
        )
        resolved = compiler.resolve_request(req, catalog, allow_unbuildable=True)
        assert resolved.board["chip_family"] == expected_family
        assert resolved.board["board_id"] == expected_pio_board
        ini = compiler.render_platformio_ini(resolved, catalog)
        assert f"board = {expected_pio_board}" in ini
        assert "-D FEATURE_DHT22" in ini
        assert "-D FEATURE_OLED" in ini
        assert "adafruit/DHT sensor library" in ini
        assert "adafruit/Adafruit SSD1306" in ini
        assert "board_build.partitions = huge_app.csv" in ini


def test_esp8266_skips_esp32servo_and_rejects_ble():
    catalog = compiler.load_catalog()
    req = compiler.BuildRequest(board_id="nodemcuv2", features=["servo"], config={"servo_pin": 4})
    resolved = compiler.resolve_request(req, catalog)
    ini = compiler.render_platformio_ini(resolved, catalog)
    assert "-D FEATURE_SERVO" in ini
    assert "ESP32Servo" not in ini

    with pytest.raises(HTTPException) as exc:
        compiler.resolve_request(
            compiler.BuildRequest(board_id="nodemcuv2", features=["ble_beacon"], config={}),
            catalog,
        )
    assert exc.value.status_code == 400


def test_chip_radio_incompatibilities_rejected():
    catalog = compiler.load_catalog()
    with pytest.raises(HTTPException):
        compiler.resolve_request(
            compiler.BuildRequest(board_id="esp32s2", features=["ble_beacon"], config={}),
            catalog,
        )
    with pytest.raises(HTTPException):
        compiler.resolve_request(
            compiler.BuildRequest(
                board_id="esp32h2",
                features=["wifi"],
                config={"wifi_ssid": "LabNet", "wifi_pass": "secretpass"},
            ),
            catalog,
        )


def test_pin_conflict_and_input_only_rules():
    catalog = compiler.load_catalog()
    # Input-only pin 34 cannot drive DHT22 or OLED SDA
    with pytest.raises(HTTPException):
        compiler.resolve_request(
            compiler.BuildRequest(board_id="esp32dev", features=["dht22"], config={"dht_pin": 34}),
            catalog,
        )
    # Relay pin colliding with default OLED SDA (21) must fail
    with pytest.raises(HTTPException):
        compiler.resolve_request(
            compiler.BuildRequest(
                board_id="esp32dev",
                features=["relay", "oled"],
                config={"relay_pin": 21},
            ),
            catalog,
        )
    # Shared I2C bus between OLED and BME280 on default SDA=21, SCL=22 is allowed
    resolved = compiler.resolve_request(
        compiler.BuildRequest(board_id="esp32dev", features=["oled", "bme280"], config={}),
        catalog,
    )
    errs, _ = ai_validator.check_pin_conflicts(
        resolved.board, resolved.feature_ids, resolved.merged_config
    )
    assert errs == []


def test_partition_limits_and_cpp_syntax_checks():
    catalog = compiler.load_catalog()
    all_features = [f["id"] for f in catalog["features"]]
    req = compiler.BuildRequest(
        board_id="esp32dev",
        features=all_features,
        config={
            "wifi_ssid": "LabNet",
            "wifi_pass": "supersecret",
            "mqtt_broker": "192.168.1.10",
            "mqtt_topic": "lab/esp32/telemetry",
            "webhook_url": "https://example.com/hook",
            "ws_host": "192.168.1.10",
            "dht_pin": 4,
            "ultrasonic_trig_pin": 5,
            "ultrasonic_echo_pin": 34,
            "relay_pin": 26,
            "servo_pin": 13,
            "neopixel_pin": 14,
            "tft_cs_pin": 17,
            "tft_dc_pin": 16,
            "ota_hostname": "esp32-lab",
            "ota_password": "otasecret",
            "sd_cs_pin": 27,
        },
    )
    resolved = compiler.resolve_request(req, catalog)
    assert resolved.partition["file"] == "min_spiffs.csv"
    user_cfg = compiler.render_user_config(resolved)
    errs, logs = ai_validator.run_deterministic_rules(
        resolved.board,
        resolved.feature_ids,
        resolved.partition,
        resolved.merged_config,
        catalog,
        user_cfg,
    )
    assert errs == [], errs
    assert any("C++ syntax check passed" in ln or "C++ preprocessor" in ln for ln in logs)

    # Bad C++ syntax fails check_cpp_syntax
    bad_errs, _ = ai_validator.check_cpp_syntax([], catalog, "#ifdef UNCLOSED\n")
    assert bad_errs


def test_real_partition_binary_and_esptool_verification():
    sample_bin = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.bin"
    sample_parts = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.partitions.bin"
    if not (sample_bin.is_file() and sample_parts.is_file()):
        pytest.skip("sample compiled artifacts not present")

    part_res = sim_verify.verify_partitions(
        sample_parts,
        sample_bin,
        chip_family="ESP32",
        ota_capable=False,
        max_app_bytes=ai_validator.PARTITION_APP_LIMITS["huge_app.csv"],
    )
    assert part_res.status == "passed", part_res

    # Claiming OTA-capable on a single-slot huge_app.csv partitions.bin fails
    ota_mismatch = sim_verify.verify_partitions(
        sample_parts,
        sample_bin,
        chip_family="ESP32",
        ota_capable=True,
        max_app_bytes=ai_validator.PARTITION_APP_LIMITS["min_spiffs.csv"],
    )
    assert ota_mismatch.status == "failed"

    img_res = sim_verify.verify_image(sample_bin, "ESP32")
    assert img_res.status == "passed", img_res

    # Oversized limit check fails cleanly
    too_small = sim_verify.verify_partitions(
        sample_parts, sample_bin, chip_family="ESP32", ota_capable=False, max_app_bytes=1024
    )
    assert too_small.status == "failed"


def test_board_flash_non_ota_layout_includes_boot_parts():
    artifacts = {
        "app": "job.bin",
        "bootloader": "job.bootloader.bin",
        "partitions": "job.partitions.bin",
    }
    layout = board_flash.flash_layout("ESP32", artifacts, ota_capable=False)
    assert layout == [
        ("job.bootloader.bin", 0x1000),
        ("job.partitions.bin", 0x8000),
        ("job.bin", 0x10000),
    ]


def test_ssrf_and_credential_redaction():
    # Cloud metadata IP blocked
    with pytest.raises(ValueError):
        ai_validator.validate_ai_base_url("http://169.254.169.254/latest/meta-data", "openrouter")
    # Private LAN IP blocked
    with pytest.raises(ValueError):
        ai_validator.validate_ai_base_url("https://192.168.1.5/v1", "openai-compatible")
    # Loopback blocked for remote provider
    with pytest.raises(ValueError):
        ai_validator.validate_ai_base_url("http://127.0.0.1:8000/v1", "openrouter")
    # HTTP blocked for non-local
    with pytest.raises(ValueError):
        ai_validator.validate_ai_base_url("http://openrouter.ai/api/v1", "openrouter")
    # Userinfo blocked
    with pytest.raises(ValueError):
        ai_validator.validate_ai_base_url("https://user:pass@openrouter.ai/api/v1", "openrouter")
    # Ollama local allowed
    assert (
        ai_validator.validate_ai_base_url("http://localhost:11434/v1/", "ollama")
        == "http://localhost:11434/v1"
    )

    creds = ai_validator.extract_ai_credentials(
        {
            "provider": "ollama",
            "base_url": "http://localhost:11434/v1",
            "api_key": "ignored-key-value",
            "model": "llama3.2",
        }
    )
    assert creds is not None
    assert "ignored-key-value" not in repr(creds)

    # Secrets must be redacted before sending to LLM
    _sys, user_json = ai_validator._build_ai_prompt_payload(
        board={"board_id": "esp32dev", "chip_family": "ESP32", "flash_size_mb": 4},
        feature_ids=["wifi", "ota"],
        partition={"file": "min_spiffs.csv", "ota_capable": True},
        merged_config={"wifi_ssid": "LabNet", "wifi_pass": "TopSecretPass!"},
        user_config_source='#define WIFI_SSID "LabNet"\n#define WIFI_PASS "TopSecretPass!"\n',
        platformio_ini="[env:esp32dev]",
        custom_rule_prompt="Reject GPIO 12",
    )
    assert "TopSecretPass!" not in user_json
    assert "<REDACTED>" in user_json


def test_ai_validate_and_build_endpoint_flow(monkeypatch):
    # 1. AI rejection aborts before compile_firmware is ever called
    called_compile = False

    def fail_if_compiled(*args, **kwargs):
        nonlocal called_compile
        called_compile = True
        raise AssertionError("compile_firmware must not run when AI rejects")

    monkeypatch.setattr(compiler, "compile_firmware", fail_if_compiled)
    monkeypatch.setattr(
        ai_validator,
        "call_ai_reviewer",
        lambda **kw: {
            "approved": False,
            "summary": "Custom rule violated: missing OLED display",
            "issues": ["Custom rule requires OLED"],
        },
    )

    req = compiler.AiBuildRequest(
        board_id="esp32dev",
        features=["relay"],
        config={"relay_pin": 26},
        custom_rule_prompt="Always require an OLED display",
    )
    headers = {
        "X-AI-Provider": "ollama",
        "X-AI-Base-Url": "http://localhost:11434/v1",
        "X-AI-Model": "llama3.2",
    }
    with pytest.raises(HTTPException) as exc:
        compiler.ai_validate_and_build(req, _fake_request(headers))
    assert exc.value.status_code == 400
    assert not called_compile

    # 2. AI approval proceeds to compile and returns 4-stage pipeline response
    monkeypatch.setattr(
        ai_validator,
        "call_ai_reviewer",
        lambda **kw: {"approved": True, "summary": "All rules satisfied", "issues": []},
    )
    monkeypatch.setattr(
        compiler,
        "compile_firmware",
        lambda resolved, cat: (
            "0" * 32,
            {
                "ok": True,
                "status": "passed",
                "summary": "ESP32 booted in QEMU: banner and setup() completed.",
                "machine": "esp32",
                "uart": "=== firmware_core boot ===\n=== setup complete ===\n",
                "log": ["[passed] Image integrity: esptool accepted"],
                "checks": [{"name": "Image integrity", "status": "passed", "summary": "ok", "log": []}],
                "size_bytes": 292000,
            },
        ),
    )

    resp = compiler.ai_validate_and_build(req, _fake_request(headers))
    assert resp.status_code == 201
    body = json.loads(resp.body)
    assert body["manifest_url"] == f"/api/manifest/{'0' * 32}.json"
    assert body["bin_url"] == f"/api/bin/{'0' * 32}.bin"
    assert [s["id"] for s in body["stages"]] == ["validate", "compile", "boot", "flash"]
    assert [s["label"] for s in body["stages"]] == [
        "AI Rule Validation",
        "PlatformIO Compile",
        "QEMU Simulation Boot Test",
        "Ready to Flash",
    ]
    assert any("All rules satisfied" in line for line in body["stages"][0]["log"])


def test_simulate_in_qemu_standalone_merges_4mb_flash_and_detects_panics(monkeypatch, tmp_path):
    sample_bin = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.bin"
    sample_boot = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.bootloader.bin"
    sample_parts = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.partitions.bin"
    if not (sample_bin.is_file() and sample_boot.is_file() and sample_parts.is_file()):
        pytest.skip("sample compiled artifacts not present")

    build_dir = tmp_path / ".pio" / "build" / "esp32dev"
    build_dir.mkdir(parents=True)
    (build_dir / "firmware.bin").write_bytes(sample_bin.read_bytes())
    (build_dir / "bootloader.bin").write_bytes(sample_boot.read_bytes())
    (build_dir / "partitions.bin").write_bytes(sample_parts.read_bytes())

    monkeypatch.setattr(
        sim_verify,
        "run_static_check",
        lambda pdir, env: sim_verify.CheckResult("PlatformIO static check", "passed", "0 errors", []),
    )
    seen = {}

    def fake_boot_file(chip_family, flash_path, timeout=sim_verify.BOOT_TIMEOUT):
        seen["chip_family"] = chip_family
        seen["flash_size"] = flash_path.stat().st_size
        seen["flash_name"] = flash_path.name
        return sim_verify.CheckResult(
            "Simulation boot test",
            "passed",
            "ESP32 booted in QEMU: banner and setup() completed.",
            ["=== firmware_core boot ==="],
            uart="=== firmware_core boot ===\n=== setup complete ===\n",
        )

    monkeypatch.setattr(sim_verify, "boot_test_file", fake_boot_file)

    res = compiler.simulate_in_qemu(tmp_path, "esp32dev", "ESP32")
    assert res["ok"] is True
    assert res["status"] == "passed"
    assert seen == {
        "chip_family": "ESP32",
        "flash_size": 4 * 1024 * 1024,
        "flash_name": "qemu_flash.bin",
    }

    # Verify Guru Meditation / Backtrace / invalid header all fail in _judge_boot
    for bad in ("Guru Meditation Error: Core 0", "Backtrace: 0x40081", "invalid header: 0xffffffff"):
        verdict = sim_verify._judge_boot(bad, "ESP32")
        assert verdict.status == "failed"


def test_sim_verify_fallback_without_qemu(monkeypatch, tmp_path):
    # Copy existing valid artifacts into tmp_path and simulate QEMU absent.
    sample_bin = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.bin"
    sample_parts = compiler.OUTPUT_DIR / "827f7c57e04c4ca0afe7a3719fc51eae.partitions.bin"
    if not (sample_bin.is_file() and sample_parts.is_file()):
        pytest.skip("sample compiled artifacts not present")

    (tmp_path / "app.bin").write_bytes(sample_bin.read_bytes())
    (tmp_path / "parts.bin").write_bytes(sample_parts.read_bytes())

    monkeypatch.setattr(sim_verify, "find_qemu", lambda chip: None)
    monkeypatch.setattr(
        sim_verify,
        "run_static_check",
        lambda pdir, env: sim_verify.CheckResult("PlatformIO static check", "passed", "0 errors", []),
    )

    report = sim_verify.verify_build(
        project_dir=tmp_path,
        env_name="esp32dev",
        chip_family="ESP32",
        output_dir=tmp_path,
        artifacts={"app": "app.bin", "partitions": "parts.bin"},
        run_boot=True,
        ota_capable=False,
        max_app_bytes=ai_validator.PARTITION_APP_LIMITS["huge_app.csv"],
    )
    assert report["ok"] is True
    assert report["status"] == "skipped"
    assert "fallback verified" in report["summary"]
    assert len(report["checks"]) == 4


def test_call_ai_reviewer_over_http_and_blocks_redirects():
    import http.server
    import threading

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if self.path.startswith("/redir"):
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest")
                self.end_headers()
                return
            payload = {
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"approved": true, "summary": "HTTP mock ok", "issues": []}\n```'
                        }
                    }
                ]
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        creds = ai_validator.extract_ai_credentials(
            {
                "X-AI-Provider": "openai-compatible",
                "X-AI-Base-Url": f"http://127.0.0.1:{port}/v1",
                "X-AI-Api-Key": "local-test-token",
                "X-AI-Model": "gpt-4o-mini",
            }
        )
        assert creds is not None
        verdict = ai_validator.call_ai_reviewer(
            creds=creds,
            board={"board_id": "esp32dev", "chip_family": "ESP32", "flash_size_mb": 4},
            feature_ids=["relay"],
            partition={"file": "huge_app.csv", "ota_capable": False},
            merged_config={"relay_pin": 26},
            user_config_source="#define RELAY_PIN 26\n",
            platformio_ini="[env:esp32dev]\n",
            custom_rule_prompt="Check relay pin",
        )
        assert verdict == {"approved": True, "summary": "HTTP mock ok", "issues": []}

        redir_creds = ai_validator.AiCredentials(
            provider="openai-compatible",
            base_url=f"http://127.0.0.1:{port}/redir",
            api_key="local-test-token",
            model="gpt-4o-mini",
        )
        with pytest.raises(ValueError, match="redirect"):
            ai_validator.call_ai_reviewer(
                creds=redir_creds,
                board={"board_id": "esp32dev", "chip_family": "ESP32", "flash_size_mb": 4},
                feature_ids=[],
                partition={"file": "huge_app.csv", "ota_capable": False},
                merged_config={},
                user_config_source="#pragma once\n",
                platformio_ini="[env:esp32dev]\n",
            )
    finally:
        server.shutdown()
        server.server_close()
