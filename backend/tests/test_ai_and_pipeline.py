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
    esp32_board = catalog["boards"]["esp32dev"]
    all_features = [
        f["id"]
        for f in catalog["features"]
        if ai_validator.check_feature_compatibility(esp32_board, f) is None
    ]
    shared_config = {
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
    }

    # 1) All non-OTA catalog features combined fit under huge_app.csv (3 MiB single slot).
    non_ota = [fid for fid in all_features if fid != "ota"]
    non_ota_cfg = {k: v for k, v in shared_config.items() if not k.startswith("ota_")}
    req_huge = compiler.BuildRequest(
        board_id="esp32dev",
        features=non_ota,
        config=non_ota_cfg,
    )
    resolved_huge = compiler.resolve_request(req_huge, catalog)
    assert resolved_huge.partition["file"] == "huge_app.csv"
    errs_huge, logs_huge = ai_validator.run_deterministic_rules(
        resolved_huge.board,
        resolved_huge.feature_ids,
        resolved_huge.partition,
        resolved_huge.merged_config,
        catalog,
        compiler.render_user_config(resolved_huge),
    )
    assert errs_huge == [], errs_huge
    assert any("C++ syntax check passed" in ln or "C++ preprocessor" in ln for ln in logs_huge)

    # 2) Smart Home Relay + Web Portal + OTA fits min_spiffs.csv (1.96 MB per OTA slot).
    req_ota = compiler.BuildRequest(
        board_id="esp32dev",
        features=["wifi", "relay", "web_portal", "ota", "mqtt"],
        config={
            "wifi_ssid": "LabNet",
            "wifi_pass": "supersecret",
            "relay_pin": 26,
            "ota_hostname": "esp32-lab",
            "ota_password": "otasecret",
            "mqtt_broker": "192.168.1.10",
            "mqtt_topic": "lab/esp32/telemetry",
        },
    )
    resolved_ota = compiler.resolve_request(req_ota, catalog)
    assert resolved_ota.partition["file"] == "min_spiffs.csv"
    errs_ota, _ = ai_validator.run_deterministic_rules(
        resolved_ota.board,
        resolved_ota.feature_ids,
        resolved_ota.partition,
        resolved_ota.merged_config,
        catalog,
        compiler.render_user_config(resolved_ota),
    )
    assert errs_ota == [], errs_ota

    # 3) Overloading dual-slot min_spiffs.csv with all heavy modules is flagged pre-compile.
    req_over = compiler.BuildRequest(
        board_id="esp32dev",
        features=all_features,
        config=shared_config,
    )
    resolved_over = compiler.resolve_request(req_over, catalog)
    over_errs, _ = ai_validator.check_partition_limits(
        resolved_over.board, resolved_over.feature_ids, resolved_over.partition
    )
    assert any("min_spiffs.csv" in e for e in over_errs)

    # 4) Bad C++ syntax fails check_cpp_syntax.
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


def test_m5_and_iot_boards_and_presets_catalog():
    catalog = compiler.load_catalog()
    expected_boards = (
        "m5stack-stickc-plus2",
        "m5stack-cardputer",
        "m5stack-core2",
        "lilygo-t-display-s3",
        "seeed_xiao_esp32s3",
    )
    for bid in expected_boards:
        assert bid in catalog["boards"], f"missing board {bid}"
        board = catalog["boards"][bid]
        assert board["buildable"] is True
        assert "built_in_pins" in board
        assert board["safe_gpio"]

    presets = {p["name"]: p for p in catalog.get("presets", [])}
    for pname in (
        "M5StickC IR + Wi-Fi Multi-Tool",
        "Smart Home Relay + Web Portal + OTA",
        "ESP-NOW / LoRa Mesh Sensor Node",
        "BLE + Wi-Fi Diagnostic Scanner",
    ):
        assert pname in presets, f"missing preset {pname}"

    # Verify presets resolve cleanly with required credentials where Wi-Fi/OTA applies
    for preset in catalog["presets"]:
        cfg = dict(preset.get("default_config", {}))
        fids = list(preset["features"])
        if "wifi" in fids:
            cfg.setdefault("wifi_ssid", "LabNet")
            cfg.setdefault("wifi_pass", "secretpass1")
        if "ota" in fids:
            cfg.setdefault("ota_hostname", "esp-ota-node")
            cfg.setdefault("ota_password", "otasecret1")
        req = compiler.BuildRequest(
            board_id=preset["board_id"],
            features=fids,
            config=cfg,
        )
        resolved = compiler.resolve_request(req, catalog)
        ini = compiler.render_platformio_ini(resolved, catalog)
        uc = compiler.render_user_config(resolved)
        errs, _ = ai_validator.check_cpp_syntax(resolved.feature_ids, catalog, uc)
        assert not errs, f"syntax check failed for preset {preset['name']}: {errs}"
        assert f"board = {preset['board_id']}" in ini


