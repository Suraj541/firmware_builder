# System Patterns

## Architecture at a Glance

```
┌─────────────────────────────────────────────────────────────────────┐
│  Client (web UI / curl)                                            │
│  POST /api/build  { board_id, platform, features[], config{} }     │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  backend/compiler.py  (FastAPI, Windows-native)                    │
│                                                                    │
│  1. copy firmware_core/ ──► temp_dir/proj                          │
│  2. render platformio.ini  ◄── features_catalog.json               │
│  3. render src/user_config.h ◄── config{}                          │
│  4. python -m platformio run (cwd = temp_dir/proj)                 │
│  5. copy .pio/build/<board>/firmware.bin ──► compiled_bins/         │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  firmware_core/                                                    │
│  ├── platformio.ini                                                 │
│  └── src/                                                          │
│      ├── main.cpp          ── orchestration only                   │
│      ├── wifi_mod.h        ── FEATURE_WIFI                         │
│      ├── mqtt_mod.h        ── FEATURE_MQTT   (requires Wi-Fi)      │
│      ├── dht22_mod.h       ── FEATURE_DHT22                        │
│      ├── relay_mod.h       ── FEATURE_RELAY                        │
│      ├── oled_mod.h        ── FEATURE_OLED                         │
│      └── ota_mod.h         ── FEATURE_OTA    (requires Wi-Fi)      │
└─────────────────────────────────────────────────────────────────────┘
```

## Design Principles

### 1. Catalog is the single source of truth

`features_catalog.json` owns everything that varies per build:

| Key | Meaning |
|---|---|
| `boards.*.safe_gpio` / `input_only_gpio` / `blocked_strapping_gpio` | GPIO validation sets |
| `features[].flag` | C preprocessor macro (`-D FEATURE_X`) |
| `features[].requires` | Transitive feature dependency |
| `features[].lib_deps` | PlatformIO libraries to pull in |
| `features[].config_fields` | Keys the API must receive |
| `features[].partition` | Partition rules (`huge_app.csv`, `min_spiffs.csv`) |

`backend/compiler.py` reads this file at request time to derive `build_flags`,
`lib_deps`, and `board_build.partitions`. It must **not** hardcode libraries.

### 2. Feature gating at compile time

Every module is a self-contained header wrapped in its feature macro:

```cpp
#pragma once
#include <Arduino.h>

#ifdef FEATURE_MQTT
// ... implementation ...
#endif
```

`main.cpp` only calls `*_setup()` / `*_loop()` helpers. If a feature is not
defined, the header compiles to nothing and the linker never sees it — zero
flash cost, zero RAM cost.

### 3. Header-only modules with function-local state

Each `*_mod.h` exposes `inline` functions and keeps mutable state in
function-local `static` variables. This avoids the classic header-only ODR
problem (`multiple definition of ...`) while keeping `firmware_core` free of
`.cpp` files that would need to be added to `lib/`.

### 4. Compile-time dependency validation

`mqtt_mod.h` includes `wifi_mod.h` directly. If `FEATURE_MQTT` is defined but
`FEATURE_WIFI` is not, the build fails at compile time with a readable
`#error` instead of a link error:

```cpp
#if defined(FEATURE_MQTT) && !defined(FEATURE_WIFI)
  #error "FEATURE_MQTT requires FEATURE_WIFI"
#endif
```

`compiler.py` also resolves `requires` transitively before rendering
`build_flags`, so a request for MQTT alone automatically enables Wi-Fi.

## Partition Table Rules

The partition table is **not** a constant — it is derived from the feature set.

| Condition | Partition file | App slots | OTA |
|---|---|---|---|
| `FEATURE_OTA` **enabled** | `min_spiffs.csv` | `app0` + `app1` | Yes (dual-slot) |
| `FEATURE_OTA` **disabled** | `huge_app.csv` | single `app0` (~3 MB) | No |

**Why this matters:** `huge_app.csv` is a single-application layout with no
`otadata` and no second app slot. ArduinoOTA writes into `app1` and flips
`otadata`, so it **cannot** function on `huge_app.csv`. Picking the partition
table purely from flash size would produce firmware that flashes fine over
serial and then silently refuses to update.

Therefore:

- **Default (no OTA):** `huge_app.csv` — maximum room for feature-heavy builds.
- **OTA requested:** `min_spiffs.csv` — reserves `app0` + `app1` plus
  `otadata`; the SPIFFS region shrinks to make room.

`compiler.py` emits the matching `board_build.partitions = <file>` line in the
generated `platformio.ini`.

## Build Request Contract

```json
{
  "board_id": "esp32dev",
  "platform": "espressif32",
  "features": ["wifi", "mqtt", "dht22", "oled", "ota"],
  "config": {
    "wifi_ssid": "LabNet",
    "wifi_pass": "secret",
    "mqtt_broker": "192.168.1.10",
    "mqtt_topic": "lab/esp32/telemetry",
    "dht_pin": 4,
    "relay_pin": 26,
    "oled_sda": 21,
    "oled_scl": 22,
    "ota_hostname": "esp32-lab",
    "ota_password": "otasecret"
  }
}
```

## Validation Rules

1. `board_id` must exist in `features_catalog.json → boards`.
2. Unknown feature ids are rejected with `400`.
3. `requires` are expanded transitively (requesting `mqtt` enables `wifi`).
4. `config` keys listed in `config_fields` of every enabled feature must be
   present, otherwise `400` with the missing key name.
5. GPIO config values must not appear in `blocked_strapping_gpio` for the board
   (ESP32: 0, 2, 12, 15 — boot strapping pins; ESP8266: 0, 2, 15).

## Windows-Native Constraints

- **No shell metacharacter assumptions.** `subprocess.run` uses an argument
  list, never `shell=True`.
- **`pio` on PATH is not guaranteed.** The backend resolves the launcher as
  `[sys.executable, "-m", "platformio", "run"]`; falling back to `pio` only
  when the module import fails.
- **Path handling** uses `pathlib`/`os.path.join`; no hard-coded `/`.
- **Antivirus / Defender exclusions** on `%USERPROFILE%\.platformio` are an
  operational prerequisite — the Xtensa GCC toolchain is large and gets
  scanned on every link otherwise.
- **Temporary directories** are created under the system temp dir with the
  `esp_build_` prefix and always removed in a `finally` block.

## Failure Modes & Handling

| Failure | Behaviour |
|---|---|
| Missing `user_config.h` macro | Compile-time `#error` with the macro name |
| Unknown board | `400` listing valid board ids |
| Missing feature dependency | Auto-resolved before compile |
| PlatformIO not installed | `500` with the exact pip command to run |
| Compiler error | `400` with the first 4 KB of compiler `stderr` |
| Binary missing after build | `500` (build reported success but artifact absent) |
