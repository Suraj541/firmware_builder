"""backend/m5burner_splitter.py -- M5Burner Firmware Function Splitter & Cross-Firmware Merger.

Implements:
  1. Granular Firmware Splitting (`split_multiple_firmwares`):
     Given one or more M5Burner firmware IDs or metadata entries (from
     `backend/m5burner_cache.json` or live M5Burner feed), parses each firmware's
     description, GitHub URL, and category (using deterministic extraction +
     curated family decomposition + optional AI enrichment via X-AI-* headers)
     into individual, toggleable sub-functions.
     Each split function reports:
       - func_id, source_fid, source_firmware_name, source_author, source_github, downloads
       - function_name, category, description, estimated_flash_kb
       - mapped_module_id (if already in features_catalog.json) OR forge_spec (if forged via ai_module_forge.py)
  2. Cross-Firmware Merge Support (`prepare_merged_selection`):
     Maps catalog-backed functions to their existing `#ifdef` modules with
     auto-filled safe GPIO/service defaults, and prepares custom/unlisted
     functions for synthesis via `ai_module_forge.py` anchored on each
     parent firmware's GitHub repository URL.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import ai_module_forge
import ai_validator
import m5burner_ai

logger = logging.getLogger("firmware.m5burner_splitter")

router = APIRouter()

MAX_SPLIT_FIRMWARES = 12
MAX_SELECTED_MERGE_FUNCTIONS = 24
MAX_FUNCTIONS_PER_FIRMWARE = 12

_UNSUPPORTED_FALLBACK: Dict[str, frozenset[str]] = {
    "ESP32-S2": frozenset({"ble_beacon"}),
    "ESP32-H2": frozenset({"wifi", "captive_portal", "mqtt", "http_webhook", "websocket", "ota", "esp_now", "espnow_mesh", "web_portal"}),
    "ESP32-P4": frozenset({"wifi", "captive_portal", "mqtt", "http_webhook", "websocket", "ota", "esp_now", "espnow_mesh", "ble_beacon", "net_scanner", "web_portal"}),
    "ESP8266": frozenset({"ble_beacon", "esp_now", "espnow_mesh", "m5_unified", "net_scanner"}),
}

_CATALOG_LOADER: Optional[Callable[[], Dict[str, Any]]] = None
_BOARD_RESOLVER: Optional[Callable[[str, Dict[str, Any]], Optional[Dict[str, Any]]]] = None
_UNSUPPORTED_BY_CHIP: Dict[str, frozenset[str]] = _UNSUPPORTED_FALLBACK


def configure_catalog_hooks(
    *,
    load_catalog: Callable[[], Dict[str, Any]],
    resolve_board: Callable[[str, Dict[str, Any]], Optional[Dict[str, Any]]],
    unsupported_by_chip: Dict[str, frozenset[str]],
) -> None:
    """Register compiler.py's live catalog loader, board resolver, and chip compatibility table."""
    global _CATALOG_LOADER, _BOARD_RESOLVER, _UNSUPPORTED_BY_CHIP
    _CATALOG_LOADER = load_catalog
    _BOARD_RESOLVER = resolve_board
    _UNSUPPORTED_BY_CHIP = unsupported_by_chip


def _get_catalog() -> Dict[str, Any]:
    if _CATALOG_LOADER is not None:
        return _CATALOG_LOADER()
    cat_path = ai_validator.PROJECT_ROOT / "features_catalog.json"
    return json.loads(cat_path.read_text(encoding="utf-8"))