def test_new_features_rules_defaults_and_secret_redaction():
    catalog = compiler.load_catalog()

    # M5StickC Plus2 + ir_remote auto-defaults IR_TX_PIN to built-in GPIO19
    req_ir = compiler.BuildRequest(
        board_id="m5stack-stickc-plus2",
        features=["m5_unified", "ir_remote"],
        config={},
    )
    res_ir = compiler.resolve_request(req_ir, catalog)
    uc_ir = compiler.render_user_config(res_ir)
    assert "#define IR_TX_PIN 19" in uc_ir
    ini_ir = compiler.render_platformio_ini(res_ir, catalog)
    assert "m5stack/M5Unified" in ini_ir
    assert "crankyoldgit/IRremoteESP8266" in ini_ir

    # LoRa (SX1276 + SX1262) & ESP-NOW Mesh & Web Portal
    req_mesh = compiler.BuildRequest(
        board_id="seeed_xiao_esp32s3",
        features=["espnow_mesh", "lora_radio", "web_portal", "net_scanner"],
        config={
            "lora_chip": "sx1276",
            "lora_freq_mhz": 868.1,
            "lora_cs_pin": 44,
            "lora_dio1_pin": 4,
            "lora_rst_pin": 2,
            "web_portal_ap_ssid": "MeshPortal",
            "web_portal_ap_pass": "portalSecret99",
        },
    )
    res_mesh = compiler.resolve_request(req_mesh, catalog)
    uc_mesh = compiler.render_user_config(res_mesh)
    assert "#define LORA_CHIP_SX1276 1" in uc_mesh
    assert "#define LORA_FREQ_MHZ 868.100f" in uc_mesh
    ini_mesh = compiler.render_platformio_ini(res_mesh, catalog)
    assert "jgromes/RadioLib" in ini_mesh
    assert "esp32async/ESPAsyncWebServer" in ini_mesh

    redacted = ai_validator._redact_config_dict(res_mesh.merged_config)
    assert redacted["web_portal_ap_pass"] == "<REDACTED>"
    assert "portalSecret99" not in ai_validator._redact_user_config(uc_mesh)

    # Check partition limits pass for both presets
    perr1, _ = ai_validator.check_partition_limits(
        res_ir.board,
        ["m5_unified", "ir_remote", "wifi", "net_scanner"],
        compiler.resolve_partition(["m5_unified", "ir_remote", "wifi", "net_scanner"], catalog),
    )
    assert not perr1
    perr2, _ = ai_validator.check_partition_limits(
        catalog["boards"]["esp32dev"],
        ["relay", "web_portal", "ota", "wifi"],
        compiler.resolve_partition(["relay", "web_portal", "ota", "wifi"], catalog),
    )
    assert not perr2


