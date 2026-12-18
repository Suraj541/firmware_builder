"""backend/ai_module_forge.py -- GitHub-backed AI C++ Module Forge & Self-Healing Compile Loop.

Implements:
  1. M5Burner + GitHub Repo Lookup (`lookup_github_reference`):
     Searches live/cached M5Burner catalog entries ranked by downloads & likes,
     extracts valid `https://github.com/<owner>/<repo>` URLs, and fetches relevant
     `.h`/`.cpp` file paths + `platformio.ini` `lib_deps` from GitHub API / raw URLs
     with strict SSRF allow-list & graceful offline fallback.
  2. AI / Deterministic C++ Driver Synthesis (`synthesize_custom_module`):
     Produces a standalone `#pragma once` header (`custom_<slug>_mod.h`) exposing
     `custom_<slug>_mod::init_<slug>()` and `custom_<slug>_mod::tick_<slug>()` wired to
     `device_state.h`, plus validated PlatformIO `lib_deps`.
  3. Self-Healing Compile & QEMU Boot Loop (`forge_compile_and_heal`):
     Injects the forged module into an isolated PlatformIO build, runs `pio.exe run`
     + `simulate_in_qemu`, and on compiler failure feeds stderr back into up to 3
     AI / deterministic repair iterations until 0 errors + QEMU pass.
"""
from __future__ import annotations

import http.client
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import ai_validator
import m5burner_ai

logger = logging.getLogger("firmware.ai_forge")

MAX_SELF_HEAL_RETRIES = 3
MAX_FORGED_HEADER_BYTES = 24 * 1024
MAX_GITHUB_TREE_BYTES = 512 * 1024
MAX_GITHUB_INI_BYTES = 32 * 1024
GITHUB_TIMEOUT_SECONDS = 6

_RE_SLUG = re.compile(r"[a-z][a-z0-9_]{1,31}")
_RE_GITHUB_REPO = re.compile(
    r"https://github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)(?:/.*)?"
)
_RE_LIB_SPEC = re.compile(
    r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\- ]+@[A-Za-z0-9_.^<>=*\-]+$"
)
_RE_LIB_LOOSE = re.compile(
    r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\- ]+(?:@[A-Za-z0-9_.^<>=*\-]+)?$"
)
_RE_INCLUDE = re.compile(r'^\s*#\s*include\s+([<"][^>"]+[>"])', re.MULTILINE)

# Curated open-source ESP32 reference repositories mapped to common custom capabilities
# so GitHub lookup still surfaces real repos even when offline or M5Burner omits a query.
_KNOWN_OSS_REFERENCES: Tuple[Tuple[Tuple[str, ...], Dict[str, Any]], ...] = (
    (
        ("mquickjs", "elk", "javascript", "js interpreter", "quickjs"),
        {
            "name": "Bruce Firmware (JS / Multi-Tool)",
            "author": "BruceDevices",
            "github": "https://github.com/BruceDevices/firmware",
            "downloads": 152492,
            "likes": None,
            "category": "stickc",
            "description": "Multi-tool M5Stack/ESP32 firmware with embedded JavaScript interpreter & scripting hooks.",
            "default_lib_deps": [],
            "hint_files": ["src/core/interpreter.cpp", "src/core/interpreter.h", "platformio.ini"],
        },
    ),
    (
        ("bus pirate", "bus_pirate", "i2c/spi/uart", "protocol cli", "uart cli"),
        {
            "name": "ESP32 Bus Pirate",
            "author": "geo-tp",
            "github": "https://github.com/geo-tp/ESP32-Bus-Pirate",
            "downloads": 38400,
            "likes": None,
            "category": "cardputer",
            "description": "Interactive ESP32 Serial CLI bridging I2C, SPI, UART, 1-Wire, and GPIO inspection.",
            "default_lib_deps": [],
            "hint_files": ["src/Controllers/I2cController.cpp", "src/Controllers/SpiController.cpp", "platformio.ini"],
        },
    ),
    (
        ("cc1101", "sub-ghz", "subghz", "analyzer", "rf spectrum"),
        {
            "name": "Bruce / Evil-M5Project Sub-GHz CC1101",
            "author": "BruceDevices",
            "github": "https://github.com/BruceDevices/firmware",
            "downloads": 152492,
            "likes": None,
            "category": "cardputer",
            "description": "CC1101 sub-GHz SPI RSSI analyzer, frequency scanner, and RF packet transceiver via RadioLib.",
            "default_lib_deps": ["jgromes/RadioLib@^8.0.0"],
            "hint_files": ["src/modules/rf/rf_scan.cpp", "platformio.ini"],
        },
    ),
    (
        ("ducky", "duckyscript", "usb hid", "badusb", "hid keyboard"),
        {
            "name": "Evil-M5Project USB HID / DuckyScript",
            "author": "7h30th3r0n3",
            "github": "https://github.com/7h30th3r0n3/Evil-M5Project",
            "downloads": 41200,
            "likes": None,
            "category": "cores3",
            "description": "USB-S2/S3 native HID DuckyScript runner with safe Serial dry-run fallback on non-USB targets.",
            "default_lib_deps": [],
            "hint_files": ["Evil-M5Core2/src/usb_hid.cpp", "platformio.ini"],
        },
    ),
    (
        ("pcap", "probe", "promiscuous", "sniffer", "deauth monitor"),
        {
            "name": "ESP32 Marauder / NEMO Probe Monitor",
            "author": "justcallmekoko",
            "github": "https://github.com/justcallmekoko/ESP32Marauder",
            "downloads": 89000,
            "likes": None,
            "category": "stickc",
            "description": "IEEE 802.11 management frame & probe request RSSI monitor using ESP-IDF esp_wifi promiscuous callback.",
            "default_lib_deps": [],
            "hint_files": ["esp32_marauder/WiFiScan.cpp", "platformio.ini"],
        },
    ),
    (
        ("gatt", "ble gatt", "enumerator", "characteristic", "service scan"),
        {
            "name": "BLE GATT Service Enumerator",
            "author": "BruceDevices",
            "github": "https://github.com/BruceDevices/firmware",
            "downloads": 119272,
            "likes": None,
            "category": "cardputer",
            "description": "Non-blocking BLE advertisement + GATT service/characteristic inspector using Arduino BLE.",
            "default_lib_deps": [],
            "hint_files": ["src/modules/ble/ble_scan.cpp", "platformio.ini"],
        },
    ),
)

