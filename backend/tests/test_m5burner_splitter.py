"""Unit tests for backend/m5burner_splitter.py and /api/m5burner/split-functions + merge-selected-functions."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_module_forge  # noqa: E402
import compiler  # noqa: E402
import m5burner_ai  # noqa: E402
import m5burner_splitter  # noqa: E402


def _mock_cache_only(monkeypatch):
    items = m5burner_ai._load_disk_cache()
    monkeypatch.setattr(
        m5burner_ai,
        "fetch_m5burner_catalog",
        lambda force_refresh=False: (list(items), "cache"),
    )
    return items


def test_search_literal_firmwares_rank_accurately(monkeypatch):
    _mock_cache_only(monkeypatch)
    catalog = compiler.load_catalog()
    expected_top = {
        "Bruce": "bruce",
        "NEMO": "nemo",
        "ESP32 Marauder": "marauder",
        "Evil-Cardputer": "evil",
        "Bit Pirate": "pirate",
        "GhostESP": "ghost",
        "CatHack": "cathack",
        "M5PORKCHOP": "porkchop",
    }
    for query, token in expected_top.items():
        res = m5burner_ai.search_m5burner(
            q=query,
            board_id="m5stack-stickc-plus2",
            limit=5,
            catalog=catalog,
            strict_board=False,
            sort_by="downloads",
        )
        assert res["items"], f"search for {query!r} returned empty list"
        top = res["items"][0]
        hay = f"{top['name']} {top.get('github', '')}".lower()
        assert token in hay, f"expected {token!r} at top for {query!r}, got {top['name']!r}"


def test_split_multiple_firmwares_covers_all_families_and_compatibility(monkeypatch):
    _mock_cache_only(monkeypatch)
    client = TestClient(compiler.app)

    # Split 3 real M5Burner cache entries (Bruce + NEMO + Bit Pirate) for XIAO_ESP32S3 (non-M5Stack vendor)
    res = client.post(
        "/api/m5burner/split-functions",
        json={
            "firmware_ids": [
                "8628de900f08dddd40dc87d7b4c8a6e2",  # Bruce for StickC plus2
                "df289fae19fd206e1b8599714c855b42",  # NEMO For M5Stick C Plus2
                "35dba34527c317560a876babb90634b3",  # Bit Pirate - Cardputer & ADV
            ],
            "board_id": "seeed_xiao_esp32s3",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["board_id"] == "seeed_xiao_esp32s3"
    assert len(body["firmwares"]) == 3

    for fw in body["firmwares"]:
        assert fw["functions"], f"firmware {fw['name']} returned no split functions"
        for fn in fw["functions"]:
            assert fn["func_id"]
            assert fn["source_firmware_name"] == fw["name"]
            assert fn["source_author"] == fw["author"]
            assert fn["estimated_flash_kb"] >= 4
            assert fn["mapped_module_id"] or fn["forge_spec"]
            if fn["mapped_module_id"] == "m5_unified":
                assert fn["board_compatible"] is False
                assert "M5Stack" in (fn["incompatible_reason"] or "")

    # Also verify fuzzy resolution of the 5 remaining families (Marauder, Evil-Cardputer, GhostESP, CatHack, PORKCHOP)
    res2 = client.post(
        "/api/m5burner/split-functions",
        json={
            "firmware_ids": [
                "Marauder for M5StickC Plus 2",
                "Evil-Cardputer",
                "Ghost ESP",
                "CatHack",
                "PORKCHOP",
            ],
            "board_id": "m5stack-stickc-plus2",
        },
    )
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert len(body2["firmwares"]) == 5
    # On M5StickC Plus2, M5Stack Unified Hardware is compatible
    cathack = next(fw for fw in body2["firmwares"] if "cathack" in fw["name"].lower())
    m5_fn = next((fn for fn in cathack["functions"] if fn["mapped_module_id"] == "m5_unified"), None)
    assert m5_fn is not None
    assert m5_fn["board_compatible"] is True


def test_split_functions_ai_enrichment_headers(monkeypatch):
    _mock_cache_only(monkeypatch)
    client = TestClient(compiler.app)

    seen = {}

    def fake_post_ai(creds, sys_prompt, user_prompt, max_tokens=1024):
        seen["provider"] = creds.provider
        seen["model"] = creds.model
        return json.dumps(
            {
                "additions": [
                    {
                        "fid": "8628de900f08dddd40dc87d7b4c8a6e2",
                        "function_name": "RF24 Sniffer Bridge",
                        "category": "IR & RF",
                        "estimated_flash_kb": 29,
                        "mapped_module_id": None,
                        "description": "NRF24L01 SPI packet monitor extracted by AI.",
                    }
                ]
            }
        )

    monkeypatch.setattr(m5burner_ai.ai_validator, "post_ai_chat", fake_post_ai)

    res = client.post(
        "/api/m5burner/split-functions",
        json={
            "firmware_ids": ["8628de900f08dddd40dc87d7b4c8a6e2"],
            "board_id": "m5stack-stickc-plus2",
        },
        headers={
            "X-AI-Provider": "ollama",
            "X-AI-Base-Url": "http://localhost:11434/v1",
            "X-AI-Model": "llama3.2",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert seen == {"provider": "ollama", "model": "llama3.2"}
    assert body["ai_enriched"] is True
    assert any(
        fn["function_name"] == "RF24 Sniffer Bridge" and fn["forge_spec"] is not None
        for fn in body["firmwares"][0]["functions"]
    )


def test_cross_firmware_cherry_pick_merge_stream_and_self_heal(monkeypatch, tmp_path):
    _mock_cache_only(monkeypatch)
    monkeypatch.setattr(compiler, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(ai_module_forge, "_fetch_github_text", lambda _u, _m: None)

    client = TestClient(compiler.app)
    split_res = client.post(
        "/api/m5burner/split-functions",
        json={
            "firmware_ids": [
                "8628de900f08dddd40dc87d7b4c8a6e2",  # Bruce
                "df289fae19fd206e1b8599714c855b42",  # NEMO
                "35dba34527c317560a876babb90634b3",  # Bit Pirate
            ],
            "board_id": "m5stack-stickc-plus2",
        },
    )
    assert split_res.status_code == 200
    groups = {fw["fid"]: fw["functions"] for fw in split_res.json()["firmwares"]}

    bruce_ir = next(
        fn for fn in groups["8628de900f08dddd40dc87d7b4c8a6e2"] if fn["mapped_module_id"] == "ir_remote"
    )
    bruce_pcap = next(
        fn
        for fn in groups["8628de900f08dddd40dc87d7b4c8a6e2"]
        if (fn.get("forge_spec") or {}).get("slug") == "wifi_pcap_monitor"
    )
    nemo_portal = next(
        fn for fn in groups["df289fae19fd206e1b8599714c855b42"] if fn["mapped_module_id"] == "captive_portal"
    )
    pirate_cli = next(
        fn
        for fn in groups["35dba34527c317560a876babb90634b3"]
        if (fn.get("forge_spec") or {}).get("slug") == "bus_pirate_cli"
    )

    attempts = {"count": 0}
    seen_compile = {}

    def flaky_cross_compile(
        resolved,
        catalog,
        *,
        custom_header_source=None,
        forged_modules=None,
        on_progress=None,
    ):
        attempts["count"] += 1
        seen_compile["resolved"] = resolved
        seen_compile["forged_modules"] = forged_modules
        if attempts["count"] == 1:
            raise compiler.BuildFailure(
                "transient compile error in bus_pirate_cli",
                log="src/modules/custom_bus_pirate_cli_mod.h: error: mock transient",
                status=400,
            )

        job_id = "aa11bb22cc33dd44ee55ff6677889900"
        (tmp_path / f"{job_id}.bin").write_bytes(b"MERGED_APP")
        (tmp_path / f"{job_id}.full.bin").write_bytes(b"\xff" * 4096)
        (tmp_path / f"{job_id}.zip").write_bytes(b"PK\x03\x04zip")
        (tmp_path / f"{job_id}.json").write_text("{}", encoding="utf-8")
        if on_progress:
            on_progress(
                "compiled",
                {"job_id": job_id, "size_bytes": 512340, "partition": resolved.partition["file"]},
            )
        sim = {
            "ok": True,
            "status": "passed",
            "summary": "ESP32 booted unified Bruce+NEMO+BitPirate firmware in QEMU",
            "machine": "esp32",
            "size_bytes": 512340,
            "uart": "=== firmware_core boot ===\n=== setup complete ===\n",
            "log": ["[passed] QEMU boot ok"],
            "checks": [{"name": "qemu_boot", "status": "passed"}],
            "source_preview": {
                "platformio_ini": compiler.render_platformio_ini(
                    resolved,
                    catalog,
                    extra_flags=[fm["flag"] for fm in (forged_modules or [])],
                ),
                "user_config_h": compiler.render_user_config(resolved),
                "main_cpp": "// merged main\n",
                "modules": [f"src/{fm['module_relpath']}" for fm in (forged_modules or [])],
                "module_files": [
                    {"path": f"src/{fm['module_relpath']}", "content": fm["code"]}
                    for fm in (forged_modules or [])
                ],
            },
        }
        return job_id, sim

    monkeypatch.setattr(compiler, "compile_firmware", flaky_cross_compile)

    merge_payload = {
        "board_id": "m5stack-stickc-plus2",
        "selected_functions": [bruce_ir, bruce_pcap, nemo_portal, pirate_cli],
        "features": [],
        "config": {},  # omit wifi_ssid/wifi_pass to confirm splitter auto-fill for captive_portal
    }

    stream_res = client.post(
        "/api/m5burner/merge-selected-functions?stream=1",
        json=merge_payload,
    )
    assert stream_res.status_code == 200, stream_res.text
    events = [json.loads(ln) for ln in stream_res.text.splitlines() if ln.strip()]
    event_types = [e["type"] for e in events]
    assert "discovery" in event_types
    assert "forge_module" in event_types
    assert "forge_heal" in event_types
    assert event_types[-1] == "complete"

    payload = events[-1]["payload"]
    # Catalog modules resolved including transitive wifi dependency & built-in IR pin
    assert set(["ir_remote", "captive_portal", "wifi"]).issubset(set(payload["features"]))
    assert seen_compile["resolved"].merged_config["ir_tx_pin"] == 19
    assert seen_compile["resolved"].merged_config["wifi_ssid"] == "ESP-Studio-Lab"

    # Both custom functions forged using parent firmware GitHub repos
    forged_slugs = {fm["slug"] for fm in payload["forged_modules"]}
    assert forged_slugs == {"wifi_pcap_monitor", "bus_pirate_cli"}
    gh_by_slug = {fm["slug"]: fm["github_url"] for fm in payload["forged_modules"]}
    assert gh_by_slug["wifi_pcap_monitor"] == "https://github.com/BruceDevices/firmware"
    assert gh_by_slug["bus_pirate_cli"] == "https://github.com/geo-tp/ESP32-Bus-Pirate"

    # 5 stages, download URLs, and cross-firmware provenance returned
    assert [s["id"] for s in payload["stages"]] == ["discover", "merge", "compile", "boot", "flash"]
    assert payload["bin_url"].endswith(".bin")
    assert payload["full_image_url"].endswith(".bin")
    assert payload["source_zip_url"].endswith(".zip")
    assert len(payload["merged_sources"]) == 4
    assert "booted unified" in payload["uart_log"] or "setup complete" in payload["uart_log"]