def test_full_image_and_source_zip_endpoints(tmp_path, monkeypatch):
    import io
    import zipfile
    from fastapi.testclient import TestClient

    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)
    job_id = "abcdef0123456789abcdef0123456789"
    (tmp_path / f"{job_id}.bin").write_bytes(b"APP_BIN")
    (tmp_path / f"{job_id}.full.bin").write_bytes(b"\xff" * 4096)

    zip_path = tmp_path / f"{job_id}.zip"
    proj_fake = tmp_path / "proj"
    (proj_fake / "src" / "modules").mkdir(parents=True)
    (proj_fake / "platformio.ini").write_text("[env:m5stack-stickc-plus2]\n", encoding="utf-8")
    (proj_fake / "src" / "main.cpp").write_text("// main\n", encoding="utf-8")
    (proj_fake / "src" / "user_config.h").write_text("#define IR_TX_PIN 19\n", encoding="utf-8")
    (proj_fake / "src" / "modules" / "device_state.h").write_text("#pragma once\n", encoding="utf-8")
    (proj_fake / "src" / "modules" / "ir_remote_mod.h").write_text("// selected\n", encoding="utf-8")
    (proj_fake / "src" / "modules" / "relay_mod.h").write_text("// unselected\n", encoding="utf-8")

    catalog = compiler.load_catalog()
    written = compiler._create_source_zip(proj_fake, ["ir_remote"], catalog, zip_path)
    assert set(written) == {
        "platformio.ini",
        "src/main.cpp",
        "src/user_config.h",
        "src/modules/device_state.h",
        "src/modules/ir_remote_mod.h",
    }
    assert "src/modules/relay_mod.h" not in written

    client = TestClient(compiler.app)
    r_bin = client.get(f"/api/bin/{job_id}.bin")
    assert r_bin.status_code == 200
    assert r_bin.content == b"APP_BIN"

    r_full = client.get(f"/api/full-image/{job_id}.bin")
    assert r_full.status_code == 200
    assert len(r_full.content) == 4096

    r_zip = client.get(f"/api/source-zip/{job_id}.zip")
    assert r_zip.status_code == 200
    assert r_zip.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        assert set(zf.namelist()) == {
            "platformio.ini",
            "src/main.cpp",
            "src/user_config.h",
            "src/modules/device_state.h",
            "src/modules/ir_remote_mod.h",
        }

    # Traversal and invalid job id must be rejected with 404
    assert client.get("/api/full-image/not-hex.bin").status_code == 404
    assert client.get("/api/source-zip/..%2F..%2Fsecret.zip").status_code == 404


def test_cdc_on_boot_qemu_judgement():
    clean_rom = (
        "ESP-ROM:esp32s3-20210327\n"
        "rst:0x1 (POWERON),boot:0x4 (SPI_FLASH_BOOT)\n"
        "entry 0x403c889c\n"
    )
    res_ok = sim_verify._judge_boot(clean_rom, "ESP32-S3", cdc_on_boot=True)
    assert res_ok.status == "skipped"
    assert "USB-CDC" in res_ok.summary

    loop_rom = clean_rom + "\nrst:0xc (SW_CPU_RESET),boot:0x4 (SPI_FLASH_BOOT)\n"
    res_fail = sim_verify._judge_boot(loop_rom, "ESP32-S3", cdc_on_boot=True)
    assert res_fail.status == "failed"


def test_catalog_438_plus_boards_seeed_xiao_and_dynamic_reload(tmp_path, monkeypatch):
    catalog = compiler.load_catalog()
    assert len(catalog["boards"]) >= 438

    expected_xiao = (
        ("seeed_xiao_esp32c3", "XIAO_ESP32C3", "ESP32-C3"),
        ("xiao_esp32c5", "XIAO_ESP32C5", "ESP32-C5"),
        ("seeed_xiao_esp32c6", "XIAO_ESP32C6", "ESP32-C6"),
        ("seeed_xiao_esp32s3", "XIAO_ESP32S3", "ESP32-S3"),
        ("xiao_esp32s3_plus", "XIAO_ESP32S3_PLUS", "ESP32-S3"),
    )
    for key, tag, family in expected_xiao:
        assert key in catalog["boards"], f"missing Seeed XIAO board {key}"
        b = catalog["boards"][key]
        assert b["vendor"] == "Seeed Studio"
        assert b["chip_family"] == family
        assert tag in b["name"]
        assert "seeed" in b["vendor"].lower() or "seeed" in b["name"].lower()
        assert "xiao" in b["name"].lower() or "xiao" in b["board_id"].lower()

    # Arduino variant builds for boards.txt-derived XIAO targets render cleanly
    for bid, expected_env, expected_pio, expected_var in (
        ("XIAO_ESP32C5", "xiao_esp32c5", "esp32-c5-devkitc-1", "XIAO_ESP32C5"),
        ("XIAO_ESP32S3_PLUS", "xiao_esp32s3_plus", "seeed_xiao_esp32s3", "XIAO_ESP32S3_Plus"),
    ):
        req = compiler.BuildRequest(board_id=bid, features=["relay"], config={"relay_pin": 4})
        resolved = compiler.resolve_request(req, catalog)
        ini = compiler.render_platformio_ini(resolved, catalog)
        assert f"[env:{expected_env}]" in ini
        assert f"board = {expected_pio}" in ini
        assert f"board_build.variant = {expected_var}" in ini

    # Verify load_catalog() dynamically reloads on file change
    cat_copy = json.loads(json.dumps(catalog))
    tmp_cat = tmp_path / "features_catalog.json"
    tmp_cat.write_text(json.dumps(cat_copy), encoding="utf-8")
    monkeypatch.setattr(compiler, "CATALOG_PATH", tmp_cat)
    monkeypatch.setattr(compiler, "_CATALOG_CACHE", None)

    loaded1 = compiler.load_catalog()
    assert "dynamic_test_board" not in loaded1["boards"]

    cat_copy["boards"]["dynamic_test_board"] = dict(cat_copy["boards"]["esp32dev"])
    cat_copy["boards"]["dynamic_test_board"]["board_id"] = "dynamic_test_board"
    tmp_cat.write_text(json.dumps(cat_copy), encoding="utf-8")

    resp = compiler.get_catalog()
    assert resp.headers.get("cache-control") == "no-store"
    reloaded = json.loads(resp.body)
    assert "dynamic_test_board" in reloaded["boards"]


