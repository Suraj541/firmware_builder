import type { Board, Catalog, Feature } from "../types/catalog";

/** Full set of GPIO config keys recognized per catalog feature. */
export const PIN_FIELDS: Record<string, readonly string[]> = {
  dht22: ["dht_pin"],
  relay: ["relay_pin"],
  oled: ["oled_sda", "oled_scl"],
  bme280: ["bme_sda", "bme_scl"],
  mpu6050: ["mpu_sda", "mpu_scl"],
  ultrasonic: ["ultrasonic_trig_pin", "ultrasonic_echo_pin"],
  servo: ["servo_pin"],
  neopixel: ["neopixel_pin"],
  tft: [
    "tft_cs_pin",
    "tft_dc_pin",
    "tft_rst_pin",
    "tft_sck_pin",
    "tft_mosi_pin",
    "tft_bl_pin",
  ],
  sd_logger: ["sd_cs_pin", "sd_sck_pin", "sd_miso_pin", "sd_mosi_pin"],
  ir_remote: ["ir_tx_pin", "ir_rx_pin"],
  lora_radio: [
    "lora_cs_pin",
    "lora_dio1_pin",
    "lora_rst_pin",
    "lora_busy_pin",
    "lora_sck_pin",
    "lora_miso_pin",
    "lora_mosi_pin",
  ],
  deep_sleep: ["deep_sleep_wake_pin"],
};

/**
 * Primary GPIO / SPI CS keys auto-assigned when a feature is toggled on.
 * Optional secondary bus/control pins remain unassigned until explicitly set so
 * compact boards (e.g. 11-pin XIAO ESP32-S3) preserve free GPIOs.
 */
export const AUTO_PIN_FIELDS: Record<string, readonly string[]> = {
  oled: ["oled_sda", "oled_scl"],
  bme280: ["bme_sda", "bme_scl"],
  mpu6050: ["mpu_sda", "mpu_scl"],
  dht22: ["dht_pin"],
  relay: ["relay_pin"],
  ultrasonic: ["ultrasonic_trig_pin", "ultrasonic_echo_pin"],
  servo: ["servo_pin"],
  neopixel: ["neopixel_pin"],
  tft: ["tft_cs_pin", "tft_dc_pin"],
  sd_logger: ["sd_cs_pin"],
  lora_radio: ["lora_cs_pin"],
  ir_remote: ["ir_tx_pin"],
};

export const EXTRA_PIN_KEYS: readonly string[] = [
  "i2s_bclk",
  "i2s_lrc",
  "i2s_dout",
  "cc1101_cs",
  "pn532_sda",
  "pn532_scl",
];

export const ALL_PIN_KEYS: ReadonlySet<string> = new Set([
  ...Object.values(PIN_FIELDS).flat(),
  ...EXTRA_PIN_KEYS,
]);

export type PinRoleCategory =
  | "i2c_sda"
  | "i2c_scl"
  | "spi_cs"
  | "spi_sck"
  | "spi_miso"
  | "spi_mosi"
  | "exclusive";

/** Return true for any GPIO/bus configuration field key. */
export function isPinConfigKey(key: string): boolean {
  const low = key.toLowerCase();
  if (ALL_PIN_KEYS.has(low) || ALL_PIN_KEYS.has(key)) return true;
  return (
    low.endsWith("_pin") ||
    low.endsWith("_sda") ||
    low.endsWith("_scl") ||
    low.endsWith("_cs") ||
    low.endsWith("_cs_pin") ||
    low.endsWith("_bclk") ||
    low.endsWith("_lrc") ||
    low.endsWith("_dout") ||
    low.endsWith("_sck") ||
    low.endsWith("_miso") ||
    low.endsWith("_mosi")
  );
}

