import json
import os
import shutil
import subprocess
import sys
import tempfile

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="ESP Firmware Builder")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASE_CORE = os.path.join(BASE_DIR, "firmware_core")
CATALOG_PATH = os.path.join(BASE_DIR, "features_catalog.json")
OUTPUT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "compiled_bins"))
os.makedirs(OUTPUT_DIR, exist_ok=True)


def load_catalog() -> dict:
    """Read features_catalog.json fresh on every request (hot-editable)."""
    try:
        with open(CATALOG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail=f"Catalog not found: {CATALOG_PATH}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"Catalog is not valid JSON: {exc}")


def resolve_features(requested: list[str], catalog: dict) -> list[str]:
    """Expand `requires` transitively and reject unknown feature ids."""
    by_id = {f["id"]: f for f in catalog["features"]}
    unknown = [f for f in requested if f not in by_id]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown feature(s): {', '.join(unknown)}. "
                   f"Valid ids: {', '.join(sorted(by_id))}",
        )

    resolved: list[str] = []

    def add(fid: str) -> None:
        if fid in resolved:
            return
        resolved.append(fid)
        for dep in by_id[fid].get("requires", []):
            add(dep)

    for fid in requested:
        add(fid)
    return resolved


def resolve_partition(feature_ids: list[str], catalog: dict) -> dict:
    """Pick the partition table from the feature set.

    huge_app.csv is a single-app layout with no otadata/app1, so ArduinoOTA
    cannot work on it. Any feature declaring a `partition_requirement` forces
    the matching rule (OTA -> min_spiffs.csv).
    """
    rules = catalog["partition_rules"]
    by_id = {f["id"]: f for f in catalog["features"]}

    for fid in feature_ids:
        req = by_id[fid].get("partition_requirement")
        if req and req in rules:
            return rules[req]
    return rules["default"]


def pio_command() -> list[str]:
    """Resolve the PlatformIO launcher on a Windows host.

    `pio` is not guaranteed to be on PATH, so prefer the module form which is
    tied to the interpreter running this service.
    """
    try:
        import importlib.util
        if importlib.util.find_spec("platformio") is not None:
            return [sys.executable, "-m", "platformio", "run"]
    except (ImportError, ValueError):
        pass
    return ["pio", "run"]


class BuildRequest(BaseModel):
    board_id: str = "esp32dev"
    platform: str | None = None
    features: list[str] = []
    config: dict = {}


@app.get("/api/catalog")
def get_catalog():
    """Expose the catalog so the UI can render boards/features dynamically."""
    return load_catalog()


def render_platformio_ini(board: dict, feature_ids: list[str], catalog: dict,
                          partition: dict) -> str:
    by_id = {f["id"]: f for f in catalog["features"]}

    flags = [f"-D {by_id[fid]['flag']}" for fid in feature_ids]

    libs: list[str] = []
    for fid in feature_ids:
        for lib in by_id[fid].get("lib_deps", []):
            if lib not in libs:
                libs.append(lib)

    lines = [
        f"[env:{board['board_id']}]",
        f"platform = {board['platform']}",
        f"board = {board['board_id']}",
        f"framework = {board['framework']}",
        "monitor_speed = 115200",
        "upload_speed = 921600",
        "build_unflags = -std=gnu++11",
        "build_flags =",
        "    -std=gnu++17",
    ]
    lines += [f"    {flag}" for flag in flags]
    lines.append(f"board_build.partitions = {partition['file']}")
    if libs:
        lines.append("lib_deps =")
        lines += [f"    {lib}" for lib in libs]
    return "\n".join(lines) + "\n"


def render_user_config(config: dict, catalog: dict, feature_ids: list[str],
                       board: dict) -> str:
    """Emit user_config.h, filling catalog defaults for omitted optional keys."""
    by_id = {f["id"]: f for f in catalog["features"]}

    # Required keys must be present for every enabled feature.
    for fid in feature_ids:
        for key in by_id[fid].get("config_fields", []):
            if key not in config:
                raise HTTPException(
                    status_code=400,
                    detail=f"Feature '{fid}' requires config key '{key}'",
                )

    merged = dict(config)

    # I2C fallback: use the board's default pins when the client omits them.
    i2c_defaults = board.get("default_i2c", {})
    if "oled_sda" not in merged and "sda" in i2c_defaults:
        merged["oled_sda"] = i2c_defaults["sda"]
    if "oled_scl" not in merged and "scl" in i2c_defaults:
        merged["oled_scl"] = i2c_defaults["scl"]

    out = [
        "#pragma once",
        "// AUTO-GENERATED by backend/compiler.py - do not edit or commit.",
        "",
    ]
    for key, value in merged.items():
        macro = key.upper()
        if isinstance(value, bool):
            if value:
                out.append(f"#define {macro}")
        elif isinstance(value, str):
            out.append(f'#define {macro} "{value}"')
        else:
            out.append(f"#define {macro} {value}")
    out.append("")
    return "\n".join(out)




@app.post("/api/build")
def build_firmware(req: BuildRequest):
    catalog = load_catalog()

    board = catalog["boards"].get(req.board_id)
    if board is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown board_id '{req.board_id}'. "
                   f"Valid ids: {', '.join(sorted(catalog['boards']))}",
        )

    feature_ids = resolve_features(req.features, catalog)
    partition = resolve_partition(feature_ids, catalog)

    temp_dir = tempfile.mkdtemp(prefix="esp_build_")
    try:
        project_dir = os.path.join(temp_dir, "proj")
        shutil.copytree(BASE_CORE, project_dir)

        ini_content = render_platformio_ini(board, feature_ids, catalog, partition)
        with open(os.path.join(project_dir, "platformio.ini"), "w", encoding="utf-8") as fh:
            fh.write(ini_content)

        config_header = render_user_config(req.config, catalog, feature_ids, board)
        with open(os.path.join(project_dir, "src", "user_config.h"), "w", encoding="utf-8") as fh:
            fh.write(config_header)

        res = subprocess.run(
            pio_command(),
            cwd=project_dir,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "unknown compiler error")[:4096]
            raise HTTPException(status_code=400, detail=detail)

        bin_src = os.path.join(
            project_dir, ".pio", "build", board["board_id"], "firmware.bin"
        )
        if not os.path.isfile(bin_src):
            raise HTTPException(
                status_code=500,
                detail="Build reported success but firmware.bin was not produced",
            )

        job_id = os.path.basename(temp_dir)
        bin_dst = os.path.join(OUTPUT_DIR, f"{job_id}.bin")
        shutil.copy2(bin_src, bin_dst)

        return {
            "job_id": job_id,
            "bin_url": f"http://localhost:8000/api/bin/{job_id}.bin",
            "board": board["board_id"],
            "features": feature_ids,
            "partition": partition["file"],
            "ota_capable": partition["ota_capable"],
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.get("/api/bin/{filename}")
def get_binary(filename: str):
    path = os.path.join(OUTPUT_DIR, filename)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Binary not found")
    return FileResponse(path, media_type="application/octet-stream")
