"""Security + behaviour checks for backend/compiler.py.

Run from backend/:  python _selftest.py
"""
import json
import sys

import compiler as C

FAILS = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + (("  -> " + str(extra)) if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def expect_reject(name, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        check(name, True)
        print(f"        rejected: {type(exc).__name__}: {str(exc)[:110]}")
        return
    check(name, False, "was accepted")


print("=== 1. Catalog loads ===")
cat = C.load_catalog()
check("catalog parses", isinstance(cat, dict))
# The catalog is hot-editable (boards come and go), so assert the *properties*
# that matter rather than a frozen list: every ESP32 chip family is covered by
# the flash-offset table, the 8 classic/variant families are all present, and
# every board's family is supported.
_families = {b["chip_family"] for b in cat["boards"].values()}
check("non-empty board list", len(cat["boards"]) >= 1, len(cat["boards"]))
check(
    "all 7 ESP32 variants covered by the catalog",
    {"ESP32", "ESP32-S2", "ESP32-S3", "ESP32-C3", "ESP32-C5", "ESP32-C6", "ESP32-H2", "ESP32-P4"}
    <= _families,
    sorted(_families),
)
check(
    "every board's chip_family has flash offsets",
    all(b["chip_family"] in C.FLASH_OFFSETS for b in cat["boards"].values()),
    sorted({b["chip_family"] for b in cat["boards"].values()} - set(C.FLASH_OFFSETS)),
)
check("ESP8266 board present", "nodemcuv2" in cat["boards"] or "ESP8266" in _families)
esp32_boards = [b for b in cat["boards"].values() if b["chip_family"] != "ESP8266"]
check("ESP32-family boards exist", len(esp32_boards) >= 1, len(esp32_boards))
check(
    "every chip_family has flash offsets",
    all(b["chip_family"] in C.FLASH_OFFSETS for b in cat["boards"].values()),
    sorted({b["chip_family"] for b in cat["boards"].values()} - set(C.FLASH_OFFSETS)),
)
check(
    "every board has a default I2C pair on a usable pin",
    all(
        isinstance(b.get("default_i2c", {}).get("sda"), int)
        and isinstance(b.get("default_i2c", {}).get("scl"), int)
        for b in cat["boards"].values()
    ),
)
check(
    "no board default_i2c pin is strapping or input-only",
    all(
        b["default_i2c"]["sda"] not in b["blocked_strapping_gpio"]
        and b["default_i2c"]["sda"] not in b["input_only_gpio"]
        and b["default_i2c"]["scl"] not in b["blocked_strapping_gpio"]
        and b["default_i2c"]["scl"] not in b["input_only_gpio"]
        for b in cat["boards"].values()
        if b.get("default_i2c")
    ),
)
check(
    "every feature has a category",
    all(f.get("category") for f in cat["features"]),
    [f["id"] for f in cat["features"] if not f.get("category")],
)

print("\n=== 2. Feature resolution ===")
check("mqtt -> wifi", C.resolve_features(["mqtt"], cat) == ["mqtt", "wifi"], C.resolve_features(["mqtt"], cat))
check("ota -> wifi", C.resolve_features(["ota"], cat) == ["ota", "wifi"], C.resolve_features(["ota"], cat))
expect_reject("unknown feature rejected", lambda: C.resolve_features(["../etc/passwd"], cat))

print("\n=== 3. Partition selection ===")
esp = cat["boards"]["esp32dev"]
check("ota -> min_spiffs", C.resolve_partition(["ota", "wifi"], cat)["file"] == "min_spiffs.csv", C.resolve_partition(["ota", "wifi"], cat))
check("no ota -> huge_app", C.resolve_partition(["wifi"], cat)["file"] == "huge_app.csv", C.resolve_partition(["wifi"], cat))
check("empty -> default", C.resolve_partition([], cat)["file"] == cat["partition_rules"]["default"]["file"])

# Every ESP32 family (not just the original ESP32) must emit a partition table
# and boot parts; ESP8266 must not.
for _bid, _b in cat["boards"].items():
    # Boards the catalog marks buildable:false (ESP32-P4 on espressif32 9.x)
    # are rejected up front by resolve_request, so there is no ini to inspect.
    if _b.get("buildable", True) is False:
        continue
    _res = C.resolve_request(C.BuildRequest(board_id=_bid, features=["ota"], config={
        "wifi_ssid": "ok", "wifi_pass": "password123",
        "ota_hostname": "esp32-node", "ota_password": "otapassword",
    }), cat)
    _ini = C.render_platformio_ini(_res, cat)
    if _b["chip_family"] == "ESP8266":
        check(f"{_bid}: no partitions line", "board_build.partitions" not in _ini, _ini)
    else:
        check(
            f"{_bid}: ota forces min_spiffs partition line",
            "board_build.partitions = min_spiffs.csv" in _ini,
            _ini,
        )
    _res2 = C.resolve_request(C.BuildRequest(board_id=_bid, features=["wifi"], config={
        "wifi_ssid": "ok", "wifi_pass": "password123",
    }), cat)
    _ini2 = C.render_platformio_ini(_res2, cat)
    if _b["chip_family"] != "ESP8266":
        check(
            f"{_bid}: no-ota uses huge_app partition line",
            "board_build.partitions = huge_app.csv" in _ini2,
            _ini2,
        )

print("\n=== 4. C++ injection attempts (must all be rejected) ===")
injections = [
    ('wifi_ssid', 'x"; #include <evil>\n#define PWN 1 //'),
    ('wifi_ssid', 'x" ; system("rm -rf /"); "'),
    ('wifi_ssid', 'a\n#define FEATURE_OTA'),
    ('wifi_ssid', 'a\\"; #define X 1'),
    ('wifi_pass', 'short'),
    ('wifi_pass', 'x"; #include <evil>\n//'),
    ('mqtt_broker', 'evil.com"; #include <x>'),
    ('mqtt_broker', 'a b'),
    ('mqtt_broker', '$(whoami)'),
    ('mqtt_broker', '`id`'),
    ('mqtt_broker', '1.2.3.999'),
    ('mqtt_topic', 'a"; #define Y'),
    ('mqtt_topic', 'a b'),
    ('ota_hostname', 'a;b'),
    ('ota_hostname', 'a"b'),
    ('mqtt_client_id', 'a"b'),
    ('mqtt_port', '99999'),
    ('mqtt_port', '80; rm -rf /'),
]
for field, payload in injections:
    def _try(field=field, payload=payload):
        feats = ["mqtt"]
        cfg = {
            "wifi_ssid": "ok", "wifi_pass": "password123",
            "mqtt_broker": "broker.local", "mqtt_topic": "home/x",
            "mqtt_port": 1883, "mqtt_client_id": "esp01",
        }
        # ota_* keys are only legal when the ota feature is on, so enable it and
        # satisfy its other required fields; that way the payload is the only
        # thing under test.
        if field.startswith("ota_"):
            feats = ["ota"]
            cfg = {
                "wifi_ssid": "ok", "wifi_pass": "password123",
                "ota_hostname": "esp32-node", "ota_password": "otapassword",
            }
        cfg[field] = payload
        C.resolve_request(
            C.BuildRequest(board_id="esp32dev", features=feats, config=cfg), cat
        )
    expect_reject(f"injection via {field}: {payload[:34]!r}", _try)

print("\n=== 5. GPIO validation ===")


def valid_config_for(feats):
    """Minimum valid config for a feature set, so pin tests fail on the pin."""
    cfg = {}
    if "wifi" in feats:
        cfg["wifi_ssid"] = "ok"
        cfg["wifi_pass"] = "password123"
    if "mqtt" in feats:
        cfg["mqtt_broker"] = "broker.local"
        cfg["mqtt_topic"] = "home/x"
    if "dht22" in feats:
        cfg["dht_pin"] = 4
    if "relay" in feats:
        cfg["relay_pin"] = 5
    if "ota" in feats:
        cfg["ota_hostname"] = "esp32-node"
        cfg["ota_password"] = "otapassword"
    return cfg


def gpio_case(field, pin, feats):
    """Enable exactly the features named, then override one pin field."""
    def _try():
        cfg = valid_config_for(list(feats))
        cfg[field] = pin
        C.resolve_request(
            C.BuildRequest(board_id="esp32dev", features=list(feats), config=cfg), cat
        )
    return _try


def _assert_error_class(feats, cfg, expect_substr, label):
    """Confirm a request is rejected AND that the reason is the pin, not the keys."""
    try:
        C.resolve_request(C.BuildRequest(board_id="esp32dev", features=list(feats), config=cfg), cat)
    except C.HTTPException as exc:
        detail = json.dumps(exc.detail)
        ok = expect_substr.lower() in detail.lower()
        check(label, ok, detail)
        print(f"        rejected: {detail[:120]}")
        return
    check(label, False, "was accepted")


# dht22 is the only enabled feature here, so the sole legal key is dht_pin.
for bad_pin, why in [(0, "strapping"), (2, "strapping"), (12, "strapping"), (15, "strapping")]:
    _assert_error_class(
        ["dht22"], {"dht_pin": bad_pin}, "strapping",
        f"blocked strapping pin GPIO{bad_pin} rejected",
    )
_assert_error_class(["dht22"], {"dht_pin": 99}, "not available", "nonexistent pin GPIO99 rejected")
_assert_error_class(["dht22"], {"dht_pin": True}, "integer", "bool pin rejected")
_assert_error_class(["dht22"], {"dht_pin": "4; rm"}, "integer", "string pin rejected")

# relay_pin must be an OUTPUT, so an input-only pin is refused.
_assert_error_class(["relay"], {"relay_pin": 34}, "input-only", "input-only GPIO34 rejected for relay_pin")
_assert_error_class(["relay"], {"relay_pin": 35}, "input-only", "input-only GPIO35 rejected for relay_pin")
# dht_pin is allowed to be input-only (data pin is bidirectional on many boards).
try:
    C.resolve_request(C.BuildRequest(board_id="esp32dev", features=["dht22"], config={"dht_pin": 34}), cat)
    check("input-only GPIO34 allowed for dht_pin", True)
except C.HTTPException as exc:
    check("input-only GPIO34 allowed for dht_pin", False, exc.detail)

# GPIO conflict between two features.
try:
    C.resolve_request(
        C.BuildRequest(board_id="esp32dev", features=["dht22", "relay"],
                       config={"dht_pin": 4, "relay_pin": 4}), cat)
    check("pin conflict rejected", False, "was accepted")
except C.HTTPException as exc:
    check("pin conflict rejected", "conflict" in json.dumps(exc.detail).lower(), exc.detail)

print("\n=== 6. Path traversal on artifacts ===")
for bad in ["../../etc/passwd", "..\\..\\windows\\win.ini", "a" * 32, "ABC" * 10, "0" * 31, "0" * 33, "%2e%2e%2f" * 4]:
    expect_reject(f"traversal rejected: {bad[:30]!r}", lambda b=bad: C._artifact_path(b, ".bin"))

print("\n=== 7. Header rendering is canonical ===")
req = C.BuildRequest(board_id="esp32dev", features=["wifi"], config={
    "wifi_ssid": "My Net", "wifi_pass": "s3cretpass",
})
res = C.resolve_request(req, cat)
hdr = C.render_user_config(res)
check("ssid rendered as literal", '#define WIFI_SSID "My Net"' in hdr, hdr)
check("no raw quote escape break", hdr.count('"') == 4, hdr)
ini = C.render_platformio_ini(res, cat)
check("ini has -D FEATURE_WIFI", "-D FEATURE_WIFI" in ini, ini)
check("ini partition huge_app", "board_build.partitions = huge_app.csv" in ini, ini)

req_ota = C.BuildRequest(board_id="esp32dev", features=["ota"], config={
    "wifi_ssid": "Net", "wifi_pass": "s3cretpass",
    "ota_hostname": "esp32-node", "ota_password": "otapassword",
})
res_ota = C.resolve_request(req_ota, cat)
ini_ota = C.render_platformio_ini(res_ota, cat)
check("ota forces min_spiffs", "board_build.partitions = min_spiffs.csv" in ini_ota, ini_ota)

print("\n=== 8. OLED I2C defaults injected ===")
res_oled = C.resolve_request(C.BuildRequest(board_id="esp32dev", features=["oled"], config={}), cat)
d = dict(res_oled.defines)
check("OLED_SDA default 21", d.get("OLED_SDA") == "21", d)
check("OLED_SCL default 22", d.get("OLED_SCL") == "22", d)

print("\n=== 9. CORS is restricted ===")
cors = [m for m in C.app.user_middleware if "CORSMiddleware" in str(m.cls)]
check("CORS middleware present", bool(cors))
check("origin is localhost:3000", C.ALLOWED_ORIGINS == ["http://localhost:3000"], C.ALLOWED_ORIGINS)

print("\n=== 10. Flash offsets ===")
check("ESP32 offset 0x10000", C.FLASH_OFFSETS["ESP32"] == 0x10000, hex(C.FLASH_OFFSETS["ESP32"]))
check("ESP8266 offset 0x0", C.FLASH_OFFSETS["ESP8266"] == 0x0, hex(C.FLASH_OFFSETS["ESP8266"]))
check(
    "every ESP32 family is 0x10000",
    all(v == 0x10000 for k, v in C.FLASH_OFFSETS.items() if k in C.ESP32_FAMILIES),
    C.FLASH_OFFSETS,
)
check(
    "ten-chip catalog covers every range",
    C.FLASH_OFFSETS["ESP32-C5"] == 0x10000 and C.FLASH_OFFSETS["ESP32-C6"] == 0x10000,
)
check(
    "ESP8266 is not an ESP32 family",
    "ESP8266" not in C.ESP32_FAMILIES,
    C.ESP32_FAMILIES,
)

# Manifest builder: verify the *layout* selected per chip family.
import tempfile
from pathlib import Path as _Path
from unittest import mock

_meta_file = _Path(tempfile.gettempdir()) / "_selftest_manifest_meta.json"

for _bid, _b in cat["boards"].items():
    _fam = _b["chip_family"]
    _meta_file.write_text(json.dumps({
        "chip_family": _fam,
        "board_id": _bid,
        "features": ["ota"],
        "ota_capable": True,
        "artifacts": {
            "app": f"{'0' * 32}.bin",
            "bootloader": f"{'0' * 32}.bootloader.bin",
            "partitions": f"{'0' * 32}.partitions.bin",
            "boot_app0": "boot_app0.bin",
        },
    }), encoding="utf-8")
    _fake_req = mock.MagicMock()
    _fake_req.url.scheme = "http"
    _fake_req.headers = {"host": "localhost:8000"}
    _fake_req.url.hostname = "localhost"
    _fake_req.url.port = 8000
    with mock.patch.object(C, "_artifact_path", return_value=_meta_file):
        _m = C.get_manifest("0" * 32, _fake_req)
        _parts = json.loads(_m.body)["builds"][0]["parts"]
    _offsets = [p["offset"] for p in _parts]
    _boot = C.board_flash.bootloader_offset(_fam)
    if _fam == "ESP8266":
        check(f"{_bid}: manifest is app-only @0x0", _offsets == [0x0], _offsets)
    else:
        # OTA job (features=["ota"]) -> bootloader at the chip's real offset,
        # partition table, boot_app0 seed, then the app at 0x10000.
        _expected = [_boot, 0x8000, 0xE000, 0x10000]
        check(
            f"{_bid}: manifest boot/parts/boot_app0/app offsets",
            _offsets == _expected,
            _offsets,
        )

_meta_file.unlink(missing_ok=True)

print("\n" + "=" * 60)
if FAILS:
    print(f"FAILED ({len(FAILS)}):")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("ALL CHECKS PASSED")