/** Classify a pin key into shareable bus signals vs exclusive/SPI CS lines. */
export function pinRoleCategory(key: string): PinRoleCategory {
  const low = key.toLowerCase();
  if (low.endsWith("_sda")) return "i2c_sda";
  if (low.endsWith("_scl")) return "i2c_scl";
  if (low.endsWith("_cs_pin") || low.endsWith("_cs") || low.includes("_cs_")) {
    return "spi_cs";
  }
  if (low.endsWith("_sck") || low.endsWith("_sck_pin")) return "spi_sck";
  if (low.endsWith("_miso") || low.endsWith("_miso_pin")) return "spi_miso";
  if (low.endsWith("_mosi") || low.endsWith("_mosi_pin")) return "spi_mosi";
  return "exclusive";
}

export function isSharedBusRole(role: PinRoleCategory): boolean {
  return (
    role === "i2c_sda" ||
    role === "i2c_scl" ||
    role === "spi_sck" ||
    role === "spi_miso" ||
    role === "spi_mosi"
  );
}

export function canSharePin(keyA: string, keyB: string): boolean {
  if (keyA === keyB) return true;
  const roleA = pinRoleCategory(keyA);
  const roleB = pinRoleCategory(keyB);
  return isSharedBusRole(roleA) && roleA === roleB;
}

// A role needs output capability whenever the firmware drives the line:
// relay = push-pull output, DHT22 = the MCU pulls the bus low for the start
// signal, I2C = open-drain output. Only a read-only role may sit on an
// input-only pin such as ESP32 GPIO34-39.
const DRIVES_LINE: Record<string, boolean> = {
  digital_out: true,
  digital_io: true,
  i2c: true,
  spi: true,
  digital_in: false,
};

export interface PinOption {
  pin: number;
  disabled: boolean;
  reason?: string;
}

export function featureById(catalog: Catalog, id: string): Feature | undefined {
  return catalog.features.find((f) => f.id === id);
}

export function featureName(catalog: Catalog, id: string): string {
  return featureById(catalog, id)?.name ?? id;
}

export function featureForPinKey(catalog: Catalog, key: string): Feature | undefined {
  const owner = Object.entries(PIN_FIELDS).find(([, keys]) => keys.includes(key));
  return owner ? featureById(catalog, owner[0]) : undefined;
}

/** Return an incompatibility reason if `feature` cannot run on `board`, else null. */
export function featureCompatibilityError(
  board: Board | null,
  feature: Feature,
): string | null {
  if (!board) return null;
  if (feature.allowed_chips && feature.allowed_chips.length > 0) {
    if (!feature.allowed_chips.includes(board.chip_family)) {
      return `Requires ${feature.allowed_chips.join(" / ")} (incompatible with ${board.chip_family})`;
    }
  }
  if (feature.allowed_vendors && feature.allowed_vendors.length > 0) {
    const boardVendor = (board.vendor ?? "").trim().toLowerCase();
    const ok = feature.allowed_vendors.some(
      (v) => v.trim().toLowerCase() === boardVendor,
    );
    if (!ok) {
      return `Requires ${feature.allowed_vendors.join(" / ")} board (selected: ${board.vendor ?? "Unknown"})`;
    }
  }
  return null;
}

/** Strip features incompatible with `board` plus any dependants left broken. */
export function filterCompatibleFeatures(
  catalog: Catalog,
  board: Board | null,
  enabled: readonly string[],
): string[] {
  if (!board) return [...enabled];
  let current = enabled.filter((fid) => {
    const feat = featureById(catalog, fid);
    return feat ? featureCompatibilityError(board, feat) === null : false;
  });
  let changed = true;
  while (changed) {
    changed = false;
    const next = current.filter((fid) =>
      (featureById(catalog, fid)?.requires ?? []).every((dep) =>
        current.includes(dep),
      ),
    );
    if (next.length !== current.length) {
      current = next;
      changed = true;
    }
  }
  return current;
}

export function drivesLine(feature: Feature): boolean {
  return DRIVES_LINE[feature.pin_type ?? ""] ?? true;
}

/** Every pin number the board documents, ascending. */
export function boardPins(board: Board): number[] {
  return [
    ...new Set([
      ...board.safe_gpio,
      ...board.input_only_gpio,
      ...board.blocked_strapping_gpio,
    ]),
  ].sort((a, b) => a - b);
}

