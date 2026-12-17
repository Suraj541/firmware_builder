/** Shape of features_catalog.json (the single source of truth for the build). */

export type PinType = "digital_io" | "digital_out" | "i2c" | "digital_in";

/**
 * Launcher-style feature groups. "All" is a UI-only filter and never appears on
 * a feature; the rest come from `features[].category` in the catalog.
 */
export const FEATURE_CATEGORIES = [
  "All",
  "Connectivity",
  "Sensors",
  "Displays & UI",
  "Actuators",
  "System",
] as const;

export type FeatureCategory = (typeof FEATURE_CATEGORIES)[number];

export interface Board {
  name: string;
  platform: string;
  board_id: string;
  framework: string;
  chip_family: string;
  flash_size_mb?: number;
  safe_gpio: number[];
  input_only_gpio: number[];
  blocked_strapping_gpio: number[];
  default_i2c?: { sda: number; scl: number };
  notes?: string;
}

export interface Feature {
  id: string;
  name: string;
  flag: string;
  category?: string;
  module?: string;
  requires?: string[];
  lib_deps?: string[];
  config_fields?: string[];
  optional_config_fields?: string[];
  pin_type?: PinType | null;
  partition_requirement?: string;
  notes?: string;
}

export interface PartitionRule {
  file: string;
  app_slots?: number;
  ota_capable?: boolean;
  app_size?: string;
  trigger_features?: string[];
  note?: string;
}

export interface Catalog {
  $schema_version?: string;
  boards: Record<string, Board>;
  features: Feature[];
  partition_rules?: Record<string, PartitionRule> & { resolution?: string };
}