_BUILT_IN_KEYWORDS: Tuple[str, ...] = tuple(
    kw for keywords, _fid in m5burner_ai._FUNCTION_TO_FEATURE for kw in keywords
)


class _StrictRedirectBlocker(urllib.request.HTTPRedirectHandler):
    """Block HTTP redirects to keep GitHub fetches inside allow-listed hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != "https" or parsed.hostname not in (
            "api.github.com",
            "raw.githubusercontent.com",
        ):
            raise urllib.error.HTTPError(newurl, code, "Redirect to unapproved host blocked", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_github_text(url: str, max_bytes: int) -> Optional[str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in (
        "api.github.com",
        "raw.githubusercontent.com",
    ):
        return None
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ESP-Firmware-Studio/1.0",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_StrictRedirectBlocker)
    try:
        with opener.open(req, timeout=GITHUB_TIMEOUT_SECONDS) as resp:
            if getattr(resp, "status", 200) >= 400:
                return None
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raw = raw[:max_bytes]
            return raw.decode("utf-8", errors="replace")
    except (OSError, urllib.error.URLError, TimeoutError, ValueError, http.client.HTTPException):
        return None


def normalize_lib_dep(spec: str) -> Optional[str]:
    """Validate and canonicalize a PlatformIO `owner/Library[@ver]` specification."""
    cleaned = " ".join(str(spec or "").strip().split())
    if not cleaned or len(cleaned) > 100:
        return None
    if not _RE_LIB_LOOSE.fullmatch(cleaned):
        return None
    if "@" not in cleaned:
        cleaned = f"{cleaned}@*"
    return cleaned if _RE_LIB_SPEC.fullmatch(cleaned) else None


def _parse_lib_deps_from_ini(ini_text: str) -> List[str]:
    libs: List[str] = []
    in_libs = False
    for raw_line in ini_text.splitlines():
        line = raw_line.split(";", 1)[0].split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("["):
            in_libs = False
            continue
        if re.match(r"^lib_deps\s*=", stripped):
            in_libs = True
            rhs = stripped.split("=", 1)[1].strip()
            if rhs:
                norm = normalize_lib_dep(rhs)
                if norm and norm not in libs:
                    libs.append(norm)
            continue
        if in_libs:
            if raw_line[0].isspace():
                norm = normalize_lib_dep(stripped)
                if norm and norm not in libs:
                    libs.append(norm)
            else:
                in_libs = False
    return libs[:12]


def is_custom_forge_needed(
    function_text: str,
    catalog: Dict[str, Any],
) -> bool:
    """Return True when `function_text` requests a capability not already mapped by a built-in module."""
    low = (function_text or "").strip().lower()
    if not low:
        return False
    # Exact built-in catalog module IDs or display names never need custom forging.
    for feat in catalog.get("features") or []:
        if low == feat["id"].lower() or low == feat["name"].lower():
            return False
    # Check custom/unlisted keywords that deserve dedicated forged modules even if
    # an overlapping word like "wifi" or "ble" appears alongside them.
    custom_signals = (
        "mquickjs",
        "elk",
        "javascript",
        "js interpreter",
        "bus pirate",
        "cc1101",
        "sub-ghz",
        "subghz",
        "ducky",
        "badusb",
        "pcap",
        "probe monitor",
        "gatt",
        "custom",
    )
    if any(sig in low for sig in custom_signals):
        return True
    for feat in catalog.get("features") or []:
        if feat["id"] in low or feat["name"].lower() in low:
            return False
    return not any(kw in low for kw in _BUILT_IN_KEYWORDS)


def make_module_slug(requested_function: str) -> str:
    """Turn arbitrary capability description into a safe `[a-z][a-z0-9_]{1,31}` C++ slug."""
    low = (requested_function or "").lower()
    # Clean friendly slugs for canonical presets
    if any(k in low for k in ("mquickjs", "elk", "javascript", "js interpreter")):
        return "js_interpreter"
    if "bus pirate" in low or "i2c/spi/uart" in low or "protocol cli" in low:
        return "bus_pirate_cli"
    if "cc1101" in low or "sub-ghz" in low or "subghz" in low:
        return "cc1101_analyzer"
    if "ducky" in low or "usb hid" in low or "badusb" in low:
        return "usb_hid_ducky"
    if any(k in low for k in ("pcap", "probe monitor", "probe sniffer", "pineap", "deauth", "handshake")):
        return "wifi_pcap_monitor"
    if "gatt" in low:
        return "ble_gatt_enum"

    raw = re.sub(r"[^a-z0-9]+", "_", low).strip("_")
    raw = re.sub(r"_+", "_", raw)
    if not raw or not raw[0].isalpha():
        raw = f"mod_{raw}" if raw else "custom_fn"
    slug = raw[:30].rstrip("_")
    if len(slug) < 2:
        slug = f"{slug}x"
    return slug if _RE_SLUG.fullmatch(slug) else "custom_fn"


def lookup_github_reference(
    requested_function: str,
    board_id: Optional[str],
    catalog: Dict[str, Any],
    *,
    explicit_github_url: Optional[str] = None,
    source_firmware_name: Optional[str] = None,
    source_author: Optional[str] = None,
    downloads: Optional[int] = None,
) -> Tuple[Dict[str, Any], List[str], List[str], List[str]]:
    """Step 1: Search M5Burner feed + OSS repos for a GitHub URL and extract tree/platformio context."""
    logs: List[str] = []
    fn_low = (requested_function or "").lower()

    chosen_ref: Optional[Dict[str, Any]] = None
    default_libs: List[str] = []
    hint_files: List[str] = []

    sanitized_explicit_gh = m5burner_ai._sanitize_github_url(explicit_github_url)
    if sanitized_explicit_gh:
        chosen_ref = {
            "name": (source_firmware_name or requested_function)[:100],
            "author": (source_author or "Community")[:60],
            "github": sanitized_explicit_gh,
            "downloads": max(0, int(downloads or 0)),
            "likes": None,
            "category": "custom",
            "description": f"Parent firmware GitHub reference for {requested_function[:120]}",
        }
        repo_lower = sanitized_explicit_gh.lower()
        for keywords, oss in _KNOWN_OSS_REFERENCES:
            if repo_lower.startswith(oss["github"].lower()) or any(k in fn_low for k in keywords):
                default_libs = list(oss.get("default_lib_deps") or [])
                hint_files = list(oss.get("hint_files") or [])
                break
        if not hint_files:
            hint_files = ["platformio.ini", "src/main.cpp"]
    else:
        # 1. Search M5Burner catalog (local cache + live feed) ranked by downloads & likes
        search_res = m5burner_ai.search_m5burner(
            q=requested_function,
            board_id=board_id,
            limit=10,
            catalog=catalog,
        )
        with_github = [it for it in search_res["items"] if it.get("github")]

        # Check if an explicit OSS template match fits even more accurately (e.g. Bruce / Bus Pirate / Evil-M5 / Marauder)
        for keywords, oss in _KNOWN_OSS_REFERENCES:
            if any(k in fn_low for k in keywords):
                # Prefer a live M5Burner entry from that repo if present so downloads/likes come from the catalog
                repo_lower = oss["github"].lower()
                matching_m5 = next(
                    (it for it in with_github if it["github"].lower().startswith(repo_lower)),
                    None,
                )
                chosen_ref = dict(matching_m5) if matching_m5 else dict(oss)
                default_libs = list(oss.get("default_lib_deps") or [])
                hint_files = list(oss.get("hint_files") or [])
                break

        if chosen_ref is None and with_github:
            chosen_ref = dict(with_github[0])
        elif chosen_ref is None:
            chosen_ref = {
                "name": "Bruce Firmware Reference",
                "author": "BruceDevices",
                "github": "https://github.com/BruceDevices/firmware",
                "downloads": 152492,
                "likes": None,
                "category": "stickc",
                "description": "Open-source ESP32 modular firmware reference architecture.",
            }
            hint_files = ["platformio.ini", "src/main.cpp"]

    gh_url = m5burner_ai._sanitize_github_url(chosen_ref.get("github"))
    logs.append(
        f"M5Burner/GitHub lookup matched '{chosen_ref.get('name')}' "
        f"({gh_url or 'cached spec'}, downloads={int(chosen_ref.get('downloads') or 0):,})"
    )

    matched_files: List[str] = []
    discovered_libs: List[str] = list(default_libs)

    m = _RE_GITHUB_REPO.fullmatch(gh_url)
    if m:
        owner, repo = m.group(1), m.group(2)
        if repo.endswith(".git"):
            repo = repo[:-4]
        clean_gh = f"https://github.com/{owner}/{repo}"
        chosen_ref["github"] = clean_gh

        # Inspect repo file tree (best-effort; non-recursive fallback for huge monorepos; offline safe)
        tree_raw = _fetch_github_text(
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD?recursive=1",
            MAX_GITHUB_TREE_BYTES,
        )
        if not tree_raw:
            tree_raw = _fetch_github_text(
                f"https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD",
                MAX_GITHUB_TREE_BYTES,
            )
        if tree_raw:
            try:
                tree_json = json.loads(tree_raw)
                tokens = [t for t in re.split(r"[^a-z0-9]+", fn_low) if len(t) >= 2]
                scored_paths: List[Tuple[int, str]] = []
                for node in tree_json.get("tree", [])[:3500]:
                    p = str(node.get("path") or "")
                    if not p.endswith((".h", ".hpp", ".cpp", ".ini")):
                        continue
                    pl = p.lower()
                    score = sum(3 for tok in tokens if tok in pl)
                    if p.endswith("platformio.ini"):
                        score += 5
                    if score > 0 or len(scored_paths) < 12:
                        scored_paths.append((score, p))
                scored_paths.sort(key=lambda x: (-x[0], x[1]))
                matched_files = [p for _s, p in scored_paths[:15]]
                logs.append(f"GitHub tree indexed {len(matched_files)} relevant C++/INI path(s) from {owner}/{repo}")
            except (json.JSONDecodeError, TypeError):
                matched_files = list(hint_files)
        else:
            matched_files = list(hint_files)
            logs.append(f"GitHub API unreachable/rate-limited; using offline repo index hints for {owner}/{repo}")

        # Fetch platformio.ini (HEAD / main / master) for upstream lib_deps
        ini_text = None
        for branch in ("HEAD", "main", "master"):
            ini_text = _fetch_github_text(
                f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/platformio.ini",
                MAX_GITHUB_INI_BYTES,
            )
            if ini_text:
                break
        if ini_text:
            parsed_libs = _parse_lib_deps_from_ini(ini_text)
            for lib in parsed_libs:
                if lib not in discovered_libs:
                    discovered_libs.append(lib)
            if parsed_libs:
                logs.append(f"Extracted {len(parsed_libs)} PlatformIO lib_deps from {owner}/{repo}/platformio.ini")
    else:
        matched_files = list(hint_files)

    return chosen_ref, matched_files, discovered_libs, logs


def validate_forged_header(code: str, slug: str) -> Optional[str]:
    """Enforce C++ header security sandbox for forged `custom_<slug>_mod.h` modules."""
    if not _RE_SLUG.fullmatch(slug):
        return None
    stripped = (code or "").strip()
    if not stripped or len(stripped) > MAX_FORGED_HEADER_BYTES:
        return None

    forbidden = (
        "/etc",
        "C:\\",
        "c:\\",
        "esp_flash_erase",
        "nvs_flash_erase",
        "esp_partition_erase_range",
        "system(",
        "popen(",
    )
    if any(bad in stripped for bad in forbidden) or re.search(
        r"\.\.(?:/|\\(?![nrtx0'\"\\]))", stripped
    ):
        return None

    # Validate #include directives strictly against safe relative/system patterns
    for m in _RE_INCLUDE.finditer(stripped):
        inc = m.group(1).strip()
        if ".." in inc or "\\" in inc:
            return None
        if inc.startswith('"'):
            inner = inc.strip('"')
            if inner not in ("device_state.h", "modules/device_state.h") and not re.fullmatch(
                r"[A-Za-z0-9_.\-]+\.h", inner
            ):
                return None
        elif inc.startswith("<"):
            inner = inc[1:-1]
            if not re.fullmatch(r"[A-Za-z0-9_./\-]+", inner):
                return None

    fname = f"custom_{slug}_mod.h"
    if ai_validator._check_balanced_preprocessor(stripped, fname) is not None:
        return None

    ns = f"custom_{slug}_mod"
    init_fn = f"init_{slug}"
    tick_fn = f"tick_{slug}"
    if f"namespace {ns}" not in stripped:
        return None
    if f"{init_fn}(" not in stripped or f"{tick_fn}(" not in stripped:
        return None

    return stripped + "\n"


def _deterministic_forged_template(
    slug: str,
    requested_function: str,
    board: Dict[str, Any],
    github_url: str,
) -> Dict[str, Any]:
    """High-reliability offline C++ header templates compatible with Arduino-ESP32 3.x/4.x."""
    macro = f"FEATURE_CUSTOM_{slug.upper()}"
    ns = f"custom_{slug}_mod"
    init_fn = f"init_{slug}"
    tick_fn = f"tick_{slug}"
    safe_list = board.get("safe_gpio") or [4, 5]
    i2c_cfg = board.get("default_i2c") if isinstance(board.get("default_i2c"), dict) else {}
    raw_sda = i2c_cfg.get("sda")
    raw_scl = i2c_cfg.get("scl")
    default_sda = int(raw_sda) if raw_sda is not None else int(safe_list[0])
    default_scl = int(raw_scl) if raw_scl is not None else int(safe_list[min(1, len(safe_list) - 1)])
    built_in = board.get("built_in_pins") if isinstance(board.get("built_in_pins"), dict) else {}
    tft_cfg = built_in.get("tft") if isinstance(built_in.get("tft"), dict) else {}
    raw_cs = tft_cfg.get("cs")
    built_in_cs = int(raw_cs) if raw_cs is not None else int(safe_list[0])

    base_slug = make_module_slug(requested_function)
    template_kind = base_slug if slug.startswith(base_slug) else slug

    if template_kind == "js_interpreter":
        code = f"""#pragma once