/** Return a safe onboard pin from `board.built_in_pins` for `pinKey`, if any. */
export function builtInPinForKey(
  board: Board,
  pinKey: string,
): number | undefined {
  const builtIn = board.built_in_pins as Record<string, unknown> | undefined;
  if (!builtIn) return undefined;

  const blocked = new Set(board.blocked_strapping_gpio ?? []);
  const flashReserved = new Set(board.flash_reserved_gpio ?? []);
  const validInt = (val: unknown): number | undefined =>
    typeof val === "number" &&
    Number.isInteger(val) &&
    val >= 0 &&
    !blocked.has(val) &&
    !flashReserved.has(val)
      ? val
      : undefined;

  const directKeys = pinKey.endsWith("_pin")
    ? [pinKey, pinKey.slice(0, -4)]
    : [pinKey];
  for (const cand of directKeys) {
    const pin = validInt(builtIn[cand]);
    if (pin !== undefined) return pin;
  }

  const subMap: ReadonlyArray<readonly [string, readonly string[]]> = [
    ["tft_", ["tft"]],
    ["sd_", ["sd_spi", "sd"]],
    ["lora_", ["lora", "lora_spi"]],
  ];
  for (const [prefix, containerKeys] of subMap) {
    if (!pinKey.startsWith(prefix)) continue;
    let signal = pinKey.slice(prefix.length);
    if (signal.endsWith("_pin")) signal = signal.slice(0, -4);
    for (const ck of containerKeys) {
      const sub = builtIn[ck] as Record<string, unknown> | undefined;
      if (!sub || typeof sub !== "object") continue;
      if (ck === "tft" && sub.interface === "8bit_parallel") continue;
      const pin = validInt(sub[signal]);
      if (pin !== undefined) return pin;
    }
  }
  return undefined;
}

/** Why `pin` cannot be used for `feature`, or null when it is usable. */
export function pinBlockReason(
  board: Board,
  feature: Feature,
  pin: number,
  pinKey?: string,
): string | null {
  if (board.blocked_strapping_gpio.includes(pin)) {
    return "strapping pin, blocked";
  }
  if (board.flash_reserved_gpio?.includes(pin)) {
    return "reserved for internal SPI flash";
  }
  const builtInMatch = pinKey ? builtInPinForKey(board, pinKey) === pin : false;
  const available =
    board.safe_gpio.includes(pin) ||
    board.input_only_gpio.includes(pin) ||
    builtInMatch;
  if (!available) {
    return "unavailable on board";
  }
  const readOnly =
    pinKey !== undefined &&
    (pinKey.endsWith("_echo_pin") ||
      pinKey.endsWith("_rx_pin") ||
      pinKey.endsWith("_miso_pin") ||
      pinKey.endsWith("_dio1_pin") ||
      pinKey.endsWith("_busy_pin") ||
      pinKey === "deep_sleep_wake_pin");
  if (!readOnly && drivesLine(feature) && board.input_only_gpio.includes(pin)) {
    return "input-only pin";
  }
  return null;
}

export function pinOptions(
  board: Board,
  feature: Feature,
  taken: ReadonlyMap<number, string> = new Map(),
  pinKey?: string,
): PinOption[] {
  const builtInPin = pinKey ? builtInPinForKey(board, pinKey) : undefined;
  const base = boardPins(board);
  const pins =
    builtInPin !== undefined && !base.includes(builtInPin)
      ? [...base, builtInPin].sort((a, b) => a - b)
      : base;
  return pins.map((pin) => {
    const blocked = pinBlockReason(board, feature, pin, pinKey);
    if (blocked) return { pin, disabled: true, reason: blocked };
    const owner = taken.get(pin);
    if (owner) return { pin, disabled: true, reason: `used by ${owner}` };
    return { pin, disabled: false };
  });
}

