import type { Board, Catalog, Feature } from "../types/catalog";
import {
  PIN_FIELDS,
  detectPinConflicts,
  featureById,
  pinKeyLabel,
} from "./pins.ts";
import type { ConflictKind, PinConflict } from "./pins.ts";

export { detectPinConflicts, pinKeyLabel };
export type { ConflictKind, PinConflict };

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
