/** Shape of features_catalog.json (the single source of truth for the build). */

export type PinType = "digital_io" | "digital_out" | "i2c" | "digital_in" | "spi";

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

export interface BuiltInPins {
  tft?: Record<string, number>;
  ir_tx?: number;
  lora_cs?: number;
  lora?: Record<string, number>;
  sd_spi?: Record<string, number>;
  buttons?: Record<string, number>;
  grove_i2c?: { sda: number; scl: number };
  keyboard?: Record<string, unknown>;
  neopixel?: number;
  mic?: Record<string, number>;
  sd?: Record<string, number>;
  spi?: Record<string, number>;
  speaker?: Record<string, number>;
  touch?: Record<string, number>;
  buzzer?: number;
  power_hold?: number;
  bat_adc?: number;
}

export interface Board {
  name: string;
  vendor?: string;
  platform: string;
  board_id: string;
  pio_board?: string;
  arduino_board_id?: string;
  arduino_variant?: string;
  framework: string;
  chip_family: string;
  flash_size_mb?: number;
  cdc_on_boot?: boolean;
  buildable?: boolean;
  safe_gpio: number[];
  input_only_gpio: number[];
  blocked_strapping_gpio: number[];
  flash_reserved_gpio?: number[];
  uart0_reserved_gpio?: number[];
  default_i2c?: { sda: number; scl: number };
  built_in_pins?: BuiltInPins;
  notes?: string;
}

export interface ConfigFieldMeta {
  required?: boolean;
  default?: string | number | boolean | null;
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
  config_field_meta?: Record<string, ConfigFieldMeta>;
  config_defaults?: Record<string, string | number | boolean>;
  pin_type?: PinType | null;
  allowed_vendors?: string[];
  allowed_chips?: string[];
  partition_requirement?: string;
  description?: string;
  notes?: string;
  forged?: boolean;
  source_repo?: string;
}

export interface PresetRecipe {
  id: string;
  name: string;
  board_id: string;
  features: string[];
  default_config?: Record<string, string | number | boolean>;
  description?: string;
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
  presets?: PresetRecipe[];
  partition_rules?: Record<string, PartitionRule> & { resolution?: string };
}
