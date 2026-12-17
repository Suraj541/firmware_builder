import type { Board, Catalog } from "@/types/catalog";

/**
 * The four stages shown in the Build & Simulation Console.
 *
 * Stages 1-2 are real: stage 1 is the same validation the backend re-runs, and
 * stage 2 is a live POST /api/build. Stages 3-4 are *simulated / user-driven*:
 * there is no serial link to a physical board from a browser, so stage 3 boots
 * the configuration in a model and stage 4 hands the real manifest to
 * <esp-web-install-button>. The UI labels this honestly rather than pretending
 * a device was contacted.
 */
export const BUILD_STAGES = [
  {
    id: "validate",
    label: "AI Rule Validation",
    detail: "Catalog + GPIO + dependency rules",
  },
  {
    id: "compile",
    label: "C++ Feature Merge & Compile",
    detail: "PlatformIO build via /api/build",
  },
  {
    id: "boot",
    label: "Simulated Environment Boot Test",
    detail: "Model the boot sequence and heap budget",
  },
  {
    id: "flash",
    label: "Flash .bin via USB",
    detail: "esp-web-install-button over Web Serial",
  },
] as const;

export type StageId = (typeof BUILD_STAGES)[number]["id"];
export type StageStatus = "pending" | "running" | "success" | "error" | "skipped" | "warning";

export interface ConsoleLine {
  stage: StageId;
  level: "info" | "ok" | "warn" | "error";
  text: string;
  /** ms since the run started, for the gutter. */
  at: number;
}

export interface StageState {
  status: StageStatus;
  /** 0..1, drives the progress bar. */
  progress: number;
  /** One-line result shown next to the stage name. */
  summary?: string;
  startedAt?: number;
  endedAt?: number;
}

export type PipelineState = Record<StageId, StageState>;

export function initialPipeline(): PipelineState {
  return {
    validate: { status: "pending", progress: 0 },
    compile: { status: "pending", progress: 0 },
    boot: { status: "pending", progress: 0 },
    flash: { status: "pending", progress: 0 },
  };
}

/** Flash geometry that mirrors backend/compiler.py's manifest contract. */
export interface FlashPart {
  name: string;
  offset: number;
  note: string;
}

/**
 * The same layout backend/compiler.py emits in the esp-web-tools manifest.
 * Kept in sync by the `flash-layout` test in lib/pipeline.test.ts.
 */
export function flashLayout(board: Board): FlashPart[] {
  const isEsp32 = board.chip_family.startsWith("ESP32");
  if (!isEsp32) {
    return [{ name: "firmware.bin", offset: 0x0, note: "single combined image" }];
  }
  return [
    { name: "bootloader.bin", offset: 0x1000, note: "2nd-stage bootloader" },
    { name: "partitions.bin", offset: 0x8000, note: "partition table" },
    { name: "boot_app0.bin", offset: 0xe000, note: "otadata seed" },
    { name: "firmware.bin", offset: 0x10000, note: "application image" },
  ];
}

export function hex(value: number): string {
  return `0x${value.toString(16).toUpperCase()}`;
}

/** Partition rule the backend will pick for this feature set. */
export function resolvePartition(
  catalog: Catalog,
  enabled: readonly string[],
): { file: string; otaCapable: boolean; appSize?: string } {
  const rules = catalog.partition_rules;
  const fallback = { file: "huge_app.csv", otaCapable: false };
  if (!rules) return fallback;

  for (const fid of enabled) {
    const requirement = catalog.features.find((f) => f.id === fid)?.partition_requirement;
    if (requirement && rules[requirement]) {
      const rule = rules[requirement]!;
      return {
        file: rule.file,
        otaCapable: rule.ota_capable ?? false,
        ...(rule.app_size ? { appSize: rule.app_size } : {}),
      };
    }
  }
  const def = rules.default;
  if (!def) return fallback;
  return {
    file: def.file,
    otaCapable: def.ota_capable ?? false,
    ...(def.app_size ? { appSize: def.app_size } : {}),
  };
}