/** Enable `id` plus every transitive dependency. */
export function enableFeature(
  catalog: Catalog,
  enabled: readonly string[],
  id: string,
): string[] {
  const next = [...enabled];
  const add = (fid: string) => {
    if (next.includes(fid)) return;
    next.push(fid);
    for (const dep of featureById(catalog, fid)?.requires ?? []) add(dep);
  };
  add(id);
  return next;
}

/** Enabled features that declare `id` as a dependency (their toggles lock it). */
export function requiredBy(
  catalog: Catalog,
  enabled: readonly string[],
  id: string,
): string[] {
  return enabled.filter(
    (fid) =>
      fid !== id &&
      (featureById(catalog, fid)?.requires ?? []).includes(id),
  );
}

function defaultFeatureForKey(key: string): Feature {
  return {
    id: key,
    name: key,
    flag: key.toUpperCase(),
    pin_type:
      key.endsWith("_sda") || key.endsWith("_scl")
        ? "i2c"
        : key.includes("_cs") || key.includes("_sck") || key.includes("_mosi")
          ? "spi"
          : "digital_out",
  };
}

function preferredPinForKey(
  catalog: Catalog,
  board: Board,
  key: string,
): number | undefined {
  if (key.endsWith("_sda")) return board.default_i2c?.sda;
  if (key.endsWith("_scl")) return board.default_i2c?.scl;
  const builtInPin = builtInPinForKey(board, key);
  if (builtInPin !== undefined) return builtInPin;
  if (pinRoleCategory(key) === "spi_cs") {
    const feat = featureForPinKey(catalog, key);
    const metaDef =
      feat?.config_field_meta?.[key]?.default ?? feat?.config_defaults?.[key];
    return typeof metaDef === "number" ? metaDef : undefined;
  }
  return undefined;
}

function autoBoardPins(board: Board): number[] {
  const uart0Reserved = new Set(board.uart0_reserved_gpio ?? []);
  return boardPins(board).filter((p) => !uart0Reserved.has(p));
}

function orderedAutoKeys(board: Board, enabled: readonly string[]): string[] {
  const raw = enabled.flatMap((fid) => AUTO_PIN_FIELDS[fid] ?? []);
  // Assign shared I2C first, then onboard built_in_pins, so generic pins never steal them.
  const i2c = raw.filter((k) => k.endsWith("_sda") || k.endsWith("_scl"));
  const builtIn = raw.filter(
    (k) =>
      !k.endsWith("_sda") &&
      !k.endsWith("_scl") &&
      builtInPinForKey(board, k) !== undefined,
  );
  const rest = raw.filter(
    (k) =>
      !k.endsWith("_sda") &&
      !k.endsWith("_scl") &&
      builtInPinForKey(board, k) === undefined,
  );
  return [...i2c, ...builtIn, ...rest];
}

function pickValidSharedAware(
  candidates: number[],
  board: Board,
  feature: Feature,
  key: string,
  assigned: Readonly<Record<string, number>>,
): number | undefined {
  return candidates.find((pin) => {
    if (pinBlockReason(board, feature, pin, key) !== null) return false;
    return Object.entries(assigned).every(
      ([otherKey, otherPin]) => otherPin !== pin || canSharePin(key, otherKey),
    );
  });
}

function fillAutoPins(
  catalog: Catalog,
  board: Board,
  autoKeys: readonly string[],
  next: Record<string, number>,
): void {
  const autoPool = autoBoardPins(board);
  for (const key of autoKeys) {
    if (key in next) continue;
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);
    const preferred = preferredPinForKey(catalog, board, key);
    const candidates =
      preferred === undefined ? autoPool : [preferred, ...autoPool];
    const pick = pickValidSharedAware(candidates, board, feature, key, next);
    if (pick !== undefined) {
      next[key] = pick;
    }
  }
}

/**
 * Keep every valid pin choice, then fill the rest with defaults (I2C shares
 * default_i2c; built_in_pins honored first; SPI CS & exclusive pins get distinct
 * unused safe GPIOs excluding uart0_reserved_gpio).
 */
