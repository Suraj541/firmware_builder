"""Tests for backend/ai_module_forge.py, self-healing compile loop, and save-custom-module."""
from __future__ import annotations

import http.client
import json
import shutil
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_module_forge  # noqa: E402
import compiler  # noqa: E402


def test_github_lookup_extracts_repo_files_and_lib_deps(monkeypatch):
    catalog = compiler.load_catalog()

    def fake_fetch(url: str, max_bytes: int):
        if "api.github.com" in url:
            return json.dumps(
                {
                    "tree": [
                        {"path": "src/core/js_interp.h"},
                        {"path": "src/core/js_interp.cpp"},
                        {"path": "platformio.ini"},
                    ]
                }
            )
        if url.endswith("platformio.ini"):
            return (
                "[env:stickc]\n"
                "lib_deps =\n"
                "    cesanta/elk@^3.0.0\n"
                "    https://malicious.example.com/payload.py\n"
            )
        return None

    monkeypatch.setattr(ai_module_forge, "_fetch_github_text", fake_fetch)

    ref, files, libs, logs = ai_module_forge.lookup_github_reference(
        "mQuickJS JavaScript interpreter from Bruce",
        "m5stack-stickc-plus2",
        catalog,
    )
    assert ref["github"].startswith("https://github.com/")
    assert "src/core/js_interp.h" in files
    assert "cesanta/elk@^3.0.0" in libs
    # Malicious non-PlatformIO URL in platformio.ini must never leak into libs
    assert not any("malicious" in l for l in libs)
    assert logs


def test_github_lookup_graceful_offline_fallback(monkeypatch):
    catalog = compiler.load_catalog()
    monkeypatch.setattr(ai_module_forge, "_fetch_github_text", lambda _u, _m: None)

    ref, files, _libs, logs = ai_module_forge.lookup_github_reference(
        "I2C/SPI/UART Bus Pirate CLI",
        "m5stack-cardputer",
        catalog,
    )
    assert ref["github"] == "https://github.com/geo-tp/ESP32-Bus-Pirate"
    assert files  # offline hint files preserved
    assert any("offline" in l.lower() for l in logs)


def test_fetch_github_text_handles_incomplete_read(monkeypatch):
    class _BrokenOpener:
        def open(self, _req, timeout=None):
            class _Resp:
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

                def read(self, _n=-1):
                    raise http.client.IncompleteRead(b'{"tree": [')

            return _Resp()

    monkeypatch.setattr(ai_module_forge.urllib.request, "build_opener", lambda *_a: _BrokenOpener())
    assert ai_module_forge._fetch_github_text(
        "https://api.github.com/repos/BruceDevices/firmware/git/trees/HEAD?recursive=1",
        4096,
    ) is None


def test_forged_module_sandbox_security():
    valid = (
        "#pragma once\n"
        "#include <Arduino.h>\n"
        '#include "device_state.h"\n'
        "#ifdef FEATURE_CUSTOM_FOO\n"
        "namespace custom_foo_mod {\n"
        "inline void init_foo() {}\n"
        "inline void tick_foo() {}\n"
        "}\n"
        "#endif\n"
    )
    assert ai_module_forge.validate_forged_header(valid, "foo") is not None

    bad_path = valid.replace('"device_state.h"', '"../secret.h"')
    assert ai_module_forge.validate_forged_header(bad_path, "foo") is None

    bad_cmd = valid.replace("init_foo() {}", 'init_foo() { system("id"); }')
    assert ai_module_forge.validate_forged_header(bad_cmd, "foo") is None

    missing_tick = valid.replace("inline void tick_foo() {}", "")
    assert ai_module_forge.validate_forged_header(missing_tick, "foo") is None


