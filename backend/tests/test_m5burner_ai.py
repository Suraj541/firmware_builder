"""Tests for backend/m5burner_ai.py, GET /api/m5burner/search, and POST /api/ai-discover-and-merge."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compiler  # noqa: E402
import m5burner_ai  # noqa: E402


def test_m5burner_search_filters_board_and_ranks_downloads_likes(monkeypatch):
    sample = [
        {
            "fid": "low1",
            "name": "LowStickC IR",
            "description": "IR blaster remote",
            "category": "stickc",
            "tags": ["ir"],
            "author": "alice",
            "github": "https://github.com/alice/ir",
            "download": 500,
            "likes": 12,
            "versions": [{"version": "1.0", "file": "should_never_leak.bin"}],
        },
        {
            "fid": "top1",
            "name": "Bruce IR Suite",
            "description": "IR remote TV-B-Gone and Wi-Fi scanner",
            "category": "stickc",
            "tags": ["ir", "wifi"],
            "author": "BruceDevices",
            "github": "https://github.com/BruceDevices/firmware",
            "download": 150000,
            "likes": 4200,
            "versions": [{"version": "1.9", "file": "secret_bin_path.bin"}],
        },
        {
            "fid": "otherboard",
            "name": "CoreS3 IR",
            "description": "IR tool",
            "category": "cores3",
            "tags": ["ir"],
            "author": "bob",
            "github": "http://insecure.example.com/bad",
            "download": 200000,
            "likes": 1,
        },
    ]
    monkeypatch.setattr(m5burner_ai, "fetch_m5burner_catalog", lambda force_refresh=False: (
        [m5burner_ai._normalize_item(x) for x in sample], "live"
    ))

    client = TestClient(compiler.app)
    res = client.get("/api/m5burner/search", params={"q": "IR remote", "board": "m5stack-stickc-plus2"})
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "live"
    # Note len(board_hits)==2 < limit 3 so board priority keeps top stickc first then higher score
    names = [item["name"] for item in body["items"]]
    assert "Bruce IR Suite" in names
    assert names[0] == "Bruce IR Suite"  # stickc board match ranks ahead of cores3
    for item in body["items"]:
        assert "file" not in item
        assert "versions" not in item
        if item["fid"] == "otherboard":
            assert item["github"] == ""  # non-github URLs stripped cleanly


def test_m5burner_offline_cache_fallback(monkeypatch):
    def _boom(*_a, **_kw):
        raise OSError("offline")

    with m5burner_ai._FEED_LOCK:
        m5burner_ai._FEED_CACHE["items"] = None
        m5burner_ai._FEED_CACHE["fetched_at"] = 0.0

    monkeypatch.setattr(m5burner_ai.urllib.request, "build_opener", lambda *_a, **_kw: SimpleNamespace(open=_boom))
    items, source = m5burner_ai.fetch_m5burner_catalog(force_refresh=True)
    assert source == "cache"
    assert len(items) >= 40
    assert all("file" not in it for it in items)


def test_custom_header_sandbox_validation():
    safe_hdr = (
        "#pragma once\n"
        "#include <Arduino.h>\n"
        '#include "device_state.h"\n'
        "namespace ai_custom_rule_mod {\n"
        "  inline void begin() {}\n"
        "  inline void loop() {}\n"
        "}\n"
    )
    assert m5burner_ai._validate_custom_header(safe_hdr) is not None

    unsafe_hdr = (
        "#pragma once\n"
        '#include "/etc/passwd"\n'
        "namespace ai_custom_rule_mod {\n"
        "  inline void begin() {}\n"
        "  inline void loop() {}\n"
        "}\n"
    )
    assert m5burner_ai._validate_custom_header(unsafe_hdr) is None


def test_ai_discover_and_merge_sync_and_stream(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(m5burner_ai, "fetch_m5burner_catalog", lambda force_refresh=False: (
        m5burner_ai._load_disk_cache(), "cache"
    ))

    def fake_compile(resolved, catalog, *, custom_header_source=None, on_progress=None):
        job_id = "0123456789abcdef0123456789abcdef"
        (tmp_path / f"{job_id}.bin").write_bytes(b"APP")
        (tmp_path / f"{job_id}.full.bin").write_bytes(b"\xff" * 4096)
        (tmp_path / f"{job_id}.zip").write_bytes(b"PK\x03\x04test")
        (tmp_path / f"{job_id}.json").write_text("{}", encoding="utf-8")
        if on_progress:
            on_progress("compiled", {"job_id": job_id, "size_bytes": 123456, "partition": resolved.partition["file"]})
        sim = {
            "ok": True,
            "status": "passed",
            "summary": "ESP32 booted in QEMU: banner and setup() completed.",
            "machine": "esp32",
            "size_bytes": 123456,
            "uart": "=== firmware_core boot ===\n=== setup complete ===\n",
            "log": ["[passed] Simulation boot test: ESP32 booted cleanly"],
            "checks": [],
            "source_preview": {
                "platformio_ini": compiler.render_platformio_ini(resolved, catalog),
                "user_config_h": compiler.render_user_config(resolved),
                "main_cpp": "// main\n",
                "modules": ["platformio.ini", "src/main.cpp", "src/user_config.h"],
            },
        }
        if on_progress:
            on_progress("simulated", sim)
        return job_id, sim

    monkeypatch.setattr(compiler, "compile_firmware", fake_compile)

    client = TestClient(compiler.app)
    payload = {
        "board_id": "m5stack-stickc-plus2",
        "requested_functions": ["IR remote, Wi-Fi AP scanner, BLE beacon, MQTT"],
        "custom_rule_prompt": "Scan Wi-Fi and advertise BLE telemetry beacons",
        "config": {"wifi_ssid": "LabNet", "wifi_pass": "secret1234", "mqtt_broker": "192.168.1.40"},
    }

    # 1) Synchronous JSON 201
    res = client.post("/api/ai-discover-and-merge", json=payload)
    assert res.status_code == 201, res.text
    data = res.json()
    assert [s["id"] for s in data["stages"]] == ["discover", "merge", "compile", "boot", "flash"]
    assert "ir_remote" in data["features"]
    assert "net_scanner" in data["features"]
    assert "ble_beacon" in data["features"]
    assert "mqtt" in data["features"]
    assert "wifi" in data["features"]
    assert data["bin_url"].endswith(".bin")
    assert data["full_image_url"].endswith(".bin")
    assert data["source_zip_url"].endswith(".zip")
    assert data["manifest_url"].endswith(".json")
    assert "=== setup complete ===" in data["uart_log"]
    assert data["references"]
    # Secrets redacted in preview
    assert "secret1234" not in data["source_preview"]["user_config_h"]

    # 2) NDJSON live stream (?stream=1)
    stream_res = client.post("/api/ai-discover-and-merge?stream=1", json=payload)
    assert stream_res.status_code == 200
    events = [json.loads(line) for line in stream_res.text.splitlines() if line.strip()]
    types = [e["type"] for e in events]
    assert "discovery" in types
    assert "synthesis" in types
    assert "uart" in types
    assert types[-1] == "complete"
