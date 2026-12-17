"use client";

import { useEffect, useRef, useState } from "react";
import type { AiSettings } from "@/lib/aiSettings";
import type { Board } from "@/types/catalog";

export type WorkspaceTab = "catalog" | "studio" | "simulator" | "flasher";

const CHIP_ARCH_LABEL: Record<string, string> = {
  ESP32: "Xtensa LX6",
  "ESP32-S2": "Xtensa LX7",
  "ESP32-S3": "Xtensa LX7",
  "ESP32-C3": "RISC-V",
  "ESP32-C5": "RISC-V",
  "ESP32-C6": "RISC-V Wi-Fi 6",
  "ESP32-H2": "RISC-V 802.15.4",
  "ESP32-P4": "RISC-V Dual HP",
  ESP8266: "Xtensa L106",
};

const M5_IOT_ORDER = new Set([
  "m5stack-stickc-plus2",
  "m5stack-cardputer",
  "m5stack-core2",
  "lilygo-t-display-s3",
  "seeed_xiao_esp32s3",
]);

export interface StitchHeaderProps {
  boards: Record<string, Board>;
  boardId: string;
  onSelectBoard: (boardId: string) => void;
  activeTab: WorkspaceTab;
  onSelectTab: (tab: WorkspaceTab) => void;
  aiSettings: AiSettings | null;
  onOpenAiSettings: () => void;
  building: boolean;
  readyToFlash: boolean;
}

