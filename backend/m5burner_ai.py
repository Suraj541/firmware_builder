"""backend/m5burner_ai.py -- Live M5Burner ranking + AI multi-function synthesizer.

Implements:
  1. Live M5Burner catalog fetcher (`https://m5burner-api.m5stack.com/api/firmware`)
     with strict HTTPS/redirect guards, in-memory TTL cache, and local JSON fallback
     (`backend/m5burner_cache.json`). Ranks firmwares by highest downloads & likes
     without ever downloading any `.bin` files.
  2. Natural-language / feature-list mapper + optional AI provider synthesis
     producing a merged, conflict-free configuration (and optional validated
     `ai_custom_rule_mod.h`) ready for `compiler.compile_firmware()`.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import ai_validator

logger = logging.getLogger("firmware.m5burner_ai")

BACKEND_DIR = Path(__file__).resolve().parent
CACHE_PATH = BACKEND_DIR / "m5burner_cache.json"

M5BURNER_FEED_URL = "https://m5burner-api.m5stack.com/api/firmware"
FEED_TIMEOUT_SECONDS = 8
MAX_FEED_BYTES = 10 * 1024 * 1024
FEED_TTL_SECONDS = 900

_RE_GITHUB = re.compile(
    r"https://github\.com/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-/]*)?"
)
_RE_INCLUDE = re.compile(r'^\s*#\s*include\s+([<"][^>"]+[>"])', re.MULTILINE)

# Safe headers allowed inside an AI-synthesized custom rule header.
_ALLOWED_CUSTOM_INCLUDES = frozenset(
    {
        "<Arduino.h>",
        '"device_state.h"',
        '"modules/device_state.h"',
        '"wifi_mod.h"',
        '"mqtt_mod.h"',
        '"relay_mod.h"',
        '"neopixel_mod.h"',
        '"dht22_mod.h"',
        '"bme280_mod.h"',
        '"ir_remote_mod.h"',
        '"m5_hardware_mod.h"',
        '"wifi_ble_scanner_mod.h"',
        '"espnow_lora_mod.h"',
        '"web_file_portal_mod.h"',
    }
)

_BOARD_CATEGORY_HINTS: Dict[str, Tuple[str, ...]] = {
    "m5stack-stickc-plus2": ("stickc", "sticks3"),
    "m5stack-cardputer": ("cardputer", "stamps3"),
    "m5stack-core2": ("core2 & tough", "core", "cores3"),
    "lilygo-t-display-s3": ("cardputer", "cores3", "atoms3", "stamps3"),
    "seeed_xiao_esp32s3": ("atoms3", "stamps3", "cardputer", "cores3"),
    "esp32-s3-devkitc-1": ("cardputer", "cores3", "atoms3", "stamps3"),
    "arduino_nano_esp32": ("atoms3", "stamps3", "cardputer"),
    "esp32dev": ("stickc", "core", "core2 & tough"),
}

_CHIP_CATEGORY_HINTS: Dict[str, Tuple[str, ...]] = {
    "ESP32": ("stickc", "core", "core2 & tough", "atom", "coreink", "paper"),
    "ESP32-S3": ("cardputer", "cores3", "atoms3", "stamps3", "sticks3", "dial"),
}

_KEYWORD_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "ir": ("ir", "infrared", "remote", "tv", "nec"),
    "wifi": ("wifi", "wi-fi", "ap", "scanner", "sniffer"),
    "scanner": ("scanner", "scan", "monitor", "ap", "rssi", "sniffer", "wifi", "ble"),
    "ble": ("ble", "bluetooth", "beacon", "ibeacon", "scanner"),
    "beacon": ("beacon", "ble", "ibeacon", "bluetooth"),
    "mqtt": ("mqtt", "telemetry", "broker", "iot"),
    "lora": ("lora", "sx1262", "sx1276", "sx1278", "rf", "mesh", "meshtastic", "radiolib"),
    "espnow": ("espnow", "esp-now", "mesh", "peer"),
    "web": ("web", "portal", "http", "server", "littlefs", "file"),
    "portal": ("portal", "web", "captive", "littlefs"),
    "relay": ("relay", "switch", "smart", "home", "gpio"),
    "neopixel": ("neopixel", "rgb", "led", "ws2812"),
    "oled": ("oled", "ssd1306", "display"),
    "tft": ("tft", "display", "st7789", "lcd"),
    "bme280": ("bme280", "pressure", "barometric", "sensor"),
    "dht22": ("dht22", "dht", "temp", "humidity", "sensor"),
    "mpu6050": ("mpu6050", "imu", "gyro", "accel"),
    "ultrasonic": ("ultrasonic", "distance", "hcsr04"),
    "ota": ("ota", "update"),
    "m5": ("m5", "stickc", "cardputer", "core2", "uiflow"),
    "pirate": ("pirate", "bus pirate", "bit pirate", "i2c", "spi", "uart"),
    "ghostesp": ("ghostesp", "ghost esp", "ghost_esp"),
    "porkchop": ("porkchop", "m5porkchop"),
}

# Ordered longest/most-specific patterns first so "esp-now mesh" hits espnow_mesh cleanly.
_FUNCTION_TO_FEATURE: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("ir_remote", "ir remote", "infrared", "ir blaster", "tv-b-gone", "nec", "sony ir"), "ir_remote"),
    (("net_scanner", "wifi ap scanner", "wi-fi ap scanner", "wifi scanner", "ap scanner", "ble scanner", "diagnostic scanner", "scanner"), "net_scanner"),
    (("espnow_mesh", "esp-now mesh", "espnow mesh", "peer mesh", "mesh sensor"), "espnow_mesh"),
    (("lora_radio", "lora", "sx1262", "sx1276", "sx1278", "sub-ghz", "subghz", "radiolib"), "lora_radio"),
    (("web_portal", "web portal", "file manager", "littlefs", "web dashboard", "asyncwebserver"), "web_portal"),
    (("m5_unified", "m5unified", "m5stick", "cardputer", "core2", "m5stack"), "m5_unified"),
    (("ble_beacon", "ble beacon", "ibeacon", "bluetooth beacon", "beacon"), "ble_beacon"),
    (("esp_now", "esp-now", "espnow"), "esp_now"),
    (("captive_portal", "captive portal", "setup ap"), "captive_portal"),
    (("http_webhook", "webhook", "http post"), "http_webhook"),
    (("websocket", "ws client"), "websocket"),
    (("mqtt", "broker", "pub/sub"), "mqtt"),
    (("bme280", "barometric", "pressure sensor"), "bme280"),
    (("mpu6050", "imu", "gyroscope", "accelerometer"), "mpu6050"),
    (("ultrasonic", "hc-sr04", "distance sensor"), "ultrasonic"),
    (("dht22", "dht11", "temp", "humidity"), "dht22"),
    (("neopixel", "ws2812", "rgb led"), "neopixel"),
    (("servo", "pwm servo"), "servo"),
    (("relay", "smart home relay", "relay switch"), "relay"),
    (("oled", "ssd1306"), "oled"),
    (("tft", "st7789", "st7735"), "tft"),
    (("sd_logger", "sd card", "sd logger", "csv log"), "sd_logger"),
    (("deep_sleep", "deep sleep", "low power"), "deep_sleep"),
    (("ota", "arduino ota", "over-the-air", "over the air"), "ota"),
    (("wifi", "wi-fi", "wlan"), "wifi"),
)

_FEED_LOCK = threading.Lock()
_FEED_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "source": "cache",
    "items": None,
}


def _sanitize_github_url(raw: Any) -> str:
    text = str(raw or "").strip()
    m = _RE_GITHUB.fullmatch(text)
    if m:
        return m.group(0).rstrip("/")
    return ""


def _normalize_item(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize a single M5Burner feed item, stripping binary/file payloads."""
    fid = str(raw.get("fid") or raw.get("_id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not fid or not name:
        return None

    downloads_raw = raw.get("download")
    if downloads_raw is None:
        downloads_raw = raw.get("downloads", 0)
    try:
        downloads = max(0, int(downloads_raw or 0))
    except (TypeError, ValueError):
        downloads = 0

    likes: Optional[int] = None
    for like_key in ("likes", "like", "like_count", "stars"):
        if raw.get(like_key) is not None:
            try:
                likes = max(0, int(raw[like_key]))
            except (TypeError, ValueError):
                likes = 0
            break

    tags_raw = raw.get("tags") or []
    tags = [str(t).strip()[:32] for t in tags_raw[:8] if str(t).strip()]
    versions = raw.get("versions") or []
    latest_ver = str(raw.get("version") or "").strip()
    if not latest_ver and isinstance(versions, list) and versions and isinstance(versions[0], dict):
        latest_ver = str(versions[0].get("version") or "latest").strip()

    return {
        "fid": fid[:64],
        "name": name[:100],
        "author": str(raw.get("author") or "Community").strip()[:60] or "Community",
        "category": str(raw.get("category") or "other").strip().lower()[:40],
        "description": str(raw.get("description") or "").strip()[:280],
        "github": _sanitize_github_url(raw.get("github")),
        "downloads": downloads,
        "likes": likes,
        "tags": tags,
        "version": (latest_ver or "latest")[:32],
    }


def _load_disk_cache() -> List[Dict[str, Any]]:
    if not CACHE_PATH.is_file():
        return []
    try:
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    raw_items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in raw_items:
        if isinstance(entry, dict):
            norm = _normalize_item(entry)
            if norm is not None:
                out.append(norm)
    return out


def fetch_m5burner_catalog(force_refresh: bool = False) -> Tuple[List[Dict[str, Any]], str]:
    """Fetch official M5Burner metadata catalog (never `.bin` files) with TTL & disk fallback."""
    now = time.monotonic()
    with _FEED_LOCK:
        cached_items = _FEED_CACHE["items"]
        if (
            not force_refresh
            and cached_items is not None
            and (now - float(_FEED_CACHE["fetched_at"])) < FEED_TTL_SECONDS
        ):
            return list(cached_items), str(_FEED_CACHE["source"])

    items: List[Dict[str, Any]] = []
    source = "cache"
    try:
        req = urllib.request.Request(
            M5BURNER_FEED_URL,
            headers={"User-Agent": "ESP-Firmware-Studio/2.0", "Accept": "application/json"},
            method="GET",
        )
        opener = urllib.request.build_opener(ai_validator._NoRedirectHandler())
        with opener.open(req, timeout=FEED_TIMEOUT_SECONDS) as resp:
            raw = resp.read(MAX_FEED_BYTES + 1)
        if len(raw) <= MAX_FEED_BYTES:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(parsed, list):
                for entry in parsed:
                    if isinstance(entry, dict):
                        norm = _normalize_item(entry)
                        if norm is not None:
                            items.append(norm)
                if items:
                    source = "live"
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
        logger.info("M5Burner live feed fallback to cache: %s", exc)

    if not items:
        items = _load_disk_cache()
        source = "cache"

    with _FEED_LOCK:
        _FEED_CACHE["items"] = list(items)
        _FEED_CACHE["fetched_at"] = now
        _FEED_CACHE["source"] = source

    return items, source


def _query_token_groups(query: str) -> List[List[str]]:
    """Return one candidate-term group per literal token in `query`."""
    raw_tokens = [
        tok.lower()
        for tok in re.split(r"[^A-Za-z0-9\-]+", query or "")
        if len(tok) >= 2
    ]
    groups: List[List[str]] = []
    for tok in raw_tokens:
        opts: List[str] = [tok]
        if tok in _KEYWORD_SYNONYMS:
            for s in _KEYWORD_SYNONYMS[tok]:
                if s not in opts:
                    opts.append(s)
        groups.append(opts)
    return groups


def _expand_query_tokens(query: str) -> List[str]:
    expanded: List[str] = []
    seen = set()
    for group in _query_token_groups(query):
        for s in group:
            if s not in seen:
                seen.add(s)
                expanded.append(s)
    return expanded


def _board_categories(board_id: Optional[str], catalog: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    if not board_id:
        return ()
    bid = board_id.strip().lower()
    if bid in _BOARD_CATEGORY_HINTS:
        return _BOARD_CATEGORY_HINTS[bid]
    if catalog:
        board = (catalog.get("boards") or {}).get(bid)
        if board:
            return _CHIP_CATEGORY_HINTS.get(str(board.get("chip_family") or ""), ())
    return ()


def _rank_key(item: Dict[str, Any], preferred_cats: Tuple[str, ...]) -> Tuple[int, int, int, int]:
    cat_bonus = 1 if (not preferred_cats or item["category"] in preferred_cats) else 0
    likes_val = int(item.get("likes") or 0)
    dl_val = int(item.get("downloads") or 0)
    popularity = likes_val * 10 + dl_val
    return (cat_bonus, popularity, likes_val, dl_val)


def search_m5burner(
    *,
    q: str = "",
    board_id: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 12,
    catalog: Optional[Dict[str, Any]] = None,
    strict_board: bool = True,
    sort_by: str = "rank",
) -> Dict[str, Any]:
    """Search and rank M5Burner firmwares by likes & downloads (zero `.bin` fetches)."""
    items, source = fetch_m5burner_catalog()
    preferred_cats = _board_categories(board_id, catalog)
    explicit_cat = (category or "").strip().lower()
    token_groups = _query_token_groups(q)
    literal_tokens = [grp[0] for grp in token_groups]
    tokens = [t for grp in token_groups for t in grp]

    matched: List[Dict[str, Any]] = []
    for item in items:
        if explicit_cat and explicit_cat not in ("all", item["category"]):
            continue
        haystack = " ".join(
            [
                item["name"],
                item["description"],
                item["author"],
                item["category"],
                item.get("github") or "",
                " ".join(item.get("tags") or []),
            ]
        ).lower()
        compact_haystack = re.sub(r"[\s_\-]+", "", haystack)
        name_lower = item["name"].lower()
        compact_name = re.sub(r"[\s_\-]+", "", name_lower)

        def group_matches(grp: List[str]) -> bool:
            return any(t in haystack or t in compact_haystack for t in grp)

        if token_groups:
            # For multi-word queries where all groups are capability words, require every
            # literal/synonym group; for mixed strings (e.g. "ESP32 Marauder") require
            # either all groups or the specific non-generic token to hit in name/repo.
            if not all(group_matches(grp) for grp in token_groups):
                non_generic = [tok for tok in literal_tokens if tok not in ("esp32", "esp", "m5", "m5stack")]
                if not non_generic or not all(
                    tok in name_lower or tok in compact_name or tok in (item.get("github") or "").lower()
                    for tok in non_generic
                ):
                    continue

        hit_terms = [t for t in dict.fromkeys(tokens) if t in haystack or t in compact_haystack]

        entry = dict(item)
        entry["matched_terms"] = hit_terms[:6]
        entry["board_match"] = bool(preferred_cats and item["category"] in preferred_cats)
        entry["source"] = source
        entry["_name_hits"] = sum(
            1 for tok in literal_tokens if tok in name_lower or tok in compact_name
        )
        matched.append(entry)

    # Filter strictly by board categories when strict_board is enabled and enough board matches exist.
    if strict_board and preferred_cats and not explicit_cat:
        board_hits = [m for m in matched if m["board_match"]]
        if len(board_hits) >= min(limit, 3):
            matched = board_hits

    if sort_by == "downloads":
        matched.sort(
            key=lambda it: (
                it.get("_name_hits", 0) if literal_tokens else 0,
                int(it.get("downloads") or 0),
                1 if it.get("board_match") else 0,
                int(it.get("likes") or 0),
            ),
            reverse=True,
        )
    else:
        matched.sort(key=lambda it: _rank_key(it, preferred_cats), reverse=True)
    for it in matched:
        it.pop("_name_hits", None)
    capped = matched[: max(1, min(limit, 200))]
    return {
        "source": source,
        "query": q,
        "board_id": board_id,
        "preferred_categories": list(preferred_cats),
        "total_matches": len(matched),
        "items": capped,
    }


def discover_top_references(
    requested_functions: Sequence[str],
    board_id: str,
    catalog: Dict[str, Any],
    total_limit: int = 8,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Step 1: Search live M5Burner feed for each requested function and rank top hits."""
    items, source = fetch_m5burner_catalog()
    preferred_cats = _board_categories(board_id, catalog)
    queries = [fn.strip() for fn in requested_functions if fn and fn.strip()]
    if not queries:
        queries = ["esp32 multi-tool"]

    by_fid: Dict[str, Dict[str, Any]] = {}
    logs: List[str] = [
        f"M5Burner feed source={source} ({len(items)} indexed entries, zero .bin downloads)"
    ]

    for fn in queries:
        res = search_m5burner(
            q=fn,
            board_id=board_id,
            limit=3,
            catalog=catalog,
        )
        top_hits = res["items"]
        if top_hits:
            logs.append(
                f"Function '{fn}' -> top M5Burner match: {top_hits[0]['name']} "
                f"(dl={top_hits[0]['downloads']:,}"
                + (f", likes={top_hits[0]['likes']}" if top_hits[0]["likes"] is not None else "")
                + f", cat={top_hits[0]['category']})"
            )
        else:
            logs.append(f"Function '{fn}' -> mapped directly to built-in modular driver")

        for hit in top_hits:
            fid = hit["fid"]
            if fid not in by_fid:
                entry = dict(hit)
                entry["matched_functions"] = [fn]
                by_fid[fid] = entry
            elif fn not in by_fid[fid]["matched_functions"]:
                by_fid[fid]["matched_functions"].append(fn)

    ranked = sorted(
        by_fid.values(),
        key=lambda it: _rank_key(it, preferred_cats),
        reverse=True,
    )[:total_limit]
    return ranked, logs


def parse_requested_functions(raw_list: Sequence[str]) -> List[str]:
    """Split comma/newline-separated function inputs into clean tokens."""
    out: List[str] = []
    seen = set()
    for entry in raw_list:
        for chunk in re.split(r"[,;\n]+", str(entry or "")):
            cleaned = chunk.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                out.append(cleaned[:120])
    return out[:24]


def _validate_custom_header(code: str) -> Optional[str]:
    """Strictly validate optional AI-generated C++ helper header before sandboxing."""
    stripped = code.strip()
    if not stripped or len(stripped) > 6144:
        return None
    if re.search(r"\.{2}[/\\]|[/\\]\.{2}(?:[^.]|$)", stripped) or any(
        bad in stripped for bad in ("/etc", "C:\\", "esp_flash_erase", "nvs_flash_erase")
    ):
        return None
    for m in _RE_INCLUDE.finditer(stripped):
        inc = m.group(1).strip()
        if inc not in _ALLOWED_CUSTOM_INCLUDES:
            return None
    if ai_validator._check_balanced_preprocessor(stripped, "ai_custom_rule_mod.h") is not None:
        return None
    if "namespace ai_custom_rule_mod" not in stripped:
        return None
    if "inline void begin()" not in stripped or "inline void loop()" not in stripped:
        return None
    return stripped + "\n"


def _deterministic_map_features(
    functions: List[str],
    explicit_features: List[str],
    custom_prompt: Optional[str],
    board: Dict[str, Any],
    catalog: Dict[str, Any],
    unsupported: Sequence[str],
) -> Tuple[List[str], List[str]]:
    """Map selected features + natural-language functions onto catalog module IDs."""
    by_id = {f["id"]: f for f in catalog["features"]}
    chosen: List[str] = []
    logs: List[str] = []
    unsupported_set = set(unsupported)

    def add_feat(fid: str, reason: str, *, explicit: bool = False) -> None:
        if fid not in by_id or fid in chosen:
            return
        if fid in unsupported_set:
            logs.append(f"Skipped '{fid}' (unsupported on {board['chip_family']}): {reason}")
            return
        if not explicit:
            compat_err = ai_validator.check_feature_compatibility(board, by_id[fid])
            if compat_err:
                logs.append(f"Skipped '{fid}' ({compat_err}): {reason}")
                return
        chosen.append(fid)

    for fid in explicit_features:
        add_feat(fid, "explicitly selected", explicit=True)

    texts = list(functions)
    if custom_prompt:
        texts.append(custom_prompt)

    for text in texts:
        low = text.lower()
        matched_any = False
        # Direct ID or feature display name check
        for fid, feat in by_id.items():
            if fid in low or feat["name"].lower() in low:
                add_feat(fid, f"matched '{text}'")
                matched_any = True

        # Keyword & synonym rules
        for keywords, fid in _FUNCTION_TO_FEATURE:
            if any(kw in low for kw in keywords):
                add_feat(fid, f"matched '{text}'")
                matched_any = True

        if not matched_any and text != custom_prompt:
            logs.append(f"No exact built-in keyword for '{text}'; keeping safe core configuration")

    # Auto-enable m5_unified on M5Stack targets when UI/multi-tool functions are requested.
    if str(board.get("board_id", "")).startswith("m5stack-") and "m5_unified" not in chosen:
        if any(k in chosen for k in ("ir_remote", "net_scanner", "lora_radio", "espnow_mesh")):
            add_feat("m5_unified", "M5Stack board auto-display/power driver")

    # Resolve transitive feature dependencies cleanly.
    final: List[str] = []

    def add_with_deps(fid: str) -> None:
        if fid in final or fid in unsupported_set or fid not in by_id:
            return
        for dep in by_id[fid].get("requires", []) or []:
            add_with_deps(dep)
        final.append(fid)

    for fid in chosen:
        add_with_deps(fid)

    return final, logs


def _synthesize_safe_config(
    board: Dict[str, Any],
    feature_ids: List[str],
    catalog: Dict[str, Any],
    user_config: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str]]:
    """Fill non-conflicting GPIOs and catalog defaults when omitted or empty ('')."""
    by_id = {f["id"]: f for f in catalog["features"]}

    field_meta: Dict[str, Dict[str, Any]] = {}
    required_fields: List[str] = []
    optional_fields: List[str] = []
    for fid in feature_ids:
        feat = by_id[fid]
        raw_meta = feat.get("config_field_meta") or {}
        raw_defaults = feat.get("config_defaults") or {}
        for req_k in feat.get("config_fields", []) or []:
            if req_k not in required_fields:
                required_fields.append(req_k)
            if isinstance(raw_meta.get(req_k), dict):
                field_meta[req_k] = dict(raw_meta[req_k])
            elif req_k in raw_defaults:
                field_meta.setdefault(req_k, {"required": False, "default": raw_defaults[req_k]})
        for opt_k in feat.get("optional_config_fields", []) or []:
            if opt_k not in optional_fields and opt_k not in required_fields:
                optional_fields.append(opt_k)
            if isinstance(raw_meta.get(opt_k), dict):
                field_meta.setdefault(opt_k, dict(raw_meta[opt_k]))
            elif opt_k in raw_defaults:
                field_meta.setdefault(opt_k, {"required": False, "default": raw_defaults[opt_k]})

    def _is_required_field(key: str) -> bool:
        meta = field_meta.get(key, {})
        if "required" in meta:
            return bool(meta["required"])
        return key in required_fields and meta.get("default") is None

    cfg: Dict[str, Any] = {}
    for k, v in user_config.items():
        if v is None or (isinstance(v, str) and v.strip() == ""):
            continue
        if (
            ai_validator.is_pin_config_key(k)
            and isinstance(v, str)
            and v.strip().lower() == "auto"
            and not _is_required_field(k)
        ):
            continue
        cfg[k] = v
    warnings: List[str] = []

    safe, input_only = ai_validator.auto_assign_pin_pools(board)
    i2c = board.get("default_i2c") or {}

    # 1) Assign shared I2C pins first so single-pin/CS peripherals never steal default SDA/SCL.
    for feat_id, sda_k, scl_k in (
        ("oled", "oled_sda", "oled_scl"),
        ("bme280", "bme_sda", "bme_scl"),
        ("mpu6050", "mpu_sda", "mpu_scl"),
    ):
        if feat_id in feature_ids:
            if sda_k not in cfg and "sda" in i2c:
                cfg[sda_k] = i2c["sda"]
            if scl_k not in cfg and "scl" in i2c:
                cfg[scl_k] = i2c["scl"]

    used_pins = set()
    for k, v in cfg.items():
        if not isinstance(v, bool) and isinstance(v, int) and ai_validator.is_pin_config_key(k):
            used_pins.add(v)

    def pick_free(
        pool: Sequence[int],
        *,
        built_in_pin: Optional[int] = None,
        preferred: Optional[int] = None,
    ) -> Optional[int]:
        if built_in_pin is not None and built_in_pin not in used_pins:
            used_pins.add(built_in_pin)
            return built_in_pin
        if isinstance(preferred, int) and preferred in pool and preferred not in used_pins:
            used_pins.add(preferred)
            return preferred
        for p in pool:
            if p not in used_pins:
                used_pins.add(p)
                return p
        return None

    # 2) Backfill non-pin catalog defaults (keeping truly required keys like wifi_ssid un-spoofed).
    backfilled_defaults: List[str] = []
    for key in required_fields + optional_fields:
        if key in cfg or key == "lora_band" or ai_validator.is_pin_config_key(key):
            continue
        default_val = field_meta.get(key, {}).get("default")
        if default_val is not None:
            cfg[key] = default_val
            backfilled_defaults.append(key)

    # 3) Auto-assign built-in pins first, then required & SPI CS pins, keeping SPI CS lines distinct.
    pin_targets: List[str] = [k for k in required_fields if ai_validator.is_pin_config_key(k)]
    for opt_pin in ("lora_cs_pin", "sd_cs_pin", "ir_tx_pin"):
        if opt_pin in optional_fields and opt_pin not in pin_targets:
            pin_targets.append(opt_pin)

    built_in_first = [
        k for k in pin_targets if ai_validator.built_in_pin_for_key(board, k) is not None
    ]
    generic_rest = [
        k for k in pin_targets if ai_validator.built_in_pin_for_key(board, k) is None
    ]

    for key in built_in_first + generic_rest:
        if key in cfg:
            continue
        if key == "ir_tx_pin" and "ir_rx_pin" in cfg:
            continue
        bi_pin = ai_validator.built_in_pin_for_key(board, key)
        meta_def = field_meta.get(key, {}).get("default")
        pref = int(meta_def) if isinstance(meta_def, int) and not isinstance(meta_def, bool) else None
        pool = input_only + safe if key == "ultrasonic_echo_pin" else safe
        pin = pick_free(pool, built_in_pin=bi_pin, preferred=pref)
        if pin is not None:
            cfg[key] = pin
            backfilled_defaults.append(key)

    if backfilled_defaults:
        warnings.append(
            "Applied catalog defaults for: " + ", ".join(backfilled_defaults)
        )
    return cfg, warnings


def synthesize_functions(
    *,
    board: Dict[str, Any],
    catalog: Dict[str, Any],
    requested_functions: Sequence[str],
    explicit_features: Sequence[str],
    user_config: Dict[str, Any],
    custom_rule_prompt: Optional[str],
    references: List[Dict[str, Any]],
    unsupported_features: Sequence[str],
    creds: Optional[ai_validator.AiCredentials] = None,
) -> Dict[str, Any]:
    """Step 2: Synthesize feature list, safe GPIOs, config, and optional AI helper header."""
    parsed_fns = parse_requested_functions(requested_functions)
    feature_ids, map_logs = _deterministic_map_features(
        parsed_fns,
        list(explicit_features),
        custom_rule_prompt,
        board,
        catalog,
        unsupported_features,
    )

    ai_used = False
    ai_summary = "Synthesized cleanly via deterministic catalog + M5Burner mapper"
    custom_header_source: Optional[str] = None
    synth_logs = list(map_logs)

    if creds is not None:
        try:
            system_prompt = (
                "You are an embedded C++17 ESP32 firmware synthesizer for ESP Firmware Studio. "
                "Given the target board, M5Burner top community references, requested functions, "
                "and available modular drivers, return ONLY valid JSON: "
                '{"additional_features": ["feature_id"], "summary": "...", "custom_rule_cpp": null or string}. '
                "Never emit secret values, relative paths, or unapproved #include directives. "
                "If emitting custom_rule_cpp, wrap cleanly in `namespace ai_custom_rule_mod { inline void begin() {} inline void loop() {} }`."
            )
            available_list = [
                {"id": f["id"], "name": f["name"], "category": f.get("category")}
                for f in catalog["features"]
                if f["id"] not in set(unsupported_features)
            ]
            user_ctx = {
                "board": {
                    "board_id": board["board_id"],
                    "chip_family": board["chip_family"],
                    "safe_gpio": board.get("safe_gpio", []),
                    "built_in_pins": board.get("built_in_pins", {}),
                },
                "requested_functions": parsed_fns,
                "initial_mapped_features": feature_ids,
                "m5burner_top_references": [
                    {
                        "name": r["name"],
                        "downloads": r["downloads"],
                        "github": r["github"],
                        "description": r["description"][:160],
                    }
                    for r in references[:5]
                ],
                "custom_rule_prompt": (custom_rule_prompt or "")[:1000],
                "available_modules": available_list,
            }
            raw_reply = ai_validator.post_ai_chat(
                creds, system_prompt, json.dumps(user_ctx, indent=2), max_tokens=768
            )
            cleaned = raw_reply.strip()
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start >= 0 and end > start:
                parsed = json.loads(cleaned[start : end + 1])
                extra = parsed.get("additional_features") or []
                if isinstance(extra, list):
                    added_ids, _ = _deterministic_map_features(
                        [],
                        [str(x) for x in extra],
                        None,
                        board,
                        catalog,
                        unsupported_features,
                    )
                    for fid in added_ids:
                        if fid not in feature_ids:
                            feature_ids.append(fid)
                if parsed.get("summary"):
                    ai_summary = str(parsed["summary"])[:220]
                raw_cpp = parsed.get("custom_rule_cpp")
                if isinstance(raw_cpp, str) and raw_cpp.strip():
                    validated_cpp = _validate_custom_header(raw_cpp)
                    if validated_cpp is not None:
                        custom_header_source = validated_cpp
                        synth_logs.append("AI synthesized validated ai_custom_rule_mod.h rule hook")
                    else:
                        synth_logs.append("Skipped unapproved custom_rule_cpp snippet (safety sandbox)")
                ai_used = True
                synth_logs.append(f"AI Synthesizer ({creds.provider}/{creds.model}): {ai_summary}")
        except (ValueError, json.JSONDecodeError, KeyError) as exc:
            synth_logs.append(f"AI synthesis call skipped ({exc}); using deterministic module merge")

    merged_config, cfg_warnings = _synthesize_safe_config(
        board, feature_ids, catalog, user_config
    )
    synth_logs.extend(cfg_warnings)

    return {
        "feature_ids": feature_ids,
        "config": merged_config,
        "custom_header_source": custom_header_source,
        "ai_used": ai_used,
        "summary": ai_summary,
        "logs": synth_logs,
        "requested_functions": parsed_fns,
    }