def test_structured_missing_fields_error_and_stage2_banner_payload():
    from fastapi.testclient import TestClient

    client = TestClient(compiler.app)
    res = client.post(
        "/api/build",
        json={
            "board_id": "seeed_xiao_esp32s3",
            "features": ["wifi", "mqtt"],
            "config": {"wifi_ssid": "", "mqtt_broker": ""},
        },
    )
    assert res.status_code == 400
    body = res.json()
    assert body["missing_fields"] == ["wifi_ssid", "wifi_pass", "mqtt_broker"]
    assert body["detail"] == "Missing required config fields: wifi_ssid, wifi_pass, mqtt_broker"

    # Streaming Stage 2 must also emit error event with exact missing_fields.
    s_res = client.post(
        "/api/ai-discover-and-merge?stream=1",
        json={
            "board_id": "seeed_xiao_esp32s3",
            "requested_functions": [],
            "features": ["wifi", "mqtt"],
            "config": {"wifi_ssid": "   "},
        },
    )
    assert s_res.status_code == 200
    events = [json.loads(ln) for ln in s_res.text.splitlines() if ln.strip()]
    err_ev = next((e for e in events if e.get("type") == "error"), None)
    assert err_ev is not None
    assert err_ev["missing_fields"] == ["wifi_ssid", "wifi_pass", "mqtt_broker"]
    assert "wifi_ssid" in err_ev["detail"] and "mqtt_broker" in err_ev["detail"]


def test_full_pin_collision_matrix_and_compatibility_guards():
    catalog = compiler.load_catalog()
    xiao = catalog["boards"]["seeed_xiao_esp32s3"]

    # Shared I2C (OLED, BME280, MPU6050, PN532) on XIAO default I2C 5/6 passes cleanly
    errs_ok, _ = compiler.check_pin_conflicts(
        xiao,
        ["oled", "bme280", "mpu6050"],
        {
            "oled_sda": 5,
            "oled_scl": 6,
            "bme_sda": 5,
            "bme_scl": 6,
            "mpu_sda": 5,
            "mpu_scl": 6,
            "pn532_sda": 5,
            "pn532_scl": 6,
            "tft_cs_pin": 1,
            "sd_cs_pin": 2,
            "lora_cs_pin": 4,
            "cc1101_cs": 21,
            "i2s_bclk": 7,
            "i2s_lrc": 8,
            "i2s_dout": 9,
        },
    )
    assert errs_ok == []

    # Duplicate SPI CS (tft_cs_pin vs lora_cs_pin on GPIO 44) & i2s_bclk vs cc1101_cs must fail
    errs_bad, _ = compiler.check_pin_conflicts(
        xiao,
        ["tft", "lora_radio"],
        {
            "tft_cs_pin": 44,
            "lora_cs_pin": 44,
            "i2s_bclk": 7,
            "cc1101_cs": 7,
        },
    )
    assert any("SPI Chip-Select" in e and "44" in e for e in errs_bad)
    assert any("GPIO7" in e and "cc1101_cs" in e and "i2s_bclk" in e for e in errs_bad)

    # Vendor guard: m5_unified blocked on non-M5Stack board, allowed on M5Stack Cardputer
    with pytest.raises(HTTPException) as m5_exc:
        compiler.resolve_request(
            compiler.BuildRequest(board_id="seeed_xiao_esp32s3", features=["m5_unified"], config={}),
            catalog,
        )
    assert m5_exc.value.status_code == 400
    assert "M5Stack" in str(m5_exc.value.detail)

    assert compiler.resolve_request(
        compiler.BuildRequest(board_id="m5stack-cardputer", features=["m5_unified"], config={}),
        catalog,
    )

    # Chip guard: usb_hid allowed on native-USB ESP32-S3, rejected on classic ESP32
    assert compiler.resolve_request(
        compiler.BuildRequest(board_id="seeed_xiao_esp32s3", features=["usb_hid"], config={}),
        catalog,
    )
    with pytest.raises(HTTPException) as hid_exc:
        compiler.resolve_request(
            compiler.BuildRequest(board_id="esp32dev", features=["usb_hid"], config={}),
            catalog,
        )
    assert hid_exc.value.status_code == 400
    assert "ESP32-S2" in str(hid_exc.value.detail)


