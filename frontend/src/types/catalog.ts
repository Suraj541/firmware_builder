/** Shape of features_catalog.json (the single source of truth for the build). */

export type PinType = "digital_io" | "digital_out" | "i2c" | "digital_in";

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
}

export interface Feature {
  id: string;
  name: string;
  flag: string;
  module?: string;
  requires?: string[];
  lib_deps?: string[];
  config_fields?: string[];
  optional_config_fields?: string[];
  pin_type?: PinType | null;
  notes?: string;
}

export interface Catalog {
  $schema_version?: string;
  boards: Record<string, Board>;
  features: Feature[];
}