def _resolve_board(board_id: str, catalog: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if _BOARD_RESOLVER is not None:
        return _BOARD_RESOLVER(board_id, catalog)
    return (catalog.get("boards") or {}).get(board_id)


class FirmwareEntryInput(BaseModel):
    """Normalized inline M5Burner firmware entry passed to split-functions."""

    model_config = ConfigDict(extra="ignore")

    fid: Optional[str] = Field(default=None, max_length=64)
    name: Optional[str] = Field(default=None, max_length=120)
    author: Optional[str] = Field(default=None, max_length=60)
    category: Optional[str] = Field(default=None, max_length=40)
    description: Optional[str] = Field(default=None, max_length=500)
    github: Optional[str] = Field(default=None, max_length=240)
    downloads: Optional[int] = Field(default=0, ge=0)
    likes: Optional[int] = Field(default=None, ge=0)
    tags: List[str] = Field(default_factory=list, max_length=12)
    version: Optional[str] = Field(default=None, max_length=32)


class SplitFunctionsRequest(BaseModel):
    """Request payload for POST /api/m5burner/split-functions."""

    model_config = ConfigDict(extra="forbid")

    firmware_ids: List[str] = Field(default_factory=list, max_length=MAX_SPLIT_FIRMWARES)
    firmwares: List[FirmwareEntryInput] = Field(default_factory=list, max_length=MAX_SPLIT_FIRMWARES)
    board_id: Optional[str] = Field(default=None, max_length=64)


class SelectedSplitFunctionInput(BaseModel):
    """A single cherry-picked function selected from a split M5Burner firmware."""

    model_config = ConfigDict(extra="ignore")

    func_id: str = Field(..., min_length=1, max_length=80)
    function_name: str = Field(..., min_length=1, max_length=120)
    source_fid: Optional[str] = Field(default=None, max_length=64)
    source_firmware_name: Optional[str] = Field(default=None, max_length=120)
    source_author: Optional[str] = Field(default=None, max_length=60)
    source_github: Optional[str] = Field(default=None, max_length=240)
    downloads: Optional[int] = Field(default=0, ge=0)
    category: Optional[str] = Field(default=None, max_length=40)
    estimated_flash_kb: Optional[int] = Field(default=None, ge=1, le=2048)
    mapped_module_id: Optional[str] = Field(default=None, max_length=64)
    forge_spec: Optional[Dict[str, Any]] = Field(default=None)

# Conservative KB estimates per catalog feature (aligned with frontend Studio & ai_validator).
_CATALOG_EST_KB: Dict[str, int] = {
    "wifi": 68,
    "ble_beacon": 48,
    "esp_now": 20,
    "captive_portal": 65,
    "mqtt": 45,
    "http_webhook": 45,
    "websocket": 40,
    "dht22": 18,
    "bme280": 24,
    "mpu6050": 22,
    "ultrasonic": 14,
    "relay": 12,
    "servo": 19,
    "neopixel": 16,
    "oled": 52,
    "tft": 64,
    "ota": 42,
    "deep_sleep": 10,
    "sd_logger": 36,
    "m5_unified": 98,
    "net_scanner": 74,
    "ir_remote": 56,
    "espnow_mesh": 34,
    "lora_radio": 72,
    "web_portal": 84,
    "usb_hid": 18,
}


def _spec(
    *,
    function_name: str,
    category: str,
    estimated_flash_kb: int,
    description: str,
    mapped_module_id: Optional[str] = None,
    forge_slug: Optional[str] = None,
    suggested_lib_deps: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    return {
        "function_name": function_name,
        "category": category,
        "estimated_flash_kb": estimated_flash_kb,
        "description": description,
        "mapped_module_id": mapped_module_id,
        "forge_slug": forge_slug,
        "suggested_lib_deps": list(suggested_lib_deps or ()),
    }


# Curated multi-tool firmware capability decompositions (matched by repo owner/name or firmware family).
_FAMILY_PROFILES: Tuple[Tuple[Tuple[str, ...], Tuple[Dict[str, Any], ...]], ...] = (
    (
        ("brucedevices/firmware", "pr3y/bruce", "bruce"),
        (
            _spec(
                function_name="TV B-Gone & Universal IR Blast",
                category="IR & RF",
                estimated_flash_kb=56,
                description="NEC/Sony/Samsung IR power-off blasts and universal remote transmission.",
                mapped_module_id="ir_remote",
            ),
            _spec(
                function_name="802.11 Beacon / Probe Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=36,
                description="Promiscuous Wi-Fi management frame & probe request monitor with channel hop.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="BLE Spam / Swift Pair",
                category="BLE",
                estimated_flash_kb=48,
                description="Configurable BLE advertisement & manufacturer beacon broadcaster.",
                mapped_module_id="ble_beacon",
            ),
            _spec(
                function_name="Wi-Fi & BLE Diagnostic Scanner",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Non-blocking Wi-Fi AP RSSI/channel scan and BLE device discovery.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="Captive Evil Portal",
                category="Wi-Fi",
                estimated_flash_kb=65,
                description="DNS-hijack SoftAP portal for local authorization & setup workflows.",
                mapped_module_id="captive_portal",
            ),
            _spec(
                function_name="WebUI LittleFS File Portal",
                category="Web & Storage",
                estimated_flash_kb=84,
                description="Browser dashboard and LittleFS drag-and-drop file manager.",
                mapped_module_id="web_portal",
            ),
            _spec(
                function_name="Sub-GHz CC1101 RF Spectrum Analyzer",
                category="IR & RF",
                estimated_flash_kb=42,
                description="SPI CC1101 315/433/868/915 MHz RSSI sweep and carrier probe.",
                forge_slug="cc1101_analyzer",
                suggested_lib_deps=["jgromes/RadioLib@^8.0.0"],
            ),
            _spec(
                function_name="mQuickJS Script Engine",
                category="Scripts & CLI",
                estimated_flash_kb=38,
                description="Embedded JS REPL for state inspection, GPIO reads, and RGB control.",
                forge_slug="js_interpreter",
            ),
            _spec(
                function_name="LoRa / NRF24 Sub-GHz Telemetry",
                category="Mesh & LoRa",
                estimated_flash_kb=72,
                description="SX1262/SX1276 RadioLib packet transceiver for long-range telemetry.",
                mapped_module_id="lora_radio",
            ),
            _spec(
                function_name="BadUSB / HID Script Engine",
                category="HID & Scripts",
                estimated_flash_kb=28,
                description="USB-OTG HID DuckyScript parser with safe UART dry-run fallback.",
                forge_slug="usb_hid_ducky",
            ),
            _spec(
                function_name="M5Unified Display & Button Shell",
                category="Displays & UI",
                estimated_flash_kb=98,
                description="M5Stack TFT HUD, battery monitor, and BtnA/BtnB/BtnC input handling.",
                mapped_module_id="m5_unified",
            ),
        ),
    ),
    (
        ("n0xa/m5stick-nemo", "ah2005na/m5stick-shark", "nemo", "shark firmware"),
        (
            _spec(
                function_name="TV B-Gone IR Blast",
                category="IR & RF",
                estimated_flash_kb=56,
                description="Multi-protocol infrared TV power-off sequence & NEC/Sony IR sender.",
                mapped_module_id="ir_remote",
            ),
            _spec(
                function_name="PineAP & Deauth Hunter Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=34,
                description="Passive 802.11 management frame & deauth/PineAP anomaly monitor.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="BLE Spam / Swift Pair & AppleJuice",
                category="BLE",
                estimated_flash_kb=48,
                description="BLE advertisement beacon broadcaster with Apple-compatible PDU timing.",
                mapped_module_id="ble_beacon",
            ),
            _spec(
                function_name="Wi-Fi SSID & BLE Recon Scanner",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Passive Wi-Fi AP & BLE advertisement scanner with RSSI reporting.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="Captive Evil Portal",
                category="Wi-Fi",
                estimated_flash_kb=65,
                description="SoftAP DNS captive portal serving standalone HTML setup/auth pages.",
                mapped_module_id="captive_portal",
            ),
            _spec(
                function_name="BadUSB Cable & HID Hunter",
                category="HID & Scripts",
                estimated_flash_kb=28,
                description="USB HID DuckyScript parser & safe host payload verification.",
                forge_slug="usb_hid_ducky",
            ),
            _spec(
                function_name="M5Unified TFT Menu & Battery HUD",
                category="Displays & UI",
                estimated_flash_kb=98,
                description="M5Stack LCD dashboard with battery voltage & button navigation.",
                mapped_module_id="m5_unified",
            ),
        ),
    ),
    (
        ("esp32marauder", "m5stick-marauder", "marauder"),
        (
            _spec(
                function_name="802.11 Beacon / Probe Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=36,
                description="IEEE 802.11 promiscuous management frame & probe request PCAP monitor.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="Wi-Fi & BLE Diagnostic Scanner",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Active/passive Wi-Fi AP and BLE device scanner.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="BLE Spam / Swift Pair",
                category="BLE",
                estimated_flash_kb=48,
                description="BLE advertising packet broadcaster.",
                mapped_module_id="ble_beacon",
            ),
            _spec(
                function_name="SD Card PCAP Capture Logger",
                category="Web & Storage",
                estimated_flash_kb=36,
                description="SPI SD card logger for persisting scan and capture logs.",
                mapped_module_id="sd_logger",
            ),
            _spec(
                function_name="Captive Evil Portal",
                category="Wi-Fi",
                estimated_flash_kb=65,
                description="Captive portal AP with DNS wildcard hijack.",
                mapped_module_id="captive_portal",
            ),
        ),
    ),
    (
        ("evil-m5core2", "evil-m5project", "evil-cardputer", "evil-stick", "evil-m5", "evil-atom", "evil-fire"),
        (
            _spec(
                function_name="Captive Evil Portal",
                category="Wi-Fi",
                estimated_flash_kb=65,
                description="Custom SoftAP captive portal with DNS redirection.",
                mapped_module_id="captive_portal",
            ),
            _spec(
                function_name="802.11 Beacon / Probe Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=36,
                description="Promiscuous 802.11 management frame & handshake monitor.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="Wi-Fi & BLE Attack Recon Scanner",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Multi-band Wi-Fi AP & BLE device recon scanner.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="Sub-GHz CC1101 RF Analyzer",
                category="IR & RF",
                estimated_flash_kb=42,
                description="CC1101 sub-GHz SPI spectrum sweep & signal analyzer.",
                forge_slug="cc1101_analyzer",
                suggested_lib_deps=["jgromes/RadioLib@^8.0.0"],
            ),
            _spec(
                function_name="USB HID / DuckyScript Runner",
                category="HID & Scripts",
                estimated_flash_kb=28,
                description="USB HID keystroke script runner with Serial dry-run safety.",
                forge_slug="usb_hid_ducky",
            ),
            _spec(
                function_name="WebUI LittleFS File Manager",
                category="Web & Storage",
                estimated_flash_kb=84,
                description="Async HTTP dashboard & LittleFS file explorer.",
                mapped_module_id="web_portal",
            ),
        ),
    ),
    (
        ("esp32-bus-pirate", "bit pirate", "bus pirate"),
        (
            _spec(
                function_name="I2C/SPI/UART Bus Pirate CLI",
                category="Protocols & Bus",
                estimated_flash_kb=32,
                description="Interactive Serial CLI for I2C bus scanning, SPI/UART probing, and GPIO inspection.",
                forge_slug="bus_pirate_cli",
            ),
            _spec(
                function_name="Web-Based Serial Protocol Console",
                category="Web & Storage",
                estimated_flash_kb=84,
                description="Browser-based device console and LittleFS script storage portal.",
                mapped_module_id="web_portal",
            ),
            _spec(
                function_name="GPIO Logic & PWM Signal Probe",
                category="Protocols & Bus",
                estimated_flash_kb=24,
                description="Non-blocking digital GPIO pin state & hardware bus health monitor.",
                forge_slug="gpio_logic_probe",
            ),
            _spec(
                function_name="Wi-Fi Station & UART Bridge",
                category="Wi-Fi",
                estimated_flash_kb=68,
                description="Non-blocking Wi-Fi STA supervisor for networked protocol tooling.",
                mapped_module_id="wifi",
            ),
        ),
    ),
    (
        ("ghost_esp", "ghost-firmware", "ghostble", "ghost esp", "ghostesp"),
        (
            _spec(
                function_name="802.11 Beacon / Probe Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=36,
                description="Promiscuous Wi-Fi management frame & probe request analyzer.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="BLE GATT Service Enumerator",
                category="BLE",
                estimated_flash_kb=30,
                description="Non-blocking BLE advertisement & GATT service/characteristic inspector.",
                forge_slug="ble_gatt_enum",
            ),
            _spec(
                function_name="Wi-Fi & BLE Wireless Explorer",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Dual Wi-Fi AP & BLE diagnostic scanner.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="Captive Evil Portal",
                category="Wi-Fi",
                estimated_flash_kb=65,
                description="DNS-hijack SoftAP portal.",
                mapped_module_id="captive_portal",
            ),
            _spec(
                function_name="TV B-Gone & IR Trigger",
                category="IR & RF",
                estimated_flash_kb=56,
                description="Universal NEC/Sony infrared remote blaster.",
                mapped_module_id="ir_remote",
            ),
        ),
    ),
    (
        ("stachugit/cathack", "cathack"),
        (
            _spec(
                function_name="TV B-Gone & Universal IR Blast",
                category="IR & RF",
                estimated_flash_kb=56,
                description="Universal infrared remote transmitter & receiver module.",
                mapped_module_id="ir_remote",
            ),
            _spec(
                function_name="Sub-GHz CC1101 RF Analyzer",
                category="IR & RF",
                estimated_flash_kb=42,
                description="Sub-GHz SPI CC1101 band sweep & status probe.",
                forge_slug="cc1101_analyzer",
                suggested_lib_deps=["jgromes/RadioLib@^8.0.0"],
            ),
            _spec(
                function_name="Wi-Fi & BLE Recon Suite",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Wi-Fi AP & BLE advertisement diagnostic scanner.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="BLE Spam / Swift Pair",
                category="BLE",
                estimated_flash_kb=48,
                description="BLE advertising packet broadcaster.",
                mapped_module_id="ble_beacon",
            ),
            _spec(
                function_name="M5Unified StickC Display Shell",
                category="Displays & UI",
                estimated_flash_kb=98,
                description="M5StickC Plus2 display HUD & button controller.",
                mapped_module_id="m5_unified",
            ),
        ),
    ),
    (
        ("0ct0sec/m5porkchop", "m5porkchop", "porkchop"),
        (
            _spec(
                function_name="802.11 Handshake & Probe Sniffer",
                category="Wi-Fi",
                estimated_flash_kb=36,
                description="Passive 802.11 spectrum sniffer and management frame counter.",
                forge_slug="wifi_pcap_monitor",
            ),
            _spec(
                function_name="Wi-Fi & BLE Spectrum Hunter",
                category="Wi-Fi",
                estimated_flash_kb=74,
                description="Continuous Wi-Fi AP & BLE device sweep.",
                mapped_module_id="net_scanner",
            ),
            _spec(
                function_name="SD Card Handshake & Log Recorder",
                category="Web & Storage",
                estimated_flash_kb=36,
                description="SPI SD card capture & session logger.",
                mapped_module_id="sd_logger",
            ),
            _spec(
                function_name="M5Unified Pwnagotchi-Style HUD",
                category="Displays & UI",
                estimated_flash_kb=98,
                description="M5Stack TFT status face & battery/scan telemetry HUD.",
                mapped_module_id="m5_unified",
            ),
            _spec(
                function_name="Wardriving Beacon & Telemetry Hook",
                category="Wi-Fi",
                estimated_flash_kb=26,
                description="Periodic wardriving session summary & heap telemetry logger.",
                forge_slug="wardriving_telemetry",
            ),
        ),
    ),
)

# Universal keyword rules for arbitrary / long-tail M5Burner firmwares.
_KEYWORD_EXTRACTION_RULES: Tuple[Tuple[Tuple[str, ...], Dict[str, Any]], ...] = (
    (
        ("ir ", "infrared", "tv b-gone", "tv-b-gone", "universal remote", "remote control"),
        _spec(
            function_name="TV B-Gone & IR Remote Control",
            category="IR & RF",
            estimated_flash_kb=56,
            description="Universal NEC/Sony infrared remote TX/RX driver.",
            mapped_module_id="ir_remote",
        ),
    ),
    (
        ("pcap", "sniffer", "handshake", "probe", "pineap", "deauth", "promiscuous"),
        _spec(
            function_name="802.11 Beacon / Probe Sniffer",
            category="Wi-Fi",
            estimated_flash_kb=36,
            description="IEEE 802.11 management frame & probe request promiscuous monitor.",
            forge_slug="wifi_pcap_monitor",
        ),
    ),
    (
        ("evil portal", "captive portal", "phishing", "captport"),
        _spec(
            function_name="Captive Evil Portal",
            category="Wi-Fi",
            estimated_flash_kb=65,
            description="SoftAP DNS captive portal handler.",
            mapped_module_id="captive_portal",
        ),
    ),
    (
        ("bus pirate", "bit pirate", "i2c", "spi", "uart", "protocol"),
        _spec(
            function_name="I2C/SPI/UART Bus Pirate CLI",
            category="Protocols & Bus",
            estimated_flash_kb=32,
            description="Interactive serial hardware protocol inspection CLI.",
            forge_slug="bus_pirate_cli",
        ),
    ),
    (
        ("mquickjs", "javascript", "js ", "micropython", "script"),
        _spec(
            function_name="mQuickJS Script Engine",
            category="Scripts & CLI",
            estimated_flash_kb=38,
            description="Lightweight embedded JavaScript command & GPIO REPL.",
            forge_slug="js_interpreter",
        ),
    ),
    (
        ("cc1101", "subghz", "sub-ghz", "rf ", "spectrum"),
        _spec(
            function_name="Sub-GHz CC1101 RF Analyzer",
            category="IR & RF",
            estimated_flash_kb=42,
            description="Sub-GHz CC1101 SPI frequency sweep & status monitor.",
            forge_slug="cc1101_analyzer",
            suggested_lib_deps=["jgromes/RadioLib@^8.0.0"],
        ),
    ),
    (
        ("badusb", "ducky", "hid", "keyboard", "mouse"),
        _spec(
            function_name="Native USB HID / DuckyScript",
            category="HID & Scripts",
            estimated_flash_kb=28,
            description="USB HID keystroke script engine with safe Serial dry-run fallback.",
            forge_slug="usb_hid_ducky",
        ),
    ),
    (
        ("gatt", "skimmer", "ble privacy"),
        _spec(
            function_name="BLE GATT Service Enumerator",
            category="BLE",
            estimated_flash_kb=30,
            description="Non-blocking BLE advertisement & GATT service inspector.",
            forge_slug="ble_gatt_enum",
        ),
    ),
    (
        ("applejuice", "swift pair", "ble spam", "ibeacon", "beacon"),
        _spec(
            function_name="BLE Spam / Beacon Advertiser",
            category="BLE",
            estimated_flash_kb=48,
            description="Configurable BLE advertisement beacon broadcaster.",
            mapped_module_id="ble_beacon",
        ),
    ),
    (
        ("scanner", "radar", "csi", "wifi", "wi-fi", "wireless", "bluetooth", "ble"),
        _spec(
            function_name="Wi-Fi & BLE Diagnostic Scanner",
            category="Wi-Fi",
            estimated_flash_kb=74,
            description="Non-blocking Wi-Fi AP & BLE advertisement scanner.",
            mapped_module_id="net_scanner",
        ),
    ),
    (
        ("lora", "meshtastic", "meshcore", "sx1262", "sx1276", "e220"),
        _spec(
            function_name="LoRa Sub-GHz Mesh Transceiver",
            category="Mesh & LoRa",
            estimated_flash_kb=72,
            description="SX1262/SX1276 RadioLib packet transceiver.",
            mapped_module_id="lora_radio",
        ),
    ),
    (
        ("esp-now", "espnow"),
        _spec(
            function_name="ESP-NOW Peer Telemetry Mesh",
            category="Mesh & LoRa",
            estimated_flash_kb=34,
            description="Low-latency connectionless ESP-NOW peer messaging.",
            mapped_module_id="espnow_mesh",
        ),
    ),
    (
        ("webui", "web portal", "file manager", "littlefs", "launcher", "http", "rest api"),
        _spec(
            function_name="WebUI LittleFS File Portal",
            category="Web & Storage",
            estimated_flash_kb=84,
            description="Browser dashboard, REST status endpoint, and LittleFS file manager.",
            mapped_module_id="web_portal",
        ),
    ),
    (
        ("sd card", "sdcard", "mp3", "wav", "record"),
        _spec(
            function_name="SD Card File & Log Storage",
            category="Web & Storage",
            estimated_flash_kb=36,
            description="SPI SD card mount and periodic telemetry/capture logging.",
            mapped_module_id="sd_logger",
        ),
    ),
    (
        ("ota", "wireless"),
        _spec(
            function_name="ArduinoOTA Wireless Updater",
            category="System",
            estimated_flash_kb=42,
            description="Over-the-air dual-slot firmware update receiver.",
            mapped_module_id="ota",
        ),
    ),
    (
        ("accelerometer", "gyroscope", "imu", "mpu6050"),
        _spec(
            function_name="6-Axis IMU Motion Sensor",
            category="Sensors",
            estimated_flash_kb=22,
            description="I2C accelerometer/gyroscope telemetry sampler.",
            mapped_module_id="mpu6050",
        ),
    ),
    (
        ("temperature", "humidity", "dht"),
        _spec(
            function_name="DHT22 Temp & Humidity Monitor",
            category="Sensors",
            estimated_flash_kb=18,
            description="Cached digital temperature and humidity sampling.",
            mapped_module_id="dht22",
        ),
    ),
    (
        ("pressure", "barometric", "bme280"),
        _spec(
            function_name="BME280 Environmental Sensor",
            category="Sensors",
            estimated_flash_kb=24,
            description="I2C barometric pressure, temperature, and humidity sensor.",
            mapped_module_id="bme280",
        ),
    ),
    (
        ("oled", "ssd1306"),
        _spec(
            function_name="SSD1306 128x64 OLED Display",
            category="Displays & UI",
            estimated_flash_kb=52,
            description="I2C monochrome OLED telemetry & status renderer.",
            mapped_module_id="oled",
        ),
    ),
    (
        ("stickc", "cardputer", "core2", "display", "screen", "tft", "lcd", "m5"),
        _spec(
            function_name="M5Unified Display & Button Shell",
            category="Displays & UI",
            estimated_flash_kb=98,
            description="M5Stack unified display, battery ADC, and hardware button driver.",
            mapped_module_id="m5_unified",
        ),
    ),
)


def _normalize_inline_firmware(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fid = str(raw.get("fid") or raw.get("_id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not fid and name:
        fid = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48] or "custom_fw"
    if not fid or not name:
        return None
    norm = m5burner_ai._normalize_item({**raw, "fid": fid, "name": name})
    return norm


def resolve_selected_firmwares(
    firmware_ids: Sequence[str],
    inline_firmwares: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], str]:
    """Resolve requested firmware IDs / inline entries against live or cached M5Burner feed."""
    catalog_items, source = m5burner_ai.fetch_m5burner_catalog()
    by_fid: Dict[str, Dict[str, Any]] = {it["fid"]: it for it in catalog_items}
    by_name: Dict[str, Dict[str, Any]] = {it["name"].lower(): it for it in catalog_items}

    resolved: List[Dict[str, Any]] = []
    seen_fids: set[str] = set()

    for raw in inline_firmwares:
        if not isinstance(raw, dict):
            continue
        norm = _normalize_inline_firmware(raw)
        if norm is None:
            continue
        # Enrich with cached metadata if an existing fid matches and fields were omitted.
        cached = by_fid.get(norm["fid"])
        if cached:
            for k in ("author", "category", "description", "github", "version"):
                if not norm.get(k) and cached.get(k):
                    norm[k] = cached[k]
            if not norm.get("downloads") and cached.get("downloads"):
                norm["downloads"] = cached["downloads"]
        if norm["fid"] not in seen_fids:
            seen_fids.add(norm["fid"])
            resolved.append(norm)

    missing_ids: List[str] = []
    for raw_id in firmware_ids:
        key = str(raw_id or "").strip()
        if not key:
            continue
        match = by_fid.get(key) or by_name.get(key.lower())
        if match is None:
            # Fuzzy substring fallback if caller passed e.g. "Bruce" or "NEMO" or "Bit Pirate"
            low = key.lower()
            candidates = [it for it in catalog_items if low in it["name"].lower()]
            if candidates:
                candidates.sort(key=lambda it: int(it.get("downloads") or 0), reverse=True)
                match = candidates[0]
        if match is None:
            missing_ids.append(key)
            continue
        if match["fid"] not in seen_fids:
            seen_fids.add(match["fid"])
            resolved.append(dict(match))

    if not resolved:
        raise ValueError(
            "No matching M5Burner firmwares found"
            + (f" for: {', '.join(missing_ids)}" if missing_ids else "")
        )

    return resolved[:MAX_SPLIT_FIRMWARES], source


def _build_split_item(
    *,
    fw: Dict[str, Any],
    spec: Dict[str, Any],
    catalog: Dict[str, Any],
    unsupported: frozenset[str],
    board: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    by_id = {f["id"]: f for f in catalog["features"]}
    mapped_id = spec.get("mapped_module_id")
    if mapped_id and mapped_id not in by_id:
        mapped_id = None

    fn_name = str(spec["function_name"]).strip()[:100]
    gh_url = m5burner_ai._sanitize_github_url(fw.get("github"))
    fid_prefix = re.sub(r"[^a-z0-9]", "", fw["fid"].lower())[:10] or "fw"

    if mapped_id:
        feat = by_id[mapped_id]
        key_part = mapped_id
        est_kb = int(spec.get("estimated_flash_kb") or _CATALOG_EST_KB.get(mapped_id, 32))
        compatible = True
        incompat_reason: Optional[str] = None

        # Validate both this feature and its transitive dependencies (e.g. captive_portal -> wifi).
        queue_ids = [mapped_id]
        seen_deps: set[str] = set()
        while queue_ids:
            cur_id = queue_ids.pop(0)
            if cur_id in seen_deps or cur_id not in by_id:
                continue
            seen_deps.add(cur_id)
            cur_feat = by_id[cur_id]
            if cur_id in unsupported:
                compatible = False
                incompat_reason = f"Not supported on {board['chip_family']}" if board else "Unsupported on target"
                break
            if board is not None:
                compat_err = ai_validator.check_feature_compatibility(board, cur_feat)
                if compat_err:
                    compatible = False
                    incompat_reason = compat_err
                    break
            for dep in cur_feat.get("requires", []) or []:
                queue_ids.append(dep)

        forge_spec = None
        mapped_flag = feat.get("flag")
    else:
        raw_slug = spec.get("forge_slug") or ai_module_forge.make_module_slug(fn_name)
        slug = raw_slug if ai_module_forge._RE_SLUG.fullmatch(raw_slug) else ai_module_forge.make_module_slug(fn_name)
        key_part = slug
        est_kb = int(spec.get("estimated_flash_kb") or 32)
        compatible = True
        incompat_reason = None
        mapped_flag = None
        clean_libs = [
            n
            for raw_lib in (spec.get("suggested_lib_deps") or [])
            if (n := ai_module_forge.normalize_lib_dep(str(raw_lib))) is not None
        ]
        forge_spec = {
            "slug": slug,
            "requested_function": fn_name,
            "github_url": gh_url,
            "source_firmware_name": fw["name"],
            "description": str(spec.get("description") or "")[:240],
            "suggested_lib_deps": clean_libs,
        }

    func_id = f"{fid_prefix}__{key_part}"[:72]
    return {
        "func_id": func_id,
        "source_fid": fw["fid"],
        "source_firmware_name": fw["name"],
        "source_author": fw.get("author") or "Community",
        "source_github": gh_url,
        "downloads": int(fw.get("downloads") or 0),
        "function_name": fn_name,
        "category": str(spec.get("category") or "System")[:40],
        "description": str(spec.get("description") or "")[:240],
        "estimated_flash_kb": max(4, min(est_kb, 512)),
        "mapped_module_id": mapped_id,
        "mapped_flag": mapped_flag,
        "forge_spec": forge_spec,
        "board_compatible": compatible,
        "incompatible_reason": incompat_reason,
    }


def _extract_deterministic_specs(fw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract granular sub-function specs from a firmware's profile, description, GitHub URL, and category."""
    haystack = " ".join(
        [
            fw.get("name") or "",
            fw.get("description") or "",
            fw.get("github") or "",
            fw.get("category") or "",
            " ".join(fw.get("tags") or []),
        ]
    ).lower()

    specs: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()

    def add_spec(sp: Dict[str, Any]) -> None:
        key = sp.get("mapped_module_id") or sp.get("forge_slug") or sp["function_name"].lower()
        if key in seen_keys:
            return
        seen_keys.add(key)
        specs.append(sp)

    # 1. Family profile match (covers Bruce, NEMO, Marauder, Evil-Cardputer, Bit Pirate, GhostESP, CatHack, M5PORKCHOP)
    for patterns, profile_specs in _FAMILY_PROFILES:
        if any(pat in haystack for pat in patterns):
            for sp in profile_specs:
                add_spec(sp)
            break

    # 2. Keyword & capability sweep over description/github/category/tags
    for keywords, sp in _KEYWORD_EXTRACTION_RULES:
        if any(kw in haystack for kw in keywords):
            add_spec(sp)

    # 3. Guarantee meaningful split options even for sparse descriptions
    if len(specs) < 2:
        cat = (fw.get("category") or "").lower()
        if cat in ("stickc", "cardputer", "core", "core2 & tough", "cores3", "atoms3", "sticks3", "dial"):
            add_spec(
                _spec(
                    function_name="M5Unified Display & Button Shell",
                    category="Displays & UI",
                    estimated_flash_kb=98,
                    description="M5Stack display HUD, power management, and hardware buttons.",
                    mapped_module_id="m5_unified",
                )
            )
        add_spec(
            _spec(
                function_name="Wi-Fi Station Supervisor",
                category="Wi-Fi",
                estimated_flash_kb=68,
                description="Non-blocking Wi-Fi STA connection manager with exponential backoff.",
                mapped_module_id="wifi",
            )
        )
        if len(specs) < 2:
            custom_slug = ai_module_forge.make_module_slug(fw["name"])
            add_spec(
                _spec(
                    function_name=f"{fw['name'][:48]} Core Utility",
                    category="System",
                    estimated_flash_kb=28,
                    description=fw.get("description") or f"Synthesized core utility inspired by {fw['name']}.",
                    forge_slug=custom_slug,
                )
            )

    return specs[:MAX_FUNCTIONS_PER_FIRMWARE]


def _ai_enrich_split_functions(
    *,
    creds: ai_validator.AiCredentials,
    firmwares: Sequence[Dict[str, Any]],
    current_by_fid: Dict[str, List[Dict[str, Any]]],
    catalog: Dict[str, Any],
) -> Tuple[Dict[str, List[Dict[str, Any]]], str]:
    """Optional AI pass (X-AI-* headers) to refine or add missing sub-functions per firmware."""
    avail_modules = [
        {"id": f["id"], "name": f["name"], "category": f.get("category")}
        for f in catalog["features"]
    ]
    sys_prompt = (
        "You are an embedded ESP32 firmware analyst. "
        "Given M5Burner firmwares (name, category, github URL, description) and initial split functions, "
        "identify any additional distinct, useful sub-functions implied by each firmware's description or repo. "
        "Return ONLY valid JSON: "
        '{"additions": [{"fid": "...", "function_name": "...", "category": "...", '
        '"estimated_flash_kb": 32, "mapped_module_id": "id_or_null", "description": "..."}]}. '
        "Only use mapped_module_id values from available_modules or null for custom forged modules."
    )
    user_payload = {
        "available_modules": avail_modules,
        "firmwares": [
            {
                "fid": fw["fid"],
                "name": fw["name"],
                "category": fw["category"],
                "github": fw.get("github") or "",
                "description": fw.get("description") or "",
                "already_extracted": [fn["function_name"] for fn in current_by_fid.get(fw["fid"], [])],
            }
            for fw in firmwares
        ],
    }
    raw = ai_validator.post_ai_chat(creds, sys_prompt, json.dumps(user_payload, indent=2), max_tokens=1024)
    cleaned = raw.strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI response missing JSON object")
    parsed = json.loads(cleaned[start : end + 1])
    additions = parsed.get("additions") or []
    if not isinstance(additions, list):
        raise ValueError("AI additions must be a list")

    by_id = {f["id"]: f for f in catalog["features"]}
    out: Dict[str, List[Dict[str, Any]]] = {k: list(v) for k, v in current_by_fid.items()}
    added_count = 0
    for item in additions[:24]:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("fid") or "").strip()
        fn_name = str(item.get("function_name") or "").strip()[:100]
        if fid not in out or not fn_name:
            continue
        mapped = item.get("mapped_module_id")
        mapped_str = str(mapped).strip() if isinstance(mapped, str) and mapped.strip() in by_id else None
        existing_keys = {
            f.get("mapped_module_id") or f.get("forge_slug")
            for f in out[fid]
        }
        key = mapped_str or ai_module_forge.make_module_slug(fn_name)
        if key in existing_keys or len(out[fid]) >= MAX_FUNCTIONS_PER_FIRMWARE:
            continue
        try:
            est_kb = max(4, min(int(item.get("estimated_flash_kb") or 32), 512))
        except (TypeError, ValueError):
            est_kb = 32
        out[fid].append(
            _spec(
                function_name=fn_name,
                category=str(item.get("category") or "System")[:40],
                estimated_flash_kb=est_kb,
                description=str(item.get("description") or f"AI-extracted capability from {fid}")[:240],
                mapped_module_id=mapped_str,
                forge_slug=None if mapped_str else key,
            )
        )
        added_count += 1

    return out, f"AI ({creds.provider}/{creds.model}) enriched {added_count} sub-function(s)"


def split_multiple_firmwares(
    *,
    firmware_ids: Sequence[str],
    inline_firmwares: Sequence[Dict[str, Any]],
    board: Optional[Dict[str, Any]],
    catalog: Dict[str, Any],
    unsupported_features: frozenset[str],
    creds: Optional[ai_validator.AiCredentials] = None,
) -> Dict[str, Any]:
    """Split one or more M5Burner firmwares into granular selectable sub-functions."""
    firmwares, source = resolve_selected_firmwares(firmware_ids, inline_firmwares)

    specs_by_fid: Dict[str, List[Dict[str, Any]]] = {
        fw["fid"]: _extract_deterministic_specs(fw) for fw in firmwares
    }

    ai_enriched = False
    ai_note = "Deterministic feature & GitHub metadata splitter"
    if creds is not None:
        try:
            specs_by_fid, ai_note = _ai_enrich_split_functions(
                creds=creds,
                firmwares=firmwares,
                current_by_fid=specs_by_fid,
                catalog=catalog,
            )
            ai_enriched = True
        except (ValueError, json.JSONDecodeError, KeyError, TypeError) as exc:
            logger.info("AI splitter enrichment skipped (%s); using deterministic splits", exc)
            ai_note = f"AI enrichment skipped ({exc}); using deterministic splits"

    firmware_results: List[Dict[str, Any]] = []
    total_functions = 0
    for fw in firmwares:
        fn_items = [
            _build_split_item(
                fw=fw,
                spec=sp,
                catalog=catalog,
                unsupported=unsupported_features,
                board=board,
            )
            for sp in specs_by_fid.get(fw["fid"], [])
        ]
        total_functions += len(fn_items)
        firmware_results.append(
            {
                "fid": fw["fid"],
                "name": fw["name"],
                "author": fw.get("author") or "Community",
                "category": fw.get("category") or "other",
                "description": fw.get("description") or "",
                "github": m5burner_ai._sanitize_github_url(fw.get("github")),
                "downloads": int(fw.get("downloads") or 0),
                "likes": fw.get("likes"),
                "version": fw.get("version") or "latest",
                "functions": fn_items,
            }
        )

    return {
        "board_id": board["board_id"] if board else None,
        "source": source,
        "ai_enriched": ai_enriched,
        "ai_note": ai_note,
        "firmwares": firmware_results,
        "total_functions": total_functions,
    }


def allocate_unique_slug(base_slug: str, used_slugs: set[str]) -> str:
    """Allocate a unique validated `_RE_SLUG` identifier when combining cross-firmware modules."""
    candidate = base_slug if ai_module_forge._RE_SLUG.fullmatch(base_slug) else "custom_fn"
    if candidate not in used_slugs:
        used_slugs.add(candidate)
        return candidate
    idx = 2
    while True:
        suffix = f"_{idx}"
        trimmed = candidate[: max(2, 32 - len(suffix))].rstrip("_")
        next_slug = f"{trimmed}{suffix}"
        if next_slug not in used_slugs and ai_module_forge._RE_SLUG.fullmatch(next_slug):
            used_slugs.add(next_slug)
            return next_slug
        idx += 1


@router.post("/api/m5burner/split-functions")
def split_functions_endpoint(req: SplitFunctionsRequest, request: Request) -> JSONResponse:
    """Split one or more selected M5Burner firmwares into toggleable sub-functions."""
    if not req.firmware_ids and not req.firmwares:
        raise HTTPException(
            status_code=400,
            detail={"error": "Select at least one M5Burner firmware ID or entry to split"},
        )

    try:
        creds = ai_validator.extract_ai_credentials(request.headers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error": str(exc)}) from exc

    try:
        catalog = _get_catalog()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="feature catalog unavailable") from exc

    board: Optional[Dict[str, Any]] = None
    unsupported = frozenset()
    if req.board_id:
        board = _resolve_board(req.board_id, catalog)
        if board is None:
            raise HTTPException(
                status_code=400,
                detail={"error": "unknown board_id", "invalid": req.board_id},
            )
        unsupported = _UNSUPPORTED_BY_CHIP.get(board["chip_family"], frozenset())

    try:
        result = split_multiple_firmwares(
            firmware_ids=req.firmware_ids,
            inline_firmwares=[f.model_dump() for f in req.firmwares],
            board=board,
            catalog=catalog,
            unsupported_features=unsupported,
            creds=creds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc

    return JSONResponse(result, headers={"Cache-Control": "no-store"})