export function StitchHeader({
  boards,
  boardId,
  onSelectBoard,
  activeTab,
  onSelectTab,
  aiSettings,
  onOpenAiSettings,
  building,
  readyToFlash,
}: StitchHeaderProps) {
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const selectedBoard = boards[boardId] ?? Object.values(boards)[0];
  const entries = Object.entries(boards).filter(([, b]) => b.buildable !== false);
  const featuredEntries = entries.filter(([id]) => M5_IOT_ORDER.has(id));
  const standardEntries = entries.filter(([id]) => !M5_IOT_ORDER.has(id));

  useEffect(() => {
    if (!dropdownOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(event.target as Node)
      ) {
        setDropdownOpen(false);
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDropdownOpen(false);
    };
    document.addEventListener("mousedown", handleOutside);
    window.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("keydown", handleKey);
    };
  }, [dropdownOpen]);

  const aiVerified = Boolean(aiSettings?.verifiedAt);
  const aiConfigured = Boolean(
    aiSettings?.baseUrl?.trim() && aiSettings?.model?.trim(),
  );

  const tabs: Array<{ id: WorkspaceTab; label: string; dot?: "running" | "ready" }> = [
    { id: "catalog", label: "Catalog" },
    { id: "studio", label: "Firmware Mixer" },
    {
      id: "simulator",
      label: "QEMU Simulator",
      dot: building ? "running" : undefined,
    },
    {
      id: "flasher",
      label: "WebUSB Flasher",
      dot: readyToFlash ? "ready" : undefined,
    },
  ];

  return (
    <header className="sticky top-0 z-30 bg-dark-surface-container-low border-b border-dark-outline-variant px-gutter-lg py-gutter-md">
      <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-gutter-md">
        {/* Left: Brand Logo & Subtitle */}
        <div className="flex items-center gap-gutter-md">
          <div className="w-10 h-10 rounded-md bg-dark-primary-container flex items-center justify-center text-dark-on-primary-container shrink-0">
            <span
              className="material-symbols-outlined"
              style={{ fontSize: "22px" }}
              aria-hidden="true"
            >
              memory
            </span>
          </div>
          <div className="flex flex-col">
            <h1 className="font-headline text-headline-md text-dark-on-surface leading-tight">
              ESP Firmware Studio
            </h1>
            <p className="font-body text-body-sm text-dark-on-surface-variant">
              Modular ESP32 / M5Stack Firmware Mixer &amp; QEMU Verifier
            </p>
          </div>
        </div>

        {/* Center: Target Hardware Selector Dropdown */}
        <div className="relative" ref={dropdownRef}>
          <button
            type="button"
            aria-expanded={dropdownOpen}
            aria-haspopup="listbox"
            onClick={() => setDropdownOpen((o) => !o)}
            className="inline-flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change ease-state-change focus-visible:outline focus-visible:outline-2 focus-visible:outline-dark-primary"
          >
            <span
              className="material-symbols-outlined text-dark-primary"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              developer_board
            </span>
            <span className="font-mono text-mono-md text-dark-on-surface max-w-[200px] sm:max-w-[260px] truncate">
              {selectedBoard?.name ?? boardId}
            </span>
            <span className="inline-flex items-center px-gutter-sm py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-mono-sm">
              {selectedBoard?.flash_size_mb ?? 4} MB
            </span>
            <span className="hidden md:inline-flex items-center px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-on-surface-variant font-mono text-mono-sm">
              {CHIP_ARCH_LABEL[selectedBoard?.chip_family ?? "ESP32"] ??
                selectedBoard?.chip_family ??
                "ESP32"}
            </span>
            <span
              className="material-symbols-outlined text-dark-on-surface-variant"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              expand_more
            </span>
          </button>

          {dropdownOpen ? (
            <div
              role="listbox"
              aria-label="Target Espressif Board"
              className="absolute left-1/2 -translate-x-1/2 mt-2 w-[420px] max-w-[94vw] rounded-lg bg-dark-surface-container border border-dark-outline-variant p-gutter-sm z-40 flex flex-col gap-gutter-xs max-h-[420px] overflow-y-auto shadow-2xl"
            >
              <div className="px-gutter-sm py-gutter-xs border-b border-dark-outline-variant flex items-center justify-between">
                <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                  M5Stack &amp; IoT Hardware Targets
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                  {entries.length} Boards
                </span>
              </div>

              {featuredEntries.length > 0 ? (
                <div className="flex flex-col gap-1 pt-1">
                  {featuredEntries.map(([id, b]) => (
                    <BoardOptionRow
                      key={id}
                      id={id}
                      board={b}
                      selected={id === boardId}
                      badge="M5 / IoT"
                      onPick={(picked) => {
                        onSelectBoard(picked);
                        setDropdownOpen(false);
                      }}
                    />
                  ))}
                </div>
              ) : null}

              <div className="px-gutter-sm pt-gutter-sm pb-gutter-xs border-t border-dark-outline-variant mt-1">
                <span className="font-label text-label-sm text-dark-on-surface-variant uppercase">
                  Espressif DevKits
                </span>
              </div>
              <div className="flex flex-col gap-1">
                {standardEntries.map(([id, b]) => (
                  <BoardOptionRow
                    key={id}
                    id={id}
                    board={b}
                    selected={id === boardId}
                    onPick={(picked) => {
                      onSelectBoard(picked);
                      setDropdownOpen(false);
                    }}
                  />
                ))}
              </div>
            </div>
          ) : null}
        </div>

        {/* Right: AI Provider Settings + Workspace Tabs */}
        <div className="flex flex-wrap items-center gap-gutter-md">
          <button
            type="button"
            onClick={onOpenAiSettings}
            className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change ease-state-change focus-visible:outline focus-visible:outline-2 focus-visible:outline-dark-primary"
          >
            <span
              className="material-symbols-outlined"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              settings
            </span>
            <span className="font-label text-label-lg">AI Provider Settings</span>
            <span
              className={`w-2 h-2 rounded-full ${
                aiVerified
                  ? "bg-safe"
                  : aiConfigured
                    ? "bg-caution"
                    : "bg-dark-outline"
              }`}
              title={
                aiVerified
                  ? "AI provider connection verified"
                  : aiConfigured
                    ? "AI provider configured (untested)"
                    : "Using deterministic C++ rules"
              }
            />
          </button>

          <div
            role="tablist"
            aria-label="Workspace mode"
            className="inline-flex flex-wrap items-center p-1 rounded-md bg-dark-surface-container-lowest border border-dark-outline-variant gap-1"
          >
            {tabs.map((tab) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  role="tab"
                  type="button"
                  aria-selected={selected}
                  onClick={() => onSelectTab(tab.id)}
                  className={`inline-flex items-center gap-1.5 px-gutter-md py-1.5 rounded transition-colors duration-state-change ease-state-change font-label text-label-lg ${
                    selected
                      ? "bg-dark-surface-container-high text-dark-primary"
                      : "text-dark-on-surface-variant hover:text-dark-on-surface"
                  }`}
                >
                  <span>{tab.label}</span>
                  {tab.dot === "running" ? (
                    <span className="w-2 h-2 rounded-full bg-dark-primary animate-pulse" />
                  ) : tab.dot === "ready" ? (
                    <span className="w-2 h-2 rounded-full bg-safe" />
                  ) : null}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </header>
  );
}

function BoardOptionRow({
  id,
  board,
  selected,
  badge,
  onPick,
}: {
  id: string;
  board: Board;
  selected: boolean;
  badge?: string;
  onPick: (id: string) => void;
}) {
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      onClick={() => onPick(id)}
      className={`w-full text-left flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded-md border transition-colors duration-state-change ${
        selected
          ? "bg-dark-surface-container-high border-dark-primary"
          : "bg-dark-surface-container-lowest border-transparent hover:border-dark-outline-variant"
      }`}
    >
      <div className="min-w-0 flex flex-col">
        <div className="flex items-center gap-gutter-xs">
          <span className="font-body text-label-lg text-dark-on-surface truncate">
            {board.name}
          </span>
          {badge ? (
            <span className="px-1.5 py-0.5 rounded bg-dark-primary-container/60 text-dark-primary font-mono text-[10px]">
              {badge}
            </span>
          ) : null}
        </div>
        <span className="font-mono text-mono-sm text-dark-on-surface-variant truncate">
          {id} · {board.chip_family}
        </span>
      </div>
      <div className="flex items-center gap-1.5 shrink-0">
        <span className="px-gutter-sm py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-mono-sm">
          {board.flash_size_mb ?? 4} MB
        </span>
        {selected ? (
          <span
            className="material-symbols-outlined text-dark-primary"
            style={{ fontSize: "18px" }}
            aria-hidden="true"
          >
            check
          </span>
        ) : null}
      </div>
    </button>
  );
}
