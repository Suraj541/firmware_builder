import { PIN_FIELDS } from "./pins.ts";
import type { BuildRequestPayload } from "./useBuild.ts";
import type { Catalog } from "../types/catalog.ts";

/**
 * Shape the POST body: only keys owned by the enabled features (required
 * config fields plus the GPIO keys we assign). The backend rejects unknown
 * keys (extra="forbid"), so values for features toggled off must not be sent.
 */
export function buildPayload(
  catalog: Catalog,
  boardId: string,
  enabled: readonly string[],
  config: Readonly<Record<string, string>>,
  pins: Readonly<Record<string, number>>,
): BuildRequestPayload {
  const keys = catalog.features
    .filter((feature) => enabled.includes(feature.id))
    .flatMap((feature) => [
      ...(feature.config_fields ?? []),
      ...(PIN_FIELDS[feature.id] ?? []),
    ]);
  const payloadConfig: Record<string, string | number> = {};
  for (const key of keys) {
    if (key in pins) payloadConfig[key] = pins[key];
    else if (config[key] !== undefined) payloadConfig[key] = config[key];
  }
  return { board_id: boardId, features: [...enabled], config: payloadConfig };
}