export function reconcilePins(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  current: Readonly<Record<string, number>>,
): Record<string, number> {
  const autoKeys = orderedAutoKeys(board, enabled);
  const enabledAllKeys = new Set(enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []));
  const next: Record<string, number> = {};

  for (const key of autoKeys) {
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);
    const value = current[key];
    if (value === undefined) continue;
    if (pinBlockReason(board, feature, value, key) !== null) continue;
    const collides = Object.entries(next).some(
      ([otherKey, otherPin]) => otherPin === value && !canSharePin(key, otherKey),
    );
    if (!collides) next[key] = value;
  }

  fillAutoPins(catalog, board, autoKeys, next);

  // Preserve valid optional pins (e.g., tft_sck_pin, ir_rx_pin) if explicitly supplied.
  for (const [key, value] of Object.entries(current)) {
    if (key in next || !enabledAllKeys.has(key)) continue;
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);
    if (pinBlockReason(board, feature, value, key) !== null) continue;
    const collides = Object.entries(next).some(
      ([otherKey, otherPin]) => otherPin === value && !canSharePin(key, otherKey),
    );
    if (!collides) next[key] = value;
  }

  return next;
}

/**
 * Resolve a preset's `default_config` pin values for a specific board.
 *
 * A preset is a *generic* recipe (e.g. "LoRa Mesh Sensor Node" with
 * `lora_cs_pin: 44`), so its pin values are only defaults. When the target board
 * documents a dedicated onboard pin (`built_in_pins.lora_cs` → GPIO 41 on the
 * XIAO ESP32-S3), that pin always wins, and any preset pin that lands on a
 * UART0-reserved GPIO is dropped rather than handed to the radio.
 *
 * This is deliberately separate from `assignPins`: a pin the *user* picked by
 * hand is never rewritten, only preset-supplied defaults are.
 */
export function resolvePresetPins(
  catalog: Catalog,
  board: Board,
  presetPins: Readonly<Record<string, number>>,
): Record<string, number> {
  const uart0 = new Set(board.uart0_reserved_gpio ?? []);
  const out: Record<string, number> = {};

  for (const [key, value] of Object.entries(presetPins)) {
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);
    const builtIn = builtInPinForKey(board, key);

    // The board's documented pin outranks the preset's generic default.
    if (builtIn !== undefined && builtIn !== value) {
      out[key] = builtIn;
      continue;
    }
    // Drop preset pins that would land on the serial console.
    if (uart0.has(value) && builtIn === undefined) continue;
    if (pinBlockReason(board, feature, value, key) !== null) continue;
    out[key] = value;
  }

  return out;
}

/**
 * Honour the user's explicit pin choices even when they collide, so a conflict
 * is surfaced as a live alert instead of being silently auto-corrected.
 *
 * Unset primary & SPI CS keys check board.built_in_pins first, then fill cleanly
 * with unused safe GPIOs (excluding uart0_reserved_gpio) while allowing shared I2C.
 */
export function assignPins(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  current: Readonly<Record<string, number>>,
): Record<string, number> {
  const autoKeys = orderedAutoKeys(board, enabled);
  const enabledAllKeys = new Set(enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []));
  const next: Record<string, number> = {};

  for (const [key, value] of Object.entries(current)) {
    if (!enabledAllKeys.has(key) && !EXTRA_PIN_KEYS.includes(key)) continue;
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);
    if (pinBlockReason(board, feature, value, key) !== null) continue;
    next[key] = value;
  }

  fillAutoPins(catalog, board, autoKeys, next);

  return next;
}



export type ConflictKind =
  | "strapping"
  | "input-only"
  | "duplicate"
  | "unavailable";

export interface PinConflict {
  kind: ConflictKind;
  severity: "error" | "warning";
  pin: number;
  /** Config keys involved (e.g. ["dht_pin", "relay_pin"]). */
  keys: string[];
  /** Feature ids involved, for labelling. */
  features: string[];
  message: string;
}

