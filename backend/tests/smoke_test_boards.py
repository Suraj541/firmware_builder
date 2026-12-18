#!/usr/bin/env python3
"""Standalone 1-command multi-board dry-run smoke test for ESP Firmware Studio.

Usage:
    python backend/tests/smoke_test_boards.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import ai_validator  # noqa: E402
import compiler  # noqa: E402

SPECIAL_WIFI_PASS = r'P@ss"word\123'
EXPECTED_ESCAPED_PASS_DEFINE = '#define WIFI_PASS "P@ss\\"word\\\\123"'


def _assert_no_compile(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("compile_firmware must never run during dry_run requests")


def _check_catalog_rules(catalog: Dict[str, Any]) -> None:
    by_id = {f["id"]: f for f in catalog["features"]}
    assert by_id["m5_unified"].get("allowed_vendors") == ["M5Stack"]
    assert by_id["usb_hid"].get("allowed_chips") == [
        "ESP32-S2",
        "ESP32-S3",
        "ESP32-C3",
        "ESP32-P4",
    ]
    xiao = catalog["boards"]["seeed_xiao_esp32s3"]
    assert xiao.get("built_in_pins", {}).get("lora_cs") == 41
    assert xiao.get("uart0_reserved_gpio") == [43, 44]


def _run_dry_run_case(
    client: TestClient,
    catalog: Dict[str, Any],
    *,
    endpoint: str,
    board_id: str,
    features: List[str],
    config: Dict[str, Any],
    expected_partition: str,
    expected_i2c: tuple[int, int],
) -> Dict[str, Any]:
    res = client.post(
        endpoint,
        json={
            "board_id": board_id,
            "features": features,
            "config": config,
            "dry_run": True,
        },
    )
    assert res.status_code == 200, f"{endpoint} {board_id} failed: {res.status_code} {res.text}"
    body = res.json()
    assert body["status"] == "dry_run_ok"
    assert body["board_id"] == board_id
    assert body["partition"] == expected_partition

    resolved_cfg = body["resolved_config"]
    user_cfg_h = body["user_config_h"]
    pio_ini = body["platformio_ini"]

    assert f"board = {catalog['boards'][board_id].get('pio_board') or board_id}" in pio_ini
    assert EXPECTED_ESCAPED_PASS_DEFINE in user_cfg_h, user_cfg_h

    # Verify shared I2C lines match board.default_i2c across OLED, BME280, and MPU6050.
    sda, scl = expected_i2c
    for prefix in ("oled", "bme", "mpu"):
        assert resolved_cfg[f"{prefix}_sda"] == sda, resolved_cfg
        assert resolved_cfg[f"{prefix}_scl"] == scl, resolved_cfg

    # Verify zero pin collisions and valid C++ syntax on rendered user_config.h.
    board = catalog["boards"][board_id]
    pin_errs, _ = ai_validator.check_pin_conflicts(board, body["features"], resolved_cfg)
    assert pin_errs == [], f"{board_id} pin collisions: {pin_errs}"

    cpp_errs, _ = ai_validator.check_cpp_syntax(body["features"], catalog, user_cfg_h)
    assert cpp_errs == [], f"{board_id} C++ syntax errors: {cpp_errs}"
    return body


def main() -> int:
    catalog = compiler.load_catalog()
    _check_catalog_rules(catalog)

    orig_compile = compiler.compile_firmware
    compiler.compile_firmware = _assert_no_compile
    try:
        client = TestClient(compiler.app)

        cases = [
            {
                "name": "esp32dev (classic ESP32 + OTA + shared I2C + SPI CS)",
                "board_id": "esp32dev",
                "features": [
                    "wifi",
                    "mqtt",
                    "ota",
                    "dht22",
                    "relay",
                    "oled",
                    "bme280",
                    "mpu6050",
                    "lora_radio",
                    "sd_logger",
                ],
                "config": {
                    "wifi_ssid": "Studio-Lab",
                    "wifi_pass": SPECIAL_WIFI_PASS,
                    "mqtt_broker": "192.168.1.10",
                    "mqtt_topic": "",
                    "ota_hostname": "",
                    "ota_password": SPECIAL_WIFI_PASS,
                    "dht_pin": "",
                    "relay_pin": "",
                    "oled_sda": "",
                    "oled_scl": "",
                    "bme_sda": "",
                    "bme_scl": "",
                    "mpu_sda": "",
                    "mpu_scl": "",
                    "lora_band": "",
                    "lora_cs_pin": "",
                    "sd_cs_pin": "",
                },
                "expected_partition": "min_spiffs.csv",
                "expected_i2c": (21, 22),
            },
            {
                "name": "m5stack-stickc-plus2 (M5Unified + built-in IR19 + shared I2C)",
                "board_id": "m5stack-stickc-plus2",
                "features": [
                    "m5_unified",
                    "ir_remote",
                    "wifi",
                    "net_scanner",
                    "oled",
                    "bme280",
                    "mpu6050",
                    "relay",
                ],
                "config": {
                    "wifi_ssid": "M5-Lab",
                    "wifi_pass": SPECIAL_WIFI_PASS,
                    "m5_refresh_ms": "",
                    "ir_tx_pin": "",
                    "net_scan_interval_ms": "",
                    "oled_sda": "",
                    "oled_scl": "",
                    "bme_sda": "",
                    "bme_scl": "",
                    "mpu_sda": "",
                    "mpu_scl": "",
                    "relay_pin": "",
                },
                "expected_partition": "huge_app.csv",
                "expected_i2c": (32, 33),
            },
            {
                "name": "seeed_xiao_esp32s3 (USB HID + LoRa CS 41 + UART0 43/44 excluded)",
                "board_id": "seeed_xiao_esp32s3",
                "features": [
                    "wifi",
                    "usb_hid",
                    "espnow_mesh",
                    "lora_radio",
                    "oled",
                    "bme280",
                    "mpu6050",
                    "tft",
                    "sd_logger",
                    "relay",
                    "dht22",
                ],
                "config": {
                    "wifi_ssid": "XiaoNet",
                    "wifi_pass": SPECIAL_WIFI_PASS,
                    "usb_hid_mode": "",
                    "lora_band": "",
                    "lora_cs_pin": "",
                    "sd_cs_pin": "",
                    "tft_cs_pin": "",
                    "tft_dc_pin": "",
                    "relay_pin": "",
                    "dht_pin": "",
                    "oled_sda": "",
                    "oled_scl": "",
                    "bme_sda": "",
                    "bme_scl": "",
                    "mpu_sda": "",
                    "mpu_scl": "",
                },
                "expected_partition": "huge_app.csv",
                "expected_i2c": (5, 6),
            },
        ]

        for case in cases:
            for endpoint in ("/api/build", "/api/ai-validate-and-build"):
                body = _run_dry_run_case(
                    client,
                    catalog,
                    endpoint=endpoint,
                    board_id=case["board_id"],
                    features=case["features"],
                    config=case["config"],
                    expected_partition=case["expected_partition"],
                    expected_i2c=case["expected_i2c"],
                )
                cfg = body["resolved_config"]
                if case["board_id"] == "esp32dev":
                    assert cfg["lora_cs_pin"] != cfg["sd_cs_pin"]
                    assert '#define OTA_PASSWORD "P@ss\\"word\\\\123"' in body["user_config_h"]
                elif case["board_id"] == "m5stack-stickc-plus2":
                    assert cfg["ir_tx_pin"] == 19
                    assert cfg["relay_pin"] != 19
                elif case["board_id"] == "seeed_xiao_esp32s3":
                    assert cfg["lora_cs_pin"] == 41
                    cs_pins = [cfg["tft_cs_pin"], cfg["sd_cs_pin"], cfg["lora_cs_pin"]]
                    assert len(set(cs_pins)) == 3
                    auto_pin_vals = [
                        v for k, v in cfg.items() if compiler.is_pin_config_key(k)
                    ]
                    assert 43 not in auto_pin_vals and 44 not in auto_pin_vals, auto_pin_vals
            print(f"[PASS] {case['name']} (/api/build + /api/ai-validate-and-build dry_run)")

        # Explicit GPIO 44 override remains valid for backward compatibility.
        explicit_44 = client.post(
            "/api/build",
            json={
                "board_id": "seeed_xiao_esp32s3",
                "features": ["lora_radio"],
                "config": {"lora_cs_pin": 44},
                "dry_run": True,
            },
        )
        assert explicit_44.status_code == 200, explicit_44.text
        assert explicit_44.json()["resolved_config"]["lora_cs_pin"] == 44

        # Negative compatibility & pin collision checks.
        bad_m5 = client.post(
            "/api/build",
            json={"board_id": "seeed_xiao_esp32s3", "features": ["m5_unified"], "dry_run": True},
        )
        assert bad_m5.status_code == 400
        bad_hid = client.post(
            "/api/build",
            json={"board_id": "esp32dev", "features": ["usb_hid"], "dry_run": True},
        )
        assert bad_hid.status_code == 400
        bad_cs = client.post(
            "/api/build",
            json={
                "board_id": "seeed_xiao_esp32s3",
                "features": ["tft", "lora_radio"],
                "config": {"tft_cs_pin": 44, "lora_cs_pin": 44},
                "dry_run": True,
            },
        )
        assert bad_cs.status_code == 400
        print("[PASS] Board compatibility, explicit UART0 override, and negative collision guards")
    finally:
        compiler.compile_firmware = orig_compile

    print("ALL 3 REPRESENTATIVE BOARDS PASSED SMOKE VALIDATION")
    return 0


if __name__ == "__main__":
    sys.exit(main())
