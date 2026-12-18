# Active Context

> Last updated: 2026-12-18 (XIAO LoRa CS default fixed → GPIO 41; ESP32-P4 chip tab added; tests + build green; backend live on :8000)

## Session 2026-12-18 — XIAO LoRa CS + ESP32-P4 tab

**Bug:** the `espnow_lora_mesh_sensor_node` preset still resolved `lora_cs_pin` to **44** on
`seeed_xiao_esp32s3`, colliding with `uart0_reserved_gpio` (`[43, 44]`).

**Root cause:** `assignPins()` correctly preferred `built_in_pins`, but `handleApplyPreset()`
copied the preset's generic `default_config.lora_cs_pin: 44` straight into the `pins` state.
Once a value is explicit, `assignPins()` must honour it (that contract is what makes live
conflict alerts possible), so the preset default bypassed the board's built-in pin.

**Fix (3 parts):**
1. `resolvePresetPins()` in `frontend/src/lib/pins.ts` — a preset is a *generic* recipe, so its
   pin defaults now defer to `board.built_in_pins` and drop any value on `uart0_reserved_gpio`.
   Deliberately separate from `assignPins()`: hand-picked user pins are still never rewritten.
2. `handleApplyPreset()` in `StitchStudioApp.tsx` routes preset pins through `resolvePresetPins()`.
3. `features_catalog.json` preset default corrected `44 → 41`.

**Also:** `ESP32-P4` added to `CHIP_FILTERS` in `StitchHeader.tsx` (now All, ESP32, S3, C3, C5,
C6, S2, H2, **P4**, ESP8266). `CHIP_ARCH_LABEL` and the backend already knew about P4.

**Verified:** `node --test src/lib/pins.test.ts` → **13/13 pass** (new regression test added);
`tsc --noEmit` clean; `npm run build` → exit 0. Committed per-file, pushed (`fe3e804`).
Backend started with `C:\Python314\python.exe -m uvicorn compiler:app --host 127.0.0.1 --port 8000`;
`/api/health` and `/api/catalog` both 200. **No route exists at `/`** — it 404s by design.

## Current Focus

Refactoring `firmware_core` from a single monolithic `main.cpp` into modular
`*_mod.h` units, and extending the feature catalog with **SSD1306 OLED** and
**ArduinoOTA** support including partition-table rules.

**Status: DONE.** All six modules compile cleanly with zero errors and zero
warnings; the dummy `user_config.h` used for the smoke build has been removed.
Next area of work is validation hardening and ESP8266 coverage (see Next Steps).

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

### Build verified — `pio run` PASSED ✅

```
======================== [SUCCESS] Took 1313.61 seconds ========================
Environment    Status    Duration
-------------  --------  ------------
esp32dev_all   SUCCESS   00:21:53.609
```

- **C++ errors: 0. Warnings: 0.** (Built with `-Wall -Wextra -std=gnu++17`.)
- Binary: `firmware.bin` = **1045.3 KB**
- RAM: **17.2 %** (56,364 / 327,680 bytes)
- Flash: **53.7 %** (1,055,624 / 1,966,080 bytes) — the 1.9 MB `min_spiffs.csv` slot
- Partition table confirmed applied: `min_spiffs.csv` with `otadata` + `app0` + `app1`
  (`0x10000`/`0x1E0000` each) — i.e. ArduinoOTA-capable, as designed.
- Compiled with the dummy `user_config.h`, which has since been **deleted**.

Other checks:

- [x] `features_catalog.json` parses as valid JSON (was invalid before).
- [x] `compiler.py` passes `py_compile`.
- [x] `resolve_features(['mqtt'])` → `['mqtt', 'wifi']`.
- [x] `resolve_features(['ota'])` → `['ota', 'wifi']`.
- [x] `resolve_partition([... 'ota'])` → `min_spiffs.csv`.
- [x] `resolve_partition(['wifi'])` → `huge_app.csv`.
- [x] `render_user_config()` injects `OLED_SDA 21` / `OLED_SCL 22` defaults.
- [x] All six `*_mod.h` headers compile under `-Wall -Wextra` with no diagnostics.

### Compile matrix — 11/11 cases PASSED ✅

Independent verification driven through `compiler.py`'s own production path
(`BuildRequest` → `resolve_request()` → `render_platformio_ini()` / `render_user_config()`),
so each generated project is byte-identical to a real `/api/build` request.

| Case | Features resolved | firmware.bin | Partition |
|---|---|---|---|
| `all_features` | wifi, mqtt, dht22, relay, oled, ota | 1,070,400 B | `min_spiffs.csv` |
| `no_features` (esp32dev_min) | — | 288,576 B | `huge_app.csv` |
| `wifi_only` | wifi | 945,328 B | `huge_app.csv` |
| `dht22_only` | dht22 | 295,296 B | `huge_app.csv` |
| `relay_only` | relay | 292,000 B | `huge_app.csv` |
| `oled_only` | oled | 328,704 B | `huge_app.csv` |
| `mqtt_alone` | mqtt, wifi (auto) | 964,864 B | `huge_app.csv` |
| `ota_alone` | ota, wifi (auto) | 1,023,280 B | `min_spiffs.csv` |
| `relay_overrides` | relay (+active_low, default_on) | 292,000 B | `huge_app.csv` |
| `all_plus_optionals` | all six + optional config | 1,070,416 B | `min_spiffs.csv` |
| `NEG_mqtt_without_wifi` | mqtt, wifi | build **failed as expected** — `#error` guard fired | n/a |

