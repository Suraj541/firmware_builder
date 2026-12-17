import type { Board, Catalog, Feature } from "../types/catalog";

/** GPIO config keys owned by each feature. */
export const PIN_FIELDS: Record<string, readonly string[]> = {
  dht22: ["dht_pin"],
  relay: ["relay_pin"],
  oled: ["oled_sda", "oled_scl"],
  bme280: ["bme_sda", "bme_scl"],
  mpu6050: ["mpu_sda", "mpu_scl"],
  ultrasonic: ["ultrasonic_trig_pin", "ultrasonic_echo_pin"],
  servo: ["servo_pin"],
  neopixel: ["neopixel_pin"],
  tft: ["tft_cs_pin", "tft_dc_pin", "tft_rst_pin", "tft_sck_pin", "tft_mosi_pin", "tft_bl_pin"],
  sd_logger: ["sd_cs_pin", "sd_sck_pin", "sd_miso_pin", "sd_mosi_pin"],
};

export const ALL_PIN_KEYS: ReadonlySet<string> = new Set(
  Object.values(PIN_FIELDS).flat(),
);

// A role needs output capability whenever the firmware drives the line:
// relay = push-pull output, DHT22 = the MCU pulls the bus low for the start
// signal, I2C = open-drain output. Only a read-only role may sit on an
// input-only pin such as ESP32 GPIO34-39.
const DRIVES_LINE: Record<string, boolean> = {
  digital_out: true,
  digital_io: true,
  i2c: true,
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

/** Why `pin` cannot be used for `feature`, or null when it is usable. */
export function pinBlockReason(
  board: Board,
  feature: Feature,
  pin: number,
): string | null {
  if (board.blocked_strapping_gpio.includes(pin)) {
    return "strapping pin, blocked";
  }
  if (drivesLine(feature) && board.input_only_gpio.includes(pin)) {
    return "input-only pin";
  }
  return null;
}

export function pinOptions(
  board: Board,
  feature: Feature,
  taken: ReadonlyMap<number, string> = new Map(),
): PinOption[] {
  return boardPins(board).map((pin) => {
    const blocked = pinBlockReason(board, feature, pin);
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

/**
 * Keep every valid pin choice, then fill the rest with defaults (OLED prefers
 * the board I2C pair). Guarantees one pin per key and no shared pins.
 */
export function reconcilePins(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  current: Readonly<Record<string, number>>,
): Record<string, number> {
  const keys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);
  const next: Record<string, number> = {};
  const taken = new Set<number>();

  for (const key of keys) {
    const feature = featureForPinKey(catalog, key);
    const value = current[key];
    if (!feature || value === undefined) continue;
    if (pinBlockReason(board, feature, value) === null && !taken.has(value)) {
      next[key] = value;
      taken.add(value);
    }
  }

  for (const key of keys) {
    if (key in next) continue;
    const feature = featureForPinKey(catalog, key);
    if (!feature) continue;
    const preferred =
      key === "oled_sda"
        ? board.default_i2c?.sda
        : key === "oled_scl"
          ? board.default_i2c?.scl
          : undefined;
    const candidates =
      preferred === undefined ? boardPins(board) : [preferred, ...boardPins(board)];
    const pick = candidates.find(
      (pin) => pinBlockReason(board, feature, pin) === null && !taken.has(pin),
/**
 * Honour the user's explicit pin choices even when they collide, so a conflict
 * is surfaced as a live alert instead of being silently auto-corrected.
 *
 * A pin that is hard-blocked (strapping / input-only) is still repaired,
 * because the dropdown cannot offer it. Unset keys are filled with defaults,
 * skipping pins already in use to avoid creating conflicts by default.
 */
export function assignPins(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  current: Readonly<Record<string, number>>,
): Record<string, number> {
  const keys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);
  const next: Record<string, number> = {};
  const taken = new Set<number>();

  for (const key of keys) {
    const feature = featureForPinKey(catalog, key);
    const value = current[key];
    if (!feature || value === undefined) continue;
    if (pinBlockReason(board, feature, value) !== null) continue;
    // Duplicates are intentionally preserved here: detectPinConflicts reports
    // them and the Launcher blocks the build until they are resolved.
    next[key] = value;
    taken.add(value);
  }

  for (const key of keys) {
    if (key in next) continue;
    const feature = featureForPinKey(catalog, key);
    if (!feature) continue;
    const preferred =
      key === "oled_sda"
        ? board.default_i2c?.sda
        : key === "oled_scl"
          ? board.default_i2c?.scl
          : undefined;
    const candidates =
      preferred === undefined ? boardPins(board) : [preferred, ...boardPins(board)];
    const pick = candidates.find(
      (pin) => pinBlockReason(board, feature, pin) === null && !taken.has(pin),
    );
    if (pick !== undefined) {
      next[key] = pick;
      taken.add(pick);
    }
  }

  return next;
}

    );
    if (pick !== undefined) {
      next[key] = pick;
      taken.add(pick);
    }
  }

  return next;
}
