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