def test_self_healing_compile_retry_and_forge_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(ai_module_forge, "_fetch_github_text", lambda _u, _m: None)

    attempts = {"count": 0}

    def flaky_compile(
        resolved,
        catalog,
        *,
        custom_header_source=None,
        forged_modules=None,
        on_progress=None,
    ):
        attempts["count"] += 1
        assert forged_modules and len(forged_modules) == 1
        fm = forged_modules[0]
        if attempts["count"] < 3:
            raise compiler.BuildFailure(
                "firmware compilation failed",
                log=f"error: mock failure on attempt {attempts['count']}",
                status=400,
            )
        job_id = "fedcba9876543210fedcba9876543210"
        (tmp_path / f"{job_id}.bin").write_bytes(b"FORGED_APP")
        (tmp_path / f"{job_id}.full.bin").write_bytes(b"\xff" * 4096)
        (tmp_path / f"{job_id}.zip").write_bytes(b"PK\x03\x04zip")
        (tmp_path / f"{job_id}.json").write_text("{}", encoding="utf-8")
        if on_progress:
            on_progress(
                "compiled",
                {"job_id": job_id, "size_bytes": 456789, "partition": resolved.partition["file"]},
            )
        sim = {
            "ok": True,
            "status": "passed",
            "summary": "QEMU boot verified forged module",
            "machine": "esp32",
            "size_bytes": 456789,
            "uart": "=== firmware_core boot ===\n[custom_js_interpreter_mod] ready\n=== setup complete ===\n",
            "log": ["[passed] QEMU boot ok"],
            "checks": [{"name": "qemu_boot", "status": "passed"}],
            "source_preview": {
                "platformio_ini": compiler.render_platformio_ini(
                    resolved, catalog, extra_flags=[fm["flag"]]
                ),
                "user_config_h": compiler.render_user_config(resolved),
                "main_cpp": "// wired\n",
                "modules": [f"src/{fm['module_relpath']}"],
                "module_files": [{"path": f"src/{fm['module_relpath']}", "content": fm["code"]}],
            },
        }
        if on_progress:
            on_progress("simulated", sim)
        return job_id, sim

    monkeypatch.setattr(compiler, "compile_firmware", flaky_compile)

    client = TestClient(compiler.app)
    res = client.post(
        "/api/ai-forge-module?stream=1",
        json={
            "board_id": "m5stack-stickc-plus2",
            "requested_function": "mQuickJS JavaScript interpreter from Bruce",
            "max_retries": 3,
        },
    )
    assert res.status_code == 200, res.text
    events = [json.loads(line) for line in res.text.splitlines() if line.strip()]
    types = [e["type"] for e in events]
    assert "forge_module" in types
    assert "forge_heal" in types
    assert types[-1] == "complete"
    payload = events[-1]["payload"]
    assert payload["forged_module"]["slug"] == "js_interpreter"
    assert payload["forged_module"]["attempts"] == 3
    assert len(payload["repair_logs"]) >= 5
    assert payload["forged_module"]["github_url"] == "https://github.com/BruceDevices/firmware"
    assert any(
        mf["path"] == "src/modules/custom_js_interpreter_mod.h"
        for mf in payload["source_preview"]["module_files"]
    )


def test_save_custom_module_endpoint(monkeypatch, tmp_path):
    fake_core = tmp_path / "firmware_core"
    (fake_core / "src" / "modules").mkdir(parents=True)
    main_cpp_copy = (Path(__file__).resolve().parents[2] / "firmware_core" / "src" / "main.cpp").read_text(
        encoding="utf-8"
    )
    (fake_core / "src" / "main.cpp").write_text(main_cpp_copy, encoding="utf-8")

    fake_catalog = tmp_path / "features_catalog.json"
    shutil.copy2(compiler.CATALOG_PATH, fake_catalog)

    monkeypatch.setattr(compiler, "BASE_CORE", fake_core)
    monkeypatch.setattr(compiler, "CATALOG_PATH", fake_catalog)

    code = (
        "#pragma once\n"
        "#include <Arduino.h>\n"
        '#include "device_state.h"\n'
        "#ifdef FEATURE_CUSTOM_DEMO_CLI\n"
        "namespace custom_demo_cli_mod {\n"
        "inline void init_demo_cli() {}\n"
        "inline void tick_demo_cli() {}\n"
        "}\n"
        "#endif\n"
    )
    client = TestClient(compiler.app)
    res = client.post(
        "/api/catalog/save-custom-module",
        json={
            "slug": "demo_cli",
            "name": "Demo Serial CLI",
            "category": "System",
            "description": "Custom demo module",
            "github_url": "https://github.com/BruceDevices/firmware",
            "lib_deps": ["cesanta/elk"],
            "code": code,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["saved"] is True
    assert body["feature_id"] == "custom_demo_cli"
    assert (fake_core / "src" / "modules" / "custom_demo_cli_mod.h").is_file()

    updated_main = (fake_core / "src" / "main.cpp").read_text(encoding="utf-8")
    assert "custom_demo_cli_mod::init_demo_cli();" in updated_main
    assert "custom_demo_cli_mod::tick_demo_cli();" in updated_main

    reloaded = compiler.load_catalog()
    saved_feat = next((f for f in reloaded["features"] if f["id"] == "custom_demo_cli"), None)
    assert saved_feat is not None
    assert saved_feat["lib_deps"] == ["cesanta/elk@*"]
    assert saved_feat["source_repo"] == "https://github.com/BruceDevices/firmware"


def test_deterministic_templates_syntax_valid():
    catalog = compiler.load_catalog()
    board = catalog["boards"]["esp32dev"]
    samples = [
        "JS Interpreter (mQuickJS / Elk)",
        "Bus Pirate Protocol CLI",
        "Sub-GHz CC1101 Analyzer",
        "Native USB HID DuckyScript",
        "Wi-Fi PCAP / Probe Monitor",
        "BLE GATT Enumerator",
    ]
    for fn_text in samples:
        slug = ai_module_forge.make_module_slug(fn_text)
        tmpl = ai_module_forge._deterministic_forged_template(
            slug, fn_text, board, "https://github.com/BruceDevices/firmware"
        )
        code = tmpl["code"]
        assert ai_module_forge.validate_forged_header(code, slug) is not None
        assert code.count("{") == code.count("}")
        if slug == "js_interpreter":
            assert r'\"board\"' in code