Takeaways:

- **Every feature compiles in isolation** (`*_only` cases), proving the `#ifdef`
  gating and the "disabled → compiles to nothing" contract hold per module.
- **`requires` auto-resolution works at build time**: `mqtt` alone and `ota` alone
  each pull in `wifi` and still compile.
- **Partition rule is enforced**: only `ota`-bearing sets got `min_spiffs.csv`;
  every other set got `huge_app.csv`.
- **Negative guard verified**: stripping `FEATURE_WIFI` from an MQTT build makes the
  compiler fail with `mqtt_mod.h: FEATURE_MQTT requires FEATURE_WIFI` — a readable
  compile-time error, not a link error.

## Known Issues / Open Items

1. **Toolchain footprint is large.** Installing `espressif32` pulled ~4.6 GB into
   `%USERPROFILE%\.platformio` (RISC-V + Xtensa toolchains, both GDBs, Arduino
   framework, ESP32 SDK libs). A cold build took **~22 minutes**, almost all of it
   downloading. Subsequent builds are incremental and fast.
2. **`pio` is not on `PATH`** on this host. Always invoke as
   `python -m platformio run`. `compiler.py` already does this via `sys.executable`.
3. **`00-project-rules.md` does not exist** in this repository, despite being
   referenced in the task. No such file was found anywhere in the tree.
4. **No firmware-specific `.clinerules`.** The only `.clinerules` in the tree is
   `cline_project_guide/.clinerules`, which is a Next.js/Supabase template and has
   no bearing on this firmware project.
5. **`nodemcuv2_all` is unverified.** It needs `platform = espressif8266` plus the
   ESP8266 core; `board_build.ldscript = eagle.flash.4m2m.ld` is a guess and has
   not been compiled. Treat that environment as untested.
6. **`compiler.py` does not yet validate GPIO against `blocked_strapping_gpio`**,
   although the catalog carries the data for it.
7. **`firmware_core/platformio.ini` and `features_catalog.json` can drift.** There
   is no automated check asserting the two agree.
8. **`esp32dev_min` (zero features) is now verified.** The `no_features` matrix
   case built successfully with no `user_config.h` on disk (288,576 B `firmware.bin`,
   `huge_app.csv`), confirming the `__has_include` guard in `main.cpp` works.
   Note the zero-feature image is still ~288 KB because the Arduino core itself is
   linked; "compiles to nothing" applies to the `*_mod.h` modules, not the runtime.

## Next Steps

1. Add GPIO strapping-pin validation to `render_user_config()`.
2. Add a pytest asserting every `features[].module` in the catalog exists on disk.
3. Compile-verify `nodemcuv2_all` (needs the `espressif8266` platform, ~1 GB more).
4. Consider pinning `platform = espressif32@^6.9.0`. The installed `9.0.0` tracks
   Arduino-ESP32 core **4.x**, which has breaking API changes vs. 2.x/3.x; pin it
   if the deployment target is an older core.
5. Add a `user_config.example.h` so contributors can build locally without
   hand-writing macros.

## Environment Notes (this host)

| Item | Value |
|---|---|
| OS | Windows (PowerShell 7) |
| Python | 3.14 (`C:\Python314\python.exe`); 3.13 and 3.10 also present |
| PlatformIO | 6.2.0 for Python 3.14 **and** 3.13 |
| `pio` on PATH | ❌ — use `python -m platformio` |
| PlatformIO core dir | `%USERPROFILE%\.platformio` (~4.6 GB after install) |
| Platform | `espressif32@9.0.0` (Arduino-ESP32 core 4.40000.0) |
| Toolchain | `toolchain-xtensa-esp-elf@15.2.0+20251204` |
| Docker | **not used, by design** |

## Recent Updates (2026-12-18)
- Allowed `"` / `\` in Wi-Fi/OTA passphrases (`_RE_WIFI_PASS` and `PRINTABLE` in `validate.ts`) with safe `cpp_escape()` rendering in `user_config.h`, and added `dry_run: bool = False` on `BuildRequest` returning `{"status": "dry_run_ok", ...}` from `/api/build` and `/api/ai-validate-and-build`.
- Added per-board `built_in_pins` priority (`lora_cs: 41` on `seeed_xiao_esp32s3` outside external `safe_gpio`) and `uart0_reserved_gpio: [43, 44]` auto-assignment exclusion (keeping explicit 43/44 valid) across `compiler.py`, `ai_validator.py`, `m5burner_ai.py`, `pins.ts`, and `features_catalog.json`.
- Added multi-board dry-run smoke test `backend/tests/smoke_test_boards.py` and regression coverage in `test_ai_and_pipeline.py` and `pins.test.ts` (all 50 core backend tests, 12 frontend pin tests, and `tsc --noEmit` pass).