// Reference: {github_url or 'ESP Firmware Studio JS Engine'}
#include <Arduino.h>
#include "device_state.h"

#ifdef {macro}

namespace {ns} {{

static char g_line_buf[160];
static size_t g_line_len = 0;
static uint32_t g_last_heartbeat = 0;
static uint32_t g_eval_count = 0;

inline void eval_js_command(const char *cmd) {{
  if (!cmd || !*cmd) return;
  ++g_eval_count;
  device_state::DeviceState &st = device_state::state();
  if (strcmp(cmd, "state()") == 0 || strcmp(cmd, "print(state)") == 0) {{
    Serial.printf("[js] {{\\"board\\":\\"%s\\",\\"wifi\\":%s,\\"ap\\":%u,\\"ble\\":%u,\\"evals\\":%lu}}\\n",
                  st.board_name, st.wifi_connected ? "true" : "false",
                  static_cast<unsigned>(st.wifi_ap_count),
                  static_cast<unsigned>(st.ble_device_count),
                  static_cast<unsigned long>(g_eval_count));
    return;
  }}
  if (strncmp(cmd, "gpio.read(", 10) == 0) {{
    int pin = atoi(cmd + 10);
    Serial.printf("[js] gpio.read(%d) => %d\\n", pin, digitalRead(pin));
    return;
  }}
  if (strncmp(cmd, "led(", 4) == 0) {{
    int r = 0, g = 64, b = 32;
    sscanf(cmd + 4, "%d,%d,%d", &r, &g, &b);
    device_state::set_status_rgb(static_cast<uint8_t>(r), static_cast<uint8_t>(g), static_cast<uint8_t>(b));
    Serial.printf("[js] set_status_rgb(%d,%d,%d) ok\\n", r, g, b);
    return;
  }}
  Serial.printf("[js] eval#%lu '%s' -> undefined (built-in REPL: state(), gpio.read(pin), led(r,g,b))\\n",
                static_cast<unsigned long>(g_eval_count), cmd);
}}

inline void {init_fn}() {{
  Serial.println(F("[{ns}] JS REPL ready (state(), gpio.read(pin), led(r,g,b))"));
  g_last_heartbeat = millis();
}}

inline void {tick_fn}() {{
  while (Serial.available() > 0) {{
    char c = static_cast<char>(Serial.read());
    if (c == '\\n' || c == '\\r') {{
      g_line_buf[g_line_len] = '\\0';
      if (g_line_len > 0) eval_js_command(g_line_buf);
      g_line_len = 0;
    }} else if (g_line_len + 1 < sizeof(g_line_buf)) {{
      g_line_buf[g_line_len++] = c;
    }}
  }}
  uint32_t now = millis();
  if (now - g_last_heartbeat >= 10000UL) {{
    g_last_heartbeat = now;
    Serial.printf("[{ns}] VM heartbeat freeHeap=%lu evals=%lu\\n",
                  static_cast<unsigned long>(ESP.getFreeHeap()),
                  static_cast<unsigned long>(g_eval_count));
  }}
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Lightweight non-blocking embedded JS command & GPIO REPL.",
        }

    if template_kind == "bus_pirate_cli":
        code = f"""#pragma once
// Reference: {github_url or 'ESP32 Bus Pirate'}
#include <Arduino.h>
#include <Wire.h>
#include "device_state.h"

#ifdef {macro}

namespace {ns} {{

static bool g_i2c_ready = false;
static char g_cmd_buf[96];
static size_t g_cmd_len = 0;
static uint32_t g_last_banner = 0;

inline void scan_i2c_bus() {{
  if (!g_i2c_ready) {{
    Wire.begin({int(default_sda)}, {int(default_scl)});
    g_i2c_ready = true;
  }}
  uint8_t found = 0;
  Serial.printf("[bus_pirate] Scanning I2C SDA=%d SCL=%d\\n", {int(default_sda)}, {int(default_scl)});
  for (uint8_t addr = 1; addr < 127; ++addr) {{
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {{
      Serial.printf("[bus_pirate] I2C ACK @ 0x%02X\\n", addr);
      ++found;
    }}
  }}
  Serial.printf("[bus_pirate] Scan complete: %u device(s)\\n", found);
}}

inline void handle_cli_cmd(const char *cmd) {{
  if (!cmd || !*cmd) return;
  if (strcmp(cmd, "i2c") == 0 || strcmp(cmd, "scan") == 0) {{
    scan_i2c_bus();
  }} else if (strcmp(cmd, "help") == 0) {{
    Serial.println(F("[bus_pirate] Commands: i2c | scan | status | help"));
  }} else {{
    device_state::DeviceState &st = device_state::state();
    Serial.printf("[bus_pirate] board=%s cmd='%s' heap=%lu\\n",
                  st.board_name, cmd, static_cast<unsigned long>(ESP.getFreeHeap()));
  }}
}}

inline void {init_fn}() {{
  Wire.begin({int(default_sda)}, {int(default_scl)});
  g_i2c_ready = true;
  g_last_banner = millis();
  Serial.printf("[{ns}] Bus Pirate CLI ready (I2C %d/%d). Type 'help' or 'scan'.\\n",
                {int(default_sda)}, {int(default_scl)});
}}

inline void {tick_fn}() {{
  while (Serial.available() > 0) {{
    char c = static_cast<char>(Serial.read());
    if (c == '\\n' || c == '\\r') {{
      g_cmd_buf[g_cmd_len] = '\\0';
      if (g_cmd_len > 0) handle_cli_cmd(g_cmd_buf);
      g_cmd_len = 0;
    }} else if (g_cmd_len + 1 < sizeof(g_cmd_buf)) {{
      g_cmd_buf[g_cmd_len++] = c;
    }}
  }}
  uint32_t now = millis();
  if (now - g_last_banner >= 15000UL) {{
    g_last_banner = now;
    Serial.println(F("[bus_pirate] CLI idle (I2C/SPI/UART ready)"));
  }}
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Interactive Bus Pirate style I2C/SPI/UART Serial probe CLI.",
        }

    if template_kind == "cc1101_analyzer":
        code = f"""#pragma once
// Reference: {github_url or 'CC1101 Sub-GHz Analyzer'}
#include <Arduino.h>
#include <SPI.h>
#include "device_state.h"

#ifdef {macro}

namespace {ns} {{

static uint32_t g_last_sweep = 0;
static size_t g_band_idx = 0;
static constexpr float kSubGhzBandsMhz[] = {{ 315.0f, 433.92f, 868.30f, 915.00f }};

inline void {init_fn}() {{
  pinMode({int(built_in_cs)}, OUTPUT);
  digitalWrite({int(built_in_cs)}, HIGH);
  SPI.begin();
  g_last_sweep = millis();
  Serial.printf("[{ns}] CC1101 Sub-GHz analyzer armed (CS=GPIO%d)\\n", {int(built_in_cs)});
}}

inline void {tick_fn}() {{
  uint32_t now = millis();
  if (now - g_last_sweep < 2500UL) return;
  g_last_sweep = now;
  float freq = kSubGhzBandsMhz[g_band_idx];
  g_band_idx = (g_band_idx + 1) % 4;
  // Probe MARCSTATE / VERSION status byte non-destructively over SPI bus
  SPI.beginTransaction(SPISettings(4000000, MSBFIRST, SPI_MODE0));
  digitalWrite({int(built_in_cs)}, LOW);
  uint8_t status_byte = SPI.transfer(0xF1);
  digitalWrite({int(built_in_cs)}, HIGH);
  SPI.endTransaction();
  Serial.printf("[cc1101] freq=%.2f MHz spi_status=0x%02X\\n", static_cast<double>(freq), status_byte);
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Sub-GHz CC1101 SPI band sweep & carrier register monitor.",
        }

    if template_kind == "usb_hid_ducky":
        hid_guard = f"CUSTOM_HID_USB_ACTIVE_{slug.upper()}"
        code = f"""#pragma once
// Reference: {github_url or 'USB HID DuckyScript Runner'}
#include <Arduino.h>
#include "device_state.h"

#ifdef {macro}

#if defined(ARDUINO_USB_MODE) && ARDUINO_USB_MODE && !defined(ARDUINO_ESP32C3_DEV) && (defined(CONFIG_IDF_TARGET_ESP32S2) || defined(CONFIG_IDF_TARGET_ESP32S3))
  #if defined(__has_include) && __has_include(<USBHIDKeyboard.h>)
    #include <USB.h>
    #include <USBHIDKeyboard.h>
    #define {hid_guard} 1
  #endif
#endif

namespace {ns} {{

static uint32_t g_last_tick = 0;
#ifdef {hid_guard}
static USBHIDKeyboard g_kbd;
#endif

inline void execute_ducky_line(const char *line) {{
  if (!line || !*line) return;
  if (strncmp(line, "STRING ", 7) == 0) {{
#ifdef {hid_guard}
    g_kbd.print(line + 7);
#else
    Serial.printf("[ducky-dryrun] STRING %s\\n", line + 7);
#endif
  }} else {{
    Serial.printf("[ducky] parsed cmd: %s\\n", line);
  }}
}}

inline void {init_fn}() {{
#ifdef {hid_guard}
  g_kbd.begin();
  USB.begin();
  Serial.println(F("[{ns}] Native USB HID DuckyScript engine active"));
#else
  Serial.println(F("[{ns}] DuckyScript parser active (UART dry-run; native USB-OTG absent on target)"));
#endif
  g_last_tick = millis();
}}

inline void {tick_fn}() {{
  uint32_t now = millis();
  if (now - g_last_tick < 12000UL) return;
  g_last_tick = now;
  execute_ducky_line("STRING ESP-Studio-HID-Ready");
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Native USB HID DuckyScript parser & safe dry-run engine.",
        }

    if template_kind == "wifi_pcap_monitor":
        wifi_guard = f"CUSTOM_PCAP_WIFI_OK_{slug.upper()}"
        code = f"""#pragma once
// Reference: {github_url or 'Wi-Fi Probe & PCAP Monitor'}
#include <Arduino.h>
#include "device_state.h"

#if defined(ESP32) && !defined(CONFIG_IDF_TARGET_ESP32H2) && !defined(CONFIG_IDF_TARGET_ESP32P4)
  #include <WiFi.h>
  #include <esp_wifi.h>
  #define {wifi_guard} 1
#endif

#ifdef {macro}

namespace {ns} {{

static volatile uint32_t g_mgmt_frames = 0;
static uint8_t g_channel = 1;
static uint32_t g_last_hop = 0;

#ifdef {wifi_guard}
static inline void IRAM_ATTR on_promisc_rx(void *buf, wifi_promiscuous_pkt_type_t type) {{
  (void)buf;
  if (type == WIFI_PKT_MGMT) {{
    g_mgmt_frames = g_mgmt_frames + 1;
  }}
}}
#endif

inline void {init_fn}() {{
  g_last_hop = millis();
#ifdef {wifi_guard}
  WiFi.enableSTA(true);
  esp_wifi_set_promiscuous(true);
  esp_wifi_set_promiscuous_rx_cb(&on_promisc_rx);
  Serial.println(F("[{ns}] Wi-Fi PCAP management frame monitor active"));
#else
  Serial.println(F("[{ns}] Wi-Fi radio unsupported on this chip"));
#endif
}}

inline void {tick_fn}() {{
  uint32_t now = millis();
  if (now - g_last_hop < 2000UL) return;
  g_last_hop = now;
#ifdef {wifi_guard}
  if ((WiFi.getMode() & WIFI_MODE_AP) == 0) {{
    g_channel = (g_channel % 11) + 1;
    esp_wifi_set_channel(g_channel, WIFI_SECOND_CHAN_NONE);
  }}
  Serial.printf("[pcap] ch=%u mgmt_frames=%lu\\n",
                g_channel, static_cast<unsigned long>(g_mgmt_frames));
#endif
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Authorized IEEE 802.11 management/probe frame counter with channel hop.",
        }

    if template_kind == "ble_gatt_enum":
        ble_guard = f"CUSTOM_BLE_GATT_OK_{slug.upper()}"
        code = f"""#pragma once
// Reference: {github_url or 'BLE GATT Service Enumerator'}
#include <Arduino.h>
#include "device_state.h"

#if defined(ESP32) && !defined(ESP8266) && !defined(CONFIG_IDF_TARGET_ESP32S2) && !defined(CONFIG_IDF_TARGET_ESP32P4)
  #include <BLE.h>
  #define {ble_guard} 1
#endif

#ifdef {macro}

namespace {ns} {{

static uint32_t g_last_scan = 0;
static uint32_t g_seen_devices = 0;

inline void {init_fn}() {{
  g_last_scan = millis();
#ifdef {ble_guard}
  BTStatus st = BLE.begin("");
  Serial.printf("[{ns}] BLE GATT enumerator ready (status=%d)\\n", static_cast<int>(st));
#else
  Serial.println(F("[{ns}] BLE radio unavailable on target SoC"));
#endif
}}

inline void {tick_fn}() {{
  uint32_t now = millis();
  if (now - g_last_scan < 8000UL) return;
  g_last_scan = now;
#ifdef {ble_guard}
  BLEScan scanner = BLE.getScan();
  if (scanner && !scanner.isScanning()) {{
    BLEScan::Results res = scanner.getResults();
    g_seen_devices = static_cast<uint32_t>(res.size());
    device_state::state().ble_device_count = static_cast<uint16_t>(g_seen_devices);
    scanner.clearResults();
    scanner.setActiveScan(true);
    scanner.start(2000, false);
  }}
  Serial.printf("[ble_gatt] cached_devices=%lu heap=%lu\\n",
                static_cast<unsigned long>(g_seen_devices),
                static_cast<unsigned long>(ESP.getFreeHeap()));
#endif
}}

}}  // namespace {ns}

#endif
"""
        return {
            "code": code,
            "lib_deps": [],
            "description": "Non-blocking BLE advertisement & GATT service inspector.",
        }

    # Generic clean custom driver (BLE GATT enumerator / arbitrary custom feature)
    safe_title = re.sub(r"[^A-Za-z0-9 _\-/+#().]", "", requested_function)[:80]
    code = f"""#pragma once
// Forged custom module for: {safe_title}
// Reference: {github_url or 'ESP Firmware Studio'}
#include <Arduino.h>
#include "device_state.h"

#ifdef {macro}

namespace {ns} {{

static uint32_t g_last_tick = 0;
static uint32_t g_cycle = 0;

inline void {init_fn}() {{
  g_last_tick = millis();
  device_state::set_status_rgb(0, 128, 160);
  Serial.println(F("[{ns}] Initialized custom capability: {safe_title}"));
}}

inline void {tick_fn}() {{
  uint32_t now = millis();
  if (now - g_last_tick < 5000UL) return;
  g_last_tick = now;
  ++g_cycle;
  device_state::DeviceState &st = device_state::state();
  Serial.printf("[{ns}] tick=%lu board=%s heap=%lu wifi=%u\\n",
                static_cast<unsigned long>(g_cycle),
                st.board_name,
                static_cast<unsigned long>(ESP.getFreeHeap()),
                st.wifi_connected ? 1U : 0U);
}}

}}  // namespace {ns}

#endif
"""
    return {
        "code": code,
        "lib_deps": [],
        "description": f"Custom forged module for '{safe_title}'.",
    }


def _extract_json_block(raw_text: str) -> Optional[Dict[str, Any]]:
    cleaned = (raw_text or "").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(cleaned[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def synthesize_custom_module(
    *,
    requested_function: str,
    board: Dict[str, Any],
    github_ref: Dict[str, Any],
    github_files: Sequence[str],
    discovered_libs: Sequence[str],
    custom_rule_prompt: Optional[str] = None,
    creds: Optional[ai_validator.AiCredentials] = None,
    slug_override: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Step 2: Synthesize standalone `custom_<slug>_mod.h` + validated `lib_deps`."""
    slug = (
        slug_override
        if (slug_override and _RE_SLUG.fullmatch(slug_override))
        else make_module_slug(requested_function)
    )
    macro = f"FEATURE_CUSTOM_{slug.upper()}"
    ns = f"custom_{slug}_mod"
    init_fn = f"init_{slug}"
    tick_fn = f"tick_{slug}"
    logs: List[str] = []
    clean_gh_url = re.sub(r"[\r\n]+", " ", str(github_ref.get("github") or "")).strip()

    fallback = _deterministic_forged_template(
        slug, requested_function, board, clean_gh_url
    )
    libs: List[str] = []
    for raw in list(discovered_libs) + list(fallback.get("lib_deps") or []):
        norm = normalize_lib_dep(raw)
        if norm and norm not in libs:
            libs.append(norm)

    code = fallback["code"]
    description = fallback["description"]
    ai_used = False

    if creds is not None:
        system_prompt = (
            "You are a senior Embedded C++17 / PlatformIO ESP32 firmware engineer. "
            "Synthesize ONE self-contained header-only Arduino/ESP32 driver `custom_<slug>_mod.h`. "
            "Return ONLY valid JSON: "
            '{"header_code": "...", "lib_deps": ["owner/Lib@^1.0.0"], "description": "..."}. '
            "Strict requirements:\n"
            f"- Wrap inside `#pragma once`, `#include <Arduino.h>`, `#include \"device_state.h\"`, `#ifdef {macro}` .. `#endif`.\n"
            f"- Define `namespace {ns} {{ inline void {init_fn}() {{...}} inline void {tick_fn}() {{...}} }}`.\n"
            "- Must be non-blocking in tick (use `millis()`, never `while(true)` or long `delay()`).\n"
            "- Must compile on Arduino-ESP32 3.x/4.x (no deprecated `ledcSetup`, use safe GPIOs only).\n"
            "- Never emit `..`, filesystem paths, or `system()`/`esp_flash_erase`."
        )
        user_ctx = {
            "requested_function": requested_function[:240],
            "custom_rule_prompt": (custom_rule_prompt or "")[:600],
            "slug": slug,
            "macro": macro,
            "namespace": ns,
            "init_function": init_fn,
            "tick_function": tick_fn,
            "board": {
                "board_id": board["board_id"],
                "chip_family": board["chip_family"],
                "safe_gpio": board.get("safe_gpio", []),
                "blocked_strapping_gpio": board.get("blocked_strapping_gpio", []),
                "built_in_pins": board.get("built_in_pins", {}),
            },
            "github_reference": {
                "name": github_ref.get("name"),
                "github": github_ref.get("github"),
                "matched_files": list(github_files[:15]),
                "repo_lib_deps": libs,
            },
        }
        try:
            reply = ai_validator.post_ai_chat(
                creds, system_prompt, json.dumps(user_ctx, indent=2), max_tokens=2048
            )
            parsed = _extract_json_block(reply)
            if parsed and isinstance(parsed.get("header_code"), str):
                validated = validate_forged_header(parsed["header_code"], slug)
                if validated is not None:
                    code = validated
                    ai_used = True
                    if isinstance(parsed.get("description"), str) and parsed["description"].strip():
                        description = parsed["description"].strip()[:240]
                    raw_ai_libs = parsed.get("lib_deps")
                    if isinstance(raw_ai_libs, list):
                        clean_ai_libs: List[str] = []
                        for item in raw_ai_libs:
                            norm = normalize_lib_dep(str(item))
                            if norm and norm not in clean_ai_libs:
                                clean_ai_libs.append(norm)
                        libs = clean_ai_libs
                    logs.append(f"AI ({creds.provider}/{creds.model}) synthesized custom_{slug}_mod.h")
                else:
                    logs.append(f"AI output failed C++ sandbox checks; using safe reference driver for {slug}")
            else:
                logs.append("AI did not return valid JSON; using safe reference driver")
        except ValueError as exc:
            logs.append(f"AI synthesis fallback triggered ({exc})")
    else:
        logs.append(f"Deterministic OSS forge built custom_{slug}_mod.h using {clean_gh_url or 'local specs'}")

    final_validated = validate_forged_header(code, slug)
    if final_validated is None:
        final_validated = validate_forged_header(fallback["code"], slug) or fallback["code"]
        libs = list(fallback.get("lib_deps") or [])

    logs.append(
        f"[forge] Generated src/modules/custom_{slug}_mod.h (ref: {clean_gh_url or 'cached'})"
    )

    return (
        {
            "slug": slug,
            "feature_id": f"custom_{slug}",
            "name": requested_function[:80].strip() or f"Custom {slug}",
            "flag": macro,
            "filename": f"custom_{slug}_mod.h",
            "module_relpath": f"modules/custom_{slug}_mod.h",
            "namespace": ns,
            "init_fn": init_fn,
            "tick_fn": tick_fn,
            "code": final_validated,
            "lib_deps": libs,
            "description": description,
            "github_url": clean_gh_url,
            "github_reference": github_ref,
            "github_files": list(github_files),
            "ai_used": ai_used,
        },
        logs,
    )


def _attempt_self_heal(
    *,
    module: Dict[str, Any],
    error_log: str,
    attempt: int,
    board: Dict[str, Any],
    creds: Optional[ai_validator.AiCredentials],
) -> Tuple[Dict[str, Any], str]:
    """Repair compiler errors or incompatible lib_deps across self-healing retries."""
    slug = module["slug"]
    ns = module["namespace"]
    init_fn = module["init_fn"]
    tick_fn = module["tick_fn"]
    macro = module["flag"]

    if creds is not None:
        repair_sys = (
            "You are repairing a PlatformIO Arduino-ESP32 C++ header that failed to compile. "
            "Fix EVERY compiler/linker/library error shown in stderr while preserving the exact "
            f"macro `{macro}`, `namespace {ns}`, `inline void {init_fn}()`, and `inline void {tick_fn}()`. "
            'Return ONLY valid JSON: {"header_code": "...", "lib_deps": [...], "fix_note": "..."}.'
        )
        repair_user = json.dumps(
            {
                "board_id": board["board_id"],
                "chip_family": board["chip_family"],
                "attempt": attempt,
                "current_lib_deps": module["lib_deps"],
                "current_header_code": module["code"][:12000],
                "platformio_error_log": error_log[-2500:],
            },
            indent=2,
        )
        try:
            reply = ai_validator.post_ai_chat(creds, repair_sys, repair_user, max_tokens=2048)
            parsed = _extract_json_block(reply)
            if parsed and isinstance(parsed.get("header_code"), str):
                fixed = validate_forged_header(parsed["header_code"], slug)
                if fixed is not None:
                    new_libs = list(module["lib_deps"])
                    if isinstance(parsed.get("lib_deps"), list):
                        new_libs = [
                            n for x in parsed["lib_deps"] if (n := normalize_lib_dep(str(x))) is not None
                        ]
                    note = str(parsed.get("fix_note") or "AI applied compiler fix")[:180]
                    return {**module, "code": fixed, "lib_deps": new_libs}, note
        except ValueError:
            pass

    # Deterministic self-healing fallback: prune failing third-party deps & repair core header
    fallback = _deterministic_forged_template(
        slug, module.get("name") or slug, board, module.get("github_url") or ""
    )
    if module["lib_deps"]:
        return (
            {**module, "code": fallback["code"], "lib_deps": []},
            f"Attempt {attempt}: stripped failing external lib_deps {module['lib_deps']} -> clean Arduino Core template",
        )
    return (
        {**module, "code": fallback["code"], "lib_deps": []},
        f"Attempt {attempt}: reverted to verified safe Arduino-ESP32 Core fallback",
    )


def forge_compile_and_heal(
    *,
    compile_fn: Callable[..., Tuple[str, Dict[str, Any]]],
    resolved: Any,
    catalog: Dict[str, Any],
    forged_module: Dict[str, Any],
    custom_header_source: Optional[str] = None,
    creds: Optional[ai_validator.AiCredentials] = None,
    max_retries: int = MAX_SELF_HEAL_RETRIES,
    on_progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    emit: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Tuple[str, Dict[str, Any], Dict[str, Any], List[str]]:
    """Step 3: Compile & QEMU-verify forged module with up to 3 self-healing retries."""
    retries = max(0, min(int(max_retries), MAX_SELF_HEAL_RETRIES))
    current = dict(forged_module)
    repair_logs: List[str] = []
    last_exc: Optional[Exception] = None

    for attempt in range(1, retries + 2):
        try:
            if emit:
                emit({
                    "type": "forge_attempt",
                    "attempt": attempt,
                    "max_attempts": retries + 1,
                    "slug": current["slug"],
                    "lib_deps": current["lib_deps"],
                })
            job_id, simulation = compile_fn(
                resolved,
                catalog,
                custom_header_source=custom_header_source,
                forged_modules=[current],
                on_progress=on_progress,
            )
            repair_logs.append(
                f"Attempt {attempt}/{retries + 1}: pio compile + QEMU verified custom_{current['slug']}_mod.h"
            )
            current["attempts"] = attempt
            current["repair_logs"] = repair_logs
            return job_id, simulation, current, repair_logs
        except Exception as exc:  # BuildFailure or test stub error
            last_exc = exc
            err_msg = getattr(exc, "log", None) or str(exc)
            repair_logs.append(f"Attempt {attempt}/{retries + 1} failed: {str(exc)[:140]}")
            if attempt > retries:
                break
            current, fix_note = _attempt_self_heal(
                module=current,
                error_log=err_msg,
                attempt=attempt,
                board=resolved.board,
                creds=creds,
            )
            repair_logs.append(f"Self-heal repair #{attempt}: {fix_note}")
            if emit:
                emit({
                    "type": "forge_heal",
                    "attempt": attempt,
                    "note": fix_note,
                    "slug": current["slug"],
                })

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Self-healing forge exited without result")


def forge_compile_and_heal_many(
    *,
    compile_fn: Callable[..., Tuple[str, Dict[str, Any]]],
    resolved: Any,
    catalog: Dict[str, Any],
    forged_modules: Sequence[Dict[str, Any]],
    custom_header_source: Optional[str] = None,
    creds: Optional[ai_validator.AiCredentials] = None,
    max_retries: int = MAX_SELF_HEAL_RETRIES,
    on_progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    emit: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]], List[str]]:
    """Compile & QEMU-verify one or more forged modules together with up to 3 self-healing retries."""
    retries = max(0, min(int(max_retries), MAX_SELF_HEAL_RETRIES))
    current_list: List[Dict[str, Any]] = [dict(m) for m in forged_modules]
    repair_logs: List[str] = []
    last_exc: Optional[Exception] = None

    for attempt in range(1, retries + 2):
        try:
            if emit:
                emit({
                    "type": "forge_attempt",
                    "attempt": attempt,
                    "max_attempts": retries + 1,
                    "slug": ",".join(m["slug"] for m in current_list),
                    "lib_deps": [lib for m in current_list for lib in (m.get("lib_deps") or [])],
                })
            job_id, simulation = compile_fn(
                resolved,
                catalog,
                custom_header_source=custom_header_source,
                forged_modules=current_list,
                on_progress=on_progress,
            )
            slugs_str = ", ".join(f"custom_{m['slug']}_mod.h" for m in current_list)
            repair_logs.append(
                f"Attempt {attempt}/{retries + 1}: pio compile + QEMU verified {slugs_str}"
            )
            healed_out: List[Dict[str, Any]] = []
            for m in current_list:
                m_copy = dict(m)
                m_copy["attempts"] = attempt
                m_copy["repair_logs"] = list(repair_logs)
                healed_out.append(m_copy)
            return job_id, simulation, healed_out, repair_logs
        except Exception as exc:  # BuildFailure or test stub error
            last_exc = exc
            err_msg = getattr(exc, "log", None) or str(exc)
            repair_logs.append(f"Attempt {attempt}/{retries + 1} failed: {str(exc)[:140]}")
            if attempt > retries:
                break

            # Heal any module implicated in the error log, or all modules with external deps/AI code.
            next_list: List[Dict[str, Any]] = []
            for mod in current_list:
                slug = mod["slug"]
                implicated = (
                    len(current_list) == 1
                    or slug in err_msg
                    or bool(mod.get("lib_deps"))
                    or bool(mod.get("ai_used"))
                    or attempt >= 2
                )
                if implicated:
                    healed_mod, fix_note = _attempt_self_heal(
                        module=mod,
                        error_log=err_msg,
                        attempt=attempt,
                        board=resolved.board,
                        creds=creds,
                    )
                    next_list.append(healed_mod)
                    repair_logs.append(f"Self-heal repair #{attempt} ({slug}): {fix_note}")
                    if emit:
                        emit({
                            "type": "forge_heal",
                            "attempt": attempt,
                            "note": fix_note,
                            "slug": slug,
                        })
                else:
                    next_list.append(mod)
            current_list = next_list

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Self-healing forge exited without result")


def inject_module_into_main(main_cpp_src: str, module: Dict[str, Any]) -> str:
    """Safely insert #include, init_<slug>(), and tick_<slug>() guards into main.cpp."""
    macro = module["flag"]
    relpath = module.get("module_relpath") or f"modules/custom_{module['slug']}_mod.h"
    ns = module["namespace"]
    init_fn = module["init_fn"]
    tick_fn = module["tick_fn"]

    out = main_cpp_src
    inc_line = f'#ifdef {macro}\n  #include "{relpath}"\n#endif'
    if relpath not in out:
        anchor = '#include "modules/device_state.h"'
        if anchor in out:
            out = out.replace(anchor, f"{anchor}\n\n{inc_line}", 1)
        else:
            out = f"{inc_line}\n{out}"

    setup_call = f"  #ifdef {macro}\n    {ns}::{init_fn}();\n  #endif"
    if f"{ns}::{init_fn}()" not in out:
        setup_anchor = '  Serial.println(F("=== setup complete ==="));'
        if setup_anchor in out:
            out = out.replace(setup_anchor, f"{setup_call}\n\n{setup_anchor}", 1)

    loop_call = f"  #ifdef {macro}\n    {ns}::{tick_fn}();\n  #endif"
    if f"{ns}::{tick_fn}()" not in out:
        loop_anchor = "  delay(2);  // yield to the Wi-Fi/BLE/OTA stacks"
        if loop_anchor in out:
            out = out.replace(loop_anchor, f"{loop_call}\n\n{loop_anchor}", 1)

    return out
