"use client";

import { useEffect, useRef, useState } from "react";
import { flashLayout, hex } from "@/lib/pipeline";
import type { DiscoverMergeResult } from "@/lib/studioApi";
import { API_ORIGIN, useEspWebTools } from "@/lib/useBuild";
import type { Board } from "@/types/catalog";

type EspInstallDetail = {
  state:
    | "initializing"
    | "preparing"
    | "erasing"
    | "writing"
    | "finished"
    | "error";
  message?: string;
  details?: { percentage?: number };
};

const STATE_PCT: Record<EspInstallDetail["state"], number> = {
  initializing: 12,
  preparing: 25,
  erasing: 45,
  writing: 75,
  finished: 100,
  error: 0,
};

export interface WebUSBFlasherProps {
  board: Board | null;
  result: DiscoverMergeResult | null;
  building: boolean;
  onOpenMixer: () => void;
}

export function WebUSBFlasher({
  board,
  result,
  building,
  onOpenMixer,
}: WebUSBFlasherProps) {
  const espLoaded = useEspWebTools();
  const btnWrapperRef = useRef<HTMLDivElement>(null);
  const [flashPhase, setFlashPhase] = useState<EspInstallDetail["state"] | "idle">(
    "idle",
  );
  const [flashPct, setFlashPct] = useState(0);
  const [flashNote, setFlashNote] = useState(
    "Connect ESP32 over USB-C and click Install via WebUSB below.",
  );
  const [serialLog, setSerialLog] = useState<string[]>([]);

  const webSerialSupported =
    typeof navigator !== "undefined" && "serial" in navigator;

  useEffect(() => {
    const el = btnWrapperRef.current?.querySelector("esp-web-install-button");
    if (!el) return;

    const handler = (event: Event) => {
      const detail = (event as CustomEvent<EspInstallDetail>).detail;
      if (!detail?.state) return;

      setFlashPhase(detail.state);
      const nextPct =
        detail.state === "writing" && typeof detail.details?.percentage === "number"
          ? Math.round(detail.details.percentage)
          : STATE_PCT[detail.state] ?? 0;
      setFlashPct(nextPct);

      const line =
        detail.state === "error"
          ? `[webusb] ERROR: ${detail.message ?? "Flash failed"}`
          : `[webusb] state=${detail.state}${detail.state === "writing" ? ` (${nextPct}%)` : ""}`;
      setFlashNote(
        detail.state === "finished"
          ? "Flash complete · SHA-256 verified & device reset!"
          : detail.state === "error"
            ? detail.message ?? "Web Serial flash interrupted."
            : `${detail.state.toUpperCase()} (${nextPct}%)`,
      );
      setSerialLog((prev) => [...prev, line]);
    };

    el.addEventListener("state-changed", handler);
    return () => el.removeEventListener("state-changed", handler);
  }, [espLoaded, result?.job_id]);

  const manifestUrl = result
    ? new URL(result.manifest_url, API_ORIGIN).toString()
    : "";
  const binUrl = result ? new URL(result.bin_url, API_ORIGIN).toString() : "";
  const fullImageUrl = result
    ? new URL(result.full_image_url, API_ORIGIN).toString()
    : "";
  const sourceZipUrl = result
    ? new URL(result.source_zip_url, API_ORIGIN).toString()
    : "";

  const layout = board ? flashLayout(board) : [];

  const step1Done =
    flashPhase === "preparing" ||
    flashPhase === "erasing" ||
    flashPhase === "writing" ||
    flashPhase === "finished";
  const step2Done =
    flashPhase === "erasing" ||
    flashPhase === "writing" ||
    flashPhase === "finished";
  const step3Done = flashPhase === "finished";
  const step4Done = flashPhase === "finished";

  return (
    <main className="flex-1 max-w-7xl w-full mx-auto p-gutter-lg grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-start">
      {/* LEFT COLUMN: WebUSB Serial Target, 3 Artifact Downloads & Partition Map */}
      <section
        aria-label="USB Serial Port and Downloadable Artifacts"
        className="lg:col-span-5 flex flex-col gap-gutter-md"
      >
        {/* WebUSB Install Card */}
        <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-start justify-between gap-gutter-sm">
            <div>
              <h2 className="font-headline text-headline-sm text-dark-on-surface">
                WebUSB Direct Programmer
              </h2>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                Chrome / Edge esp-web-tools over Web Serial
              </p>
            </div>
            <span
              className={`inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded font-label text-label-sm ${
                webSerialSupported
                  ? "bg-safe-container text-on-safe-container"
                  : "bg-caution-container text-on-caution-container"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  webSerialSupported ? "bg-safe" : "bg-caution"
                }`}
                aria-hidden="true"
              />
              <span>
                {webSerialSupported ? "Web Serial Ready" : "Use Chrome / Edge"}
              </span>
            </span>
          </header>

          <div className="bg-dark-surface-container-lowest border border-dark-outline-variant rounded-md p-gutter-md flex items-center gap-gutter-md">
            <div className="w-10 h-10 rounded-md bg-dark-surface-container-high border border-dark-outline-variant flex items-center justify-center text-dark-primary shrink-0">
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "20px" }}
                aria-hidden="true"
              >
                usb
              </span>
            </div>
            <div className="flex flex-col min-w-0">
              <span className="font-body text-body-md text-dark-on-surface truncate">
                {board?.name ?? "Select target board"}
              </span>
              <span className="font-mono text-mono-sm text-dark-on-surface-variant truncate">
                {board?.chip_family ?? "ESP32"} · {board?.flash_size_mb ?? 4} MB ·{" "}
                {result ? `job ${result.job_id.slice(0, 12)}` : "no binary compiled yet"}
              </span>
            </div>
          </div>

          <div ref={btnWrapperRef} className="w-full">
            {result && espLoaded ? (
              <esp-web-install-button manifest={manifestUrl} />
            ) : (
              <button
                type="button"
                disabled
                className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant opacity-60 cursor-not-allowed"
              >
                <span
                  className="material-symbols-outlined"
                  style={{ fontSize: "18px" }}
                  aria-hidden="true"
                >
                  usb
                </span>
                <span className="font-label text-label-lg">
                  {building
                    ? "Build & QEMU Verification in Progress..."
                    : result
                      ? "Loading esp-web-tools..."
                      : "Build Firmware First to Flash"}
                </span>
              </button>
            )}
          </div>

          {!result ? (
            <button
              type="button"
              onClick={onOpenMixer}
              className="w-full px-gutter-md py-1.5 rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary font-label text-label-sm"
            >
              Go to Firmware Mixer
            </button>
          ) : null}
        </article>

        {/* Downloadable Build Artifacts Card (All 3 Endpoints) */}
        <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-sm">
          <header className="flex items-center justify-between">
            <h3 className="font-headline text-headline-sm text-dark-on-surface">
              Downloadable Artifacts
            </h3>
            <span className="font-mono text-mono-sm text-dark-primary">
              {result?.size_bytes
                ? `${Math.round(result.size_bytes / 1024).toLocaleString()} KB app`
                : "3 outputs"}
            </span>
          </header>

          {result ? (
            <div className="flex flex-col gap-gutter-xs">
              <a
                href={binUrl}
                download={`${result.board_id}-${result.job_id.slice(0, 8)}-app.bin`}
                className="w-full inline-flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change"
              >
                <span className="inline-flex items-center gap-gutter-sm font-label text-label-lg">
                  <span
                    className="material-symbols-outlined text-dark-primary"
                    style={{ fontSize: "18px" }}
                    aria-hidden="true"
                  >
                    download
                  </span>
                  Download App .BIN
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                  0x10000
                </span>
              </a>

              <a
                href={fullImageUrl}
                download={`${result.board_id}-${result.job_id.slice(0, 8)}-full-4mb.bin`}
                className="w-full inline-flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change"
              >
                <span className="inline-flex items-center gap-gutter-sm font-label text-label-lg">
                  <span
                    className="material-symbols-outlined text-safe"
                    style={{ fontSize: "18px" }}
                    aria-hidden="true"
                  >
                    memory
                  </span>
                  Download 4MB Full Flash .BIN
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                  0x0 (merged)
                </span>
              </a>

              <a
                href={sourceZipUrl}
                download={`esp-firmware-${result.job_id.slice(0, 8)}.zip`}
                className="w-full inline-flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change"
              >
                <span className="inline-flex items-center gap-gutter-sm font-label text-label-lg">
                  <span
                    className="material-symbols-outlined text-dark-tertiary"
                    style={{ fontSize: "18px" }}
                    aria-hidden="true"
                  >
                    folder_zip
                  </span>
                  Download Merged C++ Source .ZIP
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                  PlatformIO
                </span>
              </a>

              <a
                href={manifestUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="pt-1 font-mono text-mono-sm text-dark-primary hover:underline text-right"
              >
                Inspect esp-web-tools manifest.json →
              </a>
            </div>
          ) : (
            <p className="font-body text-body-sm text-dark-on-surface-variant">
              Compile firmware in the Studio Mixer to unlock App .BIN, 4MB Full Flash .BIN, and Merged C++ Source .ZIP downloads.
            </p>
          )}
        </article>

        {/* Partition Offsets Table */}
        <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between">
            <h3 className="font-headline text-headline-sm text-dark-on-surface">
              Flash Partition Offset Map
            </h3>
            <span className="font-mono text-mono-sm text-dark-primary">
              {result?.partition ?? "auto"}
            </span>
          </header>

          <div className="rounded-md border border-dark-outline-variant overflow-hidden">
            <table className="w-full text-left border-collapse">
              <thead className="bg-dark-surface-container-lowest border-b border-dark-outline-variant">
                <tr>
                  <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                    Offset
                  </th>
                  <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                    Image
                  </th>
                  <th className="px-gutter-sm py-1.5 font-label text-label-sm text-dark-on-surface-variant">
                    Role
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-dark-outline-variant bg-dark-surface-container-low font-mono text-mono-sm">
                {layout.map((part) => (
                  <tr key={part.name}>
                    <td className="px-gutter-sm py-1.5 text-dark-primary">
                      {hex(part.offset)}
                    </td>
                    <td className="px-gutter-sm py-1.5 text-dark-on-surface">
                      {part.name}
                    </td>
                    <td className="px-gutter-sm py-1.5 text-dark-on-surface-variant">
                      {part.note}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </article>
      </section>

      {/* RIGHT COLUMN: Live Flashing Progress & esptool.js Console */}
      <section
        aria-label="Live Flashing Progress and Console"
        className="lg:col-span-7 flex flex-col gap-gutter-md"
      >
        <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <header className="flex items-center justify-between gap-gutter-sm">
            <div>
              <h2 className="font-headline text-headline-md text-dark-on-surface">
                Flashing Firmware to {board?.chip_family ?? "ESP32"}
              </h2>
              <p className="font-body text-body-sm text-dark-on-surface-variant">
                {flashNote}
              </p>
            </div>
            <span
              className={`font-mono text-headline-md tabular-nums ${
                flashPhase === "finished"
                  ? "text-safe"
                  : flashPhase === "error"
                    ? "text-blocked"
                    : "text-dark-primary"
              }`}
            >
              {flashPct}%
            </span>
          </header>

          <div className="w-full h-3 rounded-full bg-dark-surface-container-lowest border border-dark-outline-variant overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-state-change ${
                flashPhase === "finished"
                  ? "bg-safe"
                  : flashPhase === "error"
                    ? "bg-blocked"
                    : "bg-dark-primary"
              }`}
              style={{ width: `${flashPct}%` }}
            />
          </div>

          {/* 4-Stage Flash Stepper */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-gutter-sm pt-gutter-xs">
            <FlashStepBox label="1. Sync Stub" done={step1Done} active={flashPhase === "initializing"} />
            <FlashStepBox label="2. Erase Sectors" done={step2Done} active={flashPhase === "erasing"} />
            <FlashStepBox label="3. Write Flash" done={step3Done} active={flashPhase === "writing"} />
            <FlashStepBox label="4. Hard Reset" done={step4Done} active={false} />
          </div>
        </article>

        <article className="bg-dark-surface-container border border-dark-outline-variant rounded-lg overflow-hidden flex flex-col">
          <header className="bg-dark-surface-container-low border-b border-dark-outline-variant px-gutter-lg py-gutter-sm flex items-center justify-between">
            <div className="flex items-center gap-gutter-sm">
              <span
                className="material-symbols-outlined text-dark-primary"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                terminal
              </span>
              <h3 className="font-headline text-headline-sm text-dark-on-surface">
                WebUSB / esptool.js Programmer Log
              </h3>
            </div>
            <span className="font-mono text-mono-sm text-dark-on-surface-variant">
              WebSerial API
            </span>
          </header>
          <pre className="bg-dark-surface-container-lowest p-gutter-lg font-mono text-mono-sm text-dark-on-surface-variant overflow-x-auto h-80 overflow-y-auto leading-relaxed whitespace-pre-wrap">
            {serialLog.length > 0
              ? serialLog.join("\n")
              : result
                ? `Manifest ready: ${manifestUrl}\nTarget: ${result.board_name} (${result.chip_family})\nPartition: ${result.partition}\nFeatures: ${result.features.join(", ") || "base"}\n\nClick the WebUSB Install button on the left to flash over USB.`
                : "Waiting for compiled firmware manifest..."}
          </pre>
        </article>
      </section>
    </main>
  );
}

function FlashStepBox({
  label,
  done,
  active,
}: {
  label: string;
  done: boolean;
  active: boolean;
}) {
  return (
    <div
      className={`rounded-md p-gutter-sm flex items-center gap-1.5 border ${
        done
          ? "bg-dark-surface-container-high border-safe"
          : active
            ? "bg-dark-surface-container-high border-dark-primary"
            : "bg-dark-surface-container-low border-dark-outline-variant"
      }`}
    >
      <span
        className={`material-symbols-outlined ${
          done
            ? "text-safe"
            : active
              ? "text-dark-primary animate-pulse"
              : "text-dark-on-surface-variant"
        }`}
        style={{ fontSize: "16px" }}
        aria-hidden="true"
      >
        {done ? "check_circle" : active ? "bolt" : "verified"}
      </span>
      <span
        className={`font-label text-label-sm ${
          done
            ? "text-dark-on-surface"
            : active
              ? "text-dark-primary"
              : "text-dark-on-surface-variant"
        }`}
      >
        {label}
      </span>
    </div>
  );
}
