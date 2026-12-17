import type { Board, Catalog, Feature } from "../types/catalog.ts";
import {
  PIN_FIELDS,
  featureById,
  featureForPinKey,
  pinBlockReason,
} from "./pins.ts";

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
};

export function pinKeyLabel(key: string): string {
  return PIN_KEY_LABEL[key] ?? key.replace(/_/g, " ");
}

/**
 * Every conflict implied by the *current* pin selection.
 *
 * This is intentionally a pure function of (board, enabled, pins) so the same
 * rules run for the inline row warnings, the summary banner, and the build gate.
 * A pin that `reconcilePins` already moved is not reported — the alerts describe
 * what the user can actually see in the dropdowns.
 */
export function detectPinConflicts(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  pins: Readonly<Record<string, number>>,
): PinConflict[] {
  const conflicts: PinConflict[] = [];
  const keys = enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);
  const byPin = new Map<number, string[]>();

  for (const key of keys) {
    const pin = pins[key];
    if (pin === undefined) continue;
    const feature = featureForPinKey(catalog, key);
    if (!feature) continue;

    const blocked = pinBlockReason(board, feature, pin);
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
    const features = owners
      .map((key) => featureForPinKey(catalog, key)?.id)
      .filter((id): id is string => Boolean(id));
    conflicts.push({
      kind: "duplicate",
      severity: "error",
      pin,
      keys: owners,
      features,
      message: `GPIO${pin} is assigned to ${owners.map(pinKeyLabel).join(" and ")}.`,
    });
  }

  return conflicts.sort((a, b) => a.pin - b.pin || a.kind.localeCompare(b.kind));
}

/**
 * Advisory warnings that are not hard errors: an OLED pair that does not match
 * the board's documented I2C pins will usually just not light up.
 */
export function detectPinWarnings(
  catalog: Catalog,
  board: Board,
  enabled: readonly string[],
  pins: Readonly<Record<string, number>>,
): PinConflict[] {
  const warnings: PinConflict[] = [];
  if (!enabled.includes("oled") || !board.default_i2c) return warnings;

  const { sda, scl } = board.default_i2c;
  const chosenSda = pins.oled_sda;
  const chosenScl = pins.oled_scl;
  if (chosenSda === undefined || chosenScl === undefined) return warnings;
  if (chosenSda === sda && chosenScl === scl) return warnings;

  const oled = featureById(catalog, "oled");
  warnings.push({
    kind: "unavailable",
    severity: "warning",
    pin: chosenSda,
    keys: ["oled_sda", "oled_scl"],
    features: [oled?.id ?? "oled"],
    message: `OLED is on SDA GPIO${chosenSda} / SCL GPIO${chosenScl}, but ${board.name} documents I2C on SDA GPIO${sda} / SCL GPIO${scl}.`,
  });
  return warnings;
}

/** Count of pins each enabled feature owns, for the "N pins" badges. */
export function pinKeysFor(enabled: readonly string[]): string[] {
  return enabled.flatMap((fid) => PIN_FIELDS[fid] ?? []);
}

export function featureHasPins(feature: Feature): boolean {
  return (PIN_FIELDS[feature.id] ?? []).length > 0;
}