def test_xiao_esp32s3_multimodule_empty_placeholders_stage2_merge(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)

    captured = {}

    def fake_compile(resolved, catalog, *, custom_header_source=None, forged_modules=None, on_progress=None):
        captured["resolved"] = resolved
        job_id = "11223344556677889900aabbccddeeff"
        (tmp_path / f"{job_id}.bin").write_bytes(b"APP")
        (tmp_path / f"{job_id}.full.bin").write_bytes(b"\xff" * 4096)
        (tmp_path / f"{job_id}.zip").write_bytes(b"PK\x03\x04zip")
        (tmp_path / f"{job_id}.json").write_text("{}", encoding="utf-8")
        if on_progress:
            on_progress(
                "compiled",
                {"job_id": job_id, "size_bytes": 412345, "partition": resolved.partition["file"]},
            )
        sim = {
            "ok": True,
            "status": "skipped",
            "summary": "ELF static verified (USB-CDC target)",
            "machine": "esp32s3",
            "size_bytes": 412345,
            "uart": "",
            "log": ["[passed] Image integrity verified"],
            "checks": [],
        }
        return job_id, sim

    monkeypatch.setattr(compiler, "compile_firmware", fake_compile)

    # All 24 XIAO_ESP32S3-compatible modules fitting inside 11 safe GPIOs
    # (excluding m5_unified=M5Stack-only and ultrasonic=needs 2 extra pins over the 11-pin XIAO budget)
    xiao_features = [
        "wifi",
        "ble_beacon",
        "esp_now",
        "captive_portal",
        "mqtt",
        "http_webhook",
        "websocket",
        "dht22",
        "bme280",
        "mpu6050",
        "relay",
        "servo",
        "neopixel",
        "oled",
        "tft",
        "deep_sleep",
        "sd_logger",
        "net_scanner",
        "ir_remote",
        "espnow_mesh",
        "lora_radio",
        "web_portal",
        "usb_hid",
    ]
    # Simulate empty placeholder values and shared I2C pins sent from UI/stress harness
    payload = {
        "board_id": "seeed_xiao_esp32s3",
        "requested_functions": [],
        "features": xiao_features,
        "config": {
            "wifi_ssid": "XiaoLab",
            "wifi_pass": "supersecret99",
            "mqtt_broker": "192.168.1.25",
            "mqtt_topic": "",
            "webhook_url": "https://example.com/telemetry",
            "ws_host": "192.168.1.25",
            "ws_port": "",
            "portal_ssid": "",
            "portal_password": "",
            "lora_band": "",
            "lora_cs_pin": "",
            "sd_cs_pin": "",
            "tft_cs_pin": "",
            "web_portal_ap_ssid": "",
            "oled_sda": 5,
            "oled_scl": 6,
            "bme_sda": 5,
            "bme_scl": 6,
            "mpu_sda": 5,
            "mpu_scl": 6,
        },
    }

    client = TestClient(compiler.app)
    res = client.post("/api/ai-discover-and-merge", json=payload)
    assert res.status_code == 201, res.text
    body = res.json()
    assert [s["id"] for s in body["stages"]] == ["discover", "merge", "compile", "boot", "flash"]
    assert body["stages"][1]["status"] == "success"

    merged_cfg = captured["resolved"].merged_config
    # Explicit catalog defaults were cleanly backfilled
    assert merged_cfg["portal_ssid"] == "ESP-Studio-Portal"
    assert merged_cfg["ws_port"] == 80
    assert merged_cfg["lora_freq_mhz"] == 915.0
    assert merged_cfg["mqtt_topic"] == "esp/studio/telemetry"
    # Shared I2C stayed on 5/6
    assert merged_cfg["oled_sda"] == merged_cfg["bme_sda"] == merged_cfg["mpu_sda"] == 5
    assert merged_cfg["oled_scl"] == merged_cfg["bme_scl"] == merged_cfg["mpu_scl"] == 6
    # All 3 SPI CS lines received distinct pins (41 onboard LoRa CS + 2 unused safe_gpio)
    cs_pins = [merged_cfg["tft_cs_pin"], merged_cfg["sd_cs_pin"], merged_cfg["lora_cs_pin"]]
    assert len(set(cs_pins)) == 3
    xiao = compiler.load_catalog()["boards"]["seeed_xiao_esp32s3"]
    assert merged_cfg["lora_cs_pin"] == 41
    assert all(p in xiao["safe_gpio"] or p == 41 for p in cs_pins)
    pin_vals = {v for k, v in merged_cfg.items() if compiler.is_pin_config_key(k)}
    assert 43 not in pin_vals and 44 not in pin_vals
    errs, _ = compiler.check_pin_conflicts(xiao, xiao_features, merged_cfg)
    assert errs == []