const PIN_KEY_LABEL: Record<string, string> = {
  dht_pin: "DHT22 data",
  relay_pin: "Relay output",
  oled_sda: "OLED SDA",
  oled_scl: "OLED SCL",
  bme_sda: "BME280 SDA",
  bme_scl: "BME280 SCL",
  mpu_sda: "MPU6050 SDA",
  mpu_scl: "MPU6050 SCL",
  pn532_sda: "PN532 SDA",
  pn532_scl: "PN532 SCL",
  tft_cs_pin: "TFT CS",
  sd_cs_pin: "SD CS",
  lora_cs_pin: "LoRa CS",
  ir_tx_pin: "IR TX Pin",
  ir_rx_pin: "IR RX Pin",
  cc1101_cs: "CC1101 CS",
  i2s_bclk: "I2S BCLK",
  i2s_lrc: "I2S LRC",
  i2s_dout: "I2S DOUT",
};

export function pinKeyLabel(key: string): string {
  return PIN_KEY_LABEL[key] ?? key.replace(/_/g, " ");
}

/**
 * Full GPIO & bus conflict checker covering every `*_pin`, `*_sda`, `*_scl`,
 * `*_cs*`, and I2S pin key. Allows shared I2C (`*_sda`/`*_scl`) and shared SPI
 * data/clock buses while flagging duplicate SPI Chip-Select (`*_cs*`) and
 * exclusive pin collisions.
 */
export function detectPinConflicts(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  pins: Readonly<Record<string, number>>,
): PinConflict[] {
  const conflicts: PinConflict[] = [];
  const enabledAllKeys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);
  const catalogFeatureOwned = new Set(Object.values(PIN_FIELDS).flat());

  // Check enabled catalog pin keys plus any explicitly passed/custom pin keys (e.g. cc1101_cs, i2s_*, pn532_*).
  const checkKeys = new Set<string>(enabledAllKeys);
  for (const key of Object.keys(pins)) {
    if (!isPinConfigKey(key)) continue;
    if (!catalogFeatureOwned.has(key) || checkKeys.has(key)) {
      checkKeys.add(key);
    }
  }

  const byPin = new Map<number, string[]>();

  for (const key of checkKeys) {
    const pin = pins[key];
    if (pin === undefined) continue;
    const feature = featureForPinKey(catalog, key) ?? defaultFeatureForKey(key);

    const blocked = pinBlockReason(board, feature, pin, key);
    if (blocked) {
      conflicts.push({
        kind: board.blocked_strapping_gpio.includes(pin)
          ? "strapping"
          : board.input_only_gpio.includes(pin)
            ? "input-only"
            : "unavailable",
        severity: "error",
        pin,
        keys: [key],
        features: [feature.id],
        message: `${pinKeyLabel(key)} is on GPIO${pin} — ${blocked}.`,
      });
    }

    const owners = byPin.get(pin) ?? [];
    owners.push(key);
    byPin.set(pin, owners);
  }

  for (const [pin, owners] of byPin) {
    if (owners.length < 2) continue;
    const roles = new Set(owners.map(pinRoleCategory));
    if (roles.size === 1 && isSharedBusRole([...roles][0]!)) {
      continue;
    }
    const features = [
      ...new Set(
        owners
          .map((key) => featureForPinKey(catalog, key)?.id ?? key)
          .filter(Boolean),
      ),
    ];
    const allCs = owners.every((k) => pinRoleCategory(k) === "spi_cs");
    conflicts.push({
      kind: "duplicate",
      severity: "error",
      pin,
      keys: owners,
      features,
      message: allCs
        ? `GPIO${pin} SPI Chip-Select conflict between ${owners.map(pinKeyLabel).join(" and ")}.`
        : `GPIO${pin} is assigned to ${owners.map(pinKeyLabel).join(" and ")}.`,
    });
  }

  return conflicts.sort((a, b) => a.pin - b.pin || a.kind.localeCompare(b.kind));
}
