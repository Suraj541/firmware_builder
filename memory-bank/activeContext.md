# Active Context

> Last updated: 2026-12-17 (initial modular refactor)

## Current Focus

Refactoring `firmware_core` from a single monolithic `main.cpp` into modular
`*_mod.h` units, and extending the feature catalog with **SSD1306 OLED** and
**ArduinoOTA** support including partition-table rules.

## What Changed in This Session

### 1. `firmware_core/src/` split into modules

| File | Feature macro | Responsibility |
|---|---|---|
| `main.cpp` | — | Orchestration only: `setup()` / `loop()` wiring |
| `wifi_mod.h` | `FEATURE_WIFI` | Non-blocking STA connect supervisor, backoff 1→30 s |
| `mqtt_mod.h` | `FEATURE_MQTT` | PubSubClient wrapper, 512 B buffer, reconnect backoff |
| `dht22_mod.h` | `FEATURE_DHT22` | Cached 5 s sampling, NaN/checksum guard |
| `relay_mod.h` | `FEATURE_RELAY` | Latch-safe output, optional active-low / default-on |
| `oled_mod.h` | `FEATURE_OLED` | SSD1306 128×64 I²C, 1 s refresh throttle |
| `ota_mod.h` | `FEATURE_OTA` | ArduinoOTA with progress/error logging |

Key implementation decisions:

- **Header-only + `inline` + function-local `static`** — avoids ODR violations
  without adding `.cpp` files or a `lib/` directory.
- **`#error` guards** — `mqtt_mod.h` and `ota_mod.h` fail the build with a clear
  message if `FEATURE_WIFI` is absent; every module fails with a named message
  if a required `user_config.h` macro is missing.
- **Removed the blocking `while (WiFi.status() != WL_CONNECTED)` loop** from the
  old `main.cpp`. It hung the device forever on bad credentials. Wi-Fi now
  retries from `loop()` with exponential backoff.
- **Boot glitch fix in `relay_mod.h`** — the output latch is written *before*
  `pinMode(..., OUTPUT)` so the relay cannot chatter on reset.

### 2. `features_catalog.json` — was invalid, now valid

The previous file had **unterminated values** (`"safe_gpio":,`) and would not
parse. Fixed and extended:

- Added `$schema_version`, `flash_size_mb`, `default_i2c`, and real GPIO sets
  for both boards.
- Added `partition_rules` block (`default` → `huge_app.csv`, `ota` →
  `min_spiffs.csv`).
- Added the **`oled`** feature (Adafruit SSD1306 + GFX + BusIO).
- Added the **`ota`** feature with `partition_requirement: "ota"`.
- Added `module`, `optional_config_fields`, and `pin_type` metadata.

### 3. `backend/compiler.py` — now catalog-driven

The old version hardcoded `lib_deps` and ignored the catalog. Now:

- Loads `features_catalog.json` per request (hot-editable, no restart).
- Expands `requires` transitively (`mqtt` → `wifi`, `ota` → `wifi`).
- Validates `board_id`, feature ids, and required config keys.
- Derives `build_flags`, `lib_deps`, and `board_build.partitions` from the
  catalog instead of literals.
- Injects board-default I²C pins when `oled_sda` / `oled_scl` are omitted.
- Resolves PlatformIO as `[sys.executable, "-m", "platformio", "run"]` because
  **`pio` is not on `PATH`** on this host.
- New `GET /api/catalog` endpoint for the UI.

### 4. `firmware_core/platformio.ini` — added (reference only)

Provides `esp32dev_all`, `esp32dev_min`, and `nodemcuv2_all` environments for
local smoke builds. The production path does not use it — `compiler.py`
regenerates `platformio.ini` per request.

## Partition Table Rule (critical)

| Condition | File | OTA capable |
|---|---|---|
| OTA **off** | `huge_app.csv` | ❌ |
| OTA **on** | `min_spiffs.csv` | ✅ |

`huge_app.csv` is single-slot with no `otadata` / `app1`. **ArduinoOTA cannot
update firmware built against it** — the upload starts and then fails. This is
encoded as `partition_rules` in the catalog and enforced by
`resolve_partition()`.

## Verification Status

- [x] `features_catalog.json` parses as valid JSON.
- [x] `compiler.py` passes `py_compile`.
- [x] `resolve_features(['mqtt'])` → `['mqtt', 'wifi']`.
- [x] `resolve_features(['ota'])` → `['ota', 'wifi']`.
- [x] `resolve_partition([... 'ota'])` → `min_spiffs.csv`.
- [x] `resolve_partition(['wifi'])` → `huge_app.csv`.
- [x] `render_user_config()` injects `OLED_SDA 21` / `OLED_SCL 22` defaults.
- [ ] **`pio run` smoke build — pending toolchain download.**

## Known Issues / Open Items

1. **`esp32dev_min` env has no features and no `user_config.h` macros**, but
   `main.cpp` still `#include "user_config.h"`. The dummy header must exist for
   any build. Consider guarding the include or generating an empty header.
2. **`00-project-rules.md` does not exist** in this repository. The task
   referenced it but no such file was found anywhere in the tree.
3. **`.clinerules` is a directory-based convention** in some Cline versions but
   this repo only has `cline_project_guide/.clinerules` (a Next.js template,
   unrelated to firmware). No firmware-specific `.clinerules` exists yet.
4. **`nodemcuv2_all` uses `board_build.ldscript = eagle.flash.4m2m.ld`** which
   is untested — the ESP8266 linker-script name varies by core version.
5. **`compiler.py` does not validate GPIO against `blocked_strapping_gpio`**
   yet, despite the catalog carrying the data.
6. **`firmware_core/platformio.ini` and `features_catalog.json` can drift.**
   There is no test asserting they agree.

## Next Steps

1. Finish the `pio run` smoke build once `espressif32` toolchains finish
   downloading, then delete the dummy `user_config.h`.
2. Add GPIO strapping-pin validation to `render_user_config()`.
3. Add a pytest that asserts every `features[].module` exists on disk.
4. Decide whether to add a firmware-specific `.clinerules` / rules file.
5. Consider pinning `platform = espressif32@^6.9.0` for reproducibility —
   `9.0.0` tracks Arduino-ESP32 core 3.x and has breaking API changes.

## Environment Notes (this host)

| Item | Value |
|---|---|
| OS | Windows (PowerShell 7) |
| Python | 3.14 (`C:\Python314\python.exe`), also 3.13 / 3.10 available |
| PlatformIO | 6.2.0, installed for Python 3.14 |
| `pio` on PATH | ❌ — must use `python -m platformio` |
| PlatformIO core dir | `%USERPROFILE%\.platformio` |
| Docker | **not used, by design** |