def test_wifi_pass_quotes_backslash_uart0_exclusion_and_dry_run(monkeypatch):
    from fastapi.testclient import TestClient

    def fail_if_compiled(*_args, **_kwargs):
        raise AssertionError("compile_firmware must not run when dry_run=True")

    monkeypatch.setattr(compiler, "compile_firmware", fail_if_compiled)
    client = TestClient(compiler.app)

    special_pass = r'P@ss"word\123'
    for endpoint in ("/api/build", "/api/ai-validate-and-build"):
        res = client.post(
            endpoint,
            json={
                "board_id": "seeed_xiao_esp32s3",
                "features": ["wifi", "ota", "lora_radio", "oled", "bme280", "relay"],
                "config": {
                    "wifi_ssid": "LabNet",
                    "wifi_pass": special_pass,
                    "ota_hostname": "xiao-node",
                    "ota_password": special_pass,
                    "lora_cs_pin": "",
                },
                "dry_run": True,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "dry_run_ok"
        cfg = body["resolved_config"]
        assert cfg["lora_cs_pin"] == 41
        assert cfg["oled_sda"] == cfg["bme_sda"] == 5
        assert cfg["oled_scl"] == cfg["bme_scl"] == 6
        pin_vals = {v for k, v in cfg.items() if compiler.is_pin_config_key(k)}
        assert 43 not in pin_vals and 44 not in pin_vals
        assert '#define WIFI_PASS "P@ss\\"word\\\\123"' in body["user_config_h"]
        assert '#define OTA_PASSWORD "P@ss\\"word\\\\123"' in body["user_config_h"]

    # Explicit UART0 pin (44) remains valid when passed directly, and Cardputer keeps built-in ir_tx=44.
    explicit_res = client.post(
        "/api/build",
        json={
            "board_id": "seeed_xiao_esp32s3",
            "features": ["lora_radio"],
            "config": {"lora_cs_pin": 44},
            "dry_run": True,
        },
    )
    assert explicit_res.status_code == 200, explicit_res.text
    assert explicit_res.json()["resolved_config"]["lora_cs_pin"] == 44

    cardputer_res = client.post(
        "/api/build",
        json={
            "board_id": "m5stack-cardputer",
            "features": ["ir_remote", "relay"],
            "config": {},
            "dry_run": True,
        },
    )
    assert cardputer_res.status_code == 200, cardputer_res.text
    card_cfg = cardputer_res.json()["resolved_config"]
    assert card_cfg["ir_tx_pin"] == 44
    assert card_cfg["relay_pin"] not in (43, 44)


