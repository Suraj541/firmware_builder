"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { AiSettings } from "@/lib/aiSettings";
import type { Board } from "@/types/catalog";

export type WorkspaceTab = "catalog" | "splitter" | "studio" | "simulator" | "flasher";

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

const BRAND_PRIORITY = [
  "All",
  "Featured",
  "M5Stack",
  "LilyGO",
  "Waveshare",
  "Heltec",
  "Seeed Studio",
  "Adafruit",
  "SparkFun",
  "Espressif",
  "WEMOS / LOLIN",
] as const;

const CHIP_FILTERS = [
  "All",
  "ESP32",
  "ESP32-S3",
  "ESP32-C3",
  "ESP32-C5",
  "ESP32-C6",
  "ESP32-S2",
  "ESP32-H2",
  "ESP32-P4",
  "ESP8266",
] as const;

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
  splitSelectedCount?: number;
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
  splitSelectedCount = 0,
}: StitchHeaderProps) {
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [boardQuery, setBoardQuery] = useState("");
  const [brandFilter, setBrandFilter] = useState<string>("All");
  const [chipFilter, setChipFilter] = useState<string>("All");
  const dropdownRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  const selectedBoard = boards[boardId] ?? Object.values(boards)[0];

  const buildableEntries = useMemo(
    () =>
      Object.entries(boards).filter(([, b]) => b.buildable !== false),
    [boards],
  );

  const filteredEntries = useMemo(() => {
    const tokens = boardQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return buildableEntries.filter(([id, b]) => {
      const vendor = b.vendor ?? "Community / Other";
      if (brandFilter === "Featured" && !M5_IOT_ORDER.has(id)) return false;
      if (
        brandFilter !== "All" &&
        brandFilter !== "Featured" &&
        vendor !== brandFilter
      ) {
        return false;
      }
      if (chipFilter !== "All" && b.chip_family !== chipFilter) return false;
      if (tokens.length === 0) return true;
      const haystack = [
        id,
        b.board_id ?? "",
        b.arduino_board_id ?? "",
        b.arduino_variant ?? "",
        b.name ?? "",
        b.chip_family ?? "",
        vendor,
      ]
        .join(" ")
        .toLowerCase();
      return tokens.every((tok) => haystack.includes(tok));
    });
  }, [buildableEntries, boardQuery, brandFilter, chipFilter]);

  const groupedVisible = useMemo(() => {
    const groups = new Map<string, Array<[string, Board]>>();
    for (const [id, b] of filteredEntries) {
      const groupName =
        brandFilter === "Featured"
          ? "Featured M5Stack & IoT Targets"
          : (b.vendor ?? "Community / Other");
      const arr = groups.get(groupName) ?? [];
      arr.push([id, b]);
      groups.set(groupName, arr);
    }
    return [...groups.entries()];
  }, [filteredEntries, brandFilter]);

  useEffect(() => {
    if (!dropdownOpen) return;
    const t = window.setTimeout(() => searchInputRef.current?.focus(), 20);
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
      window.clearTimeout(t);
      document.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("keydown", handleKey);
    };
  }, [dropdownOpen]);

  const aiVerified = Boolean(aiSettings?.verifiedAt);
  const aiConfigured = Boolean(
    aiSettings?.baseUrl?.trim() && aiSettings?.model?.trim(),
  );

  const tabs: Array<{
    id: WorkspaceTab;
    label: string;
    icon?: string;
    badge?: number;
    dot?: "running" | "ready";
  }> = [
    { id: "catalog", label: "Catalog" },
    {
      id: "splitter",
      label: "Feature Splitter",
      icon: "call_split",
      badge: splitSelectedCount,
    },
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
              Modular ESP32 / M5Stack Forge · {buildableEntries.length} Targets
            </p>
          </div>
        </div>

        {/* Center: Searchable Brand-Grouped Hardware Board Combobox */}
        <div className="relative" ref={dropdownRef}>
          <button
            type="button"
            disabled={building}
            title={
              building
                ? "Cancel active build before switching target board"
                : "Switch target ESP32 / ESP8266 board"
            }
            aria-expanded={dropdownOpen && !building}
            aria-haspopup="listbox"
            onClick={() => {
              if (building) return;
              setDropdownOpen((o) => !o);
            }}
            className="inline-flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change ease-state-change focus-visible:outline focus-visible:outline-2 focus-visible:outline-dark-primary disabled:opacity-55 disabled:cursor-not-allowed disabled:hover:border-dark-outline-variant"
          >
            <span
              className="material-symbols-outlined text-dark-primary"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              developer_board
            </span>
            <span className="font-mono text-mono-md text-dark-on-surface max-w-[190px] sm:max-w-[250px] truncate">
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
              {building ? "lock" : "expand_more"}
            </span>
          </button>

          {dropdownOpen && !building ? (
            <div
              role="listbox"
              aria-label="Searchable Espressif Target Board Combobox"
              className="absolute left-1/2 -translate-x-1/2 mt-2 w-[500px] max-w-[95vw] rounded-lg bg-dark-surface-container border border-dark-outline-variant p-gutter-sm z-40 flex flex-col gap-gutter-xs shadow-2xl"
            >
              {/* Search Bar + Total Count */}
              <div className="flex items-center justify-between gap-2 px-1 pt-0.5">
                <span className="font-label text-label-sm text-dark-primary uppercase">
                  All Installed ESP32 / ESP8266 Boards
                </span>
                <span className="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">
                  {filteredEntries.length} / {buildableEntries.length}
                </span>
              </div>

              <div className="relative flex items-center">
                <span
                  aria-hidden="true"
                  className="material-symbols-outlined text-dark-on-surface-variant absolute left-2.5 pointer-events-none"
                  style={{ fontSize: "17px" }}
                >
                  search
                </span>
                <input
                  ref={searchInputRef}
                  type="search"
                  value={boardQuery}
                  onChange={(e) => setBoardQuery(e.target.value)}
                  placeholder="Search Seeed XIAO, M5Stack, Waveshare, Heltec, LilyGO, ESP32-C5/S3..."
                  className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant pl-8 pr-gutter-sm py-1.5 font-body text-body-sm text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
                />
              </div>

              {/* Quick Brand Filter Row */}
              <div className="flex flex-wrap gap-1 pt-0.5">
                {BRAND_PRIORITY.map((brand) => {
                  const active = brandFilter === brand;
                  return (
                    <button
                      key={brand}
                      type="button"
                      onClick={() => setBrandFilter(brand)}
                      className={`px-2 py-0.5 rounded-full font-label text-[11px] transition-colors ${
                        active
                          ? "bg-dark-primary text-dark-on-primary"
                          : "bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-on-surface-variant hover:text-dark-on-surface"
                      }`}
                    >
                      {brand}
                    </button>
                  );
                })}
              </div>

              {/* Quick Chip Family Row */}
              <div className="flex flex-wrap gap-1 pb-1 border-b border-dark-outline-variant">
                {CHIP_FILTERS.map((cf) => {
                  const active = chipFilter === cf;
                  return (
                    <button
                      key={cf}
                      type="button"
                      onClick={() => setChipFilter(cf)}
                      className={`px-1.5 py-0.5 rounded font-mono text-[10px] transition-colors ${
                        active
                          ? "bg-dark-secondary-container text-dark-primary border border-dark-primary"
                          : "bg-dark-surface-container-low text-dark-on-surface-variant border border-dark-outline-variant"
                      }`}
                    >
                      {cf}
                    </button>
                  );
                })}
              </div>

              {/* Scrollable Brand-Grouped Results */}
              <div className="flex flex-col gap-1.5 max-h-[340px] overflow-y-auto pr-1">
                {groupedVisible.length === 0 ? (
                  <p className="px-gutter-sm py-gutter-md font-body text-body-sm text-dark-on-surface-variant text-center">
                    No boards matched &ldquo;{boardQuery}&rdquo;. Clear filters or search another term.
                  </p>
                ) : (
                  groupedVisible.map(([groupName, items]) => (
                    <div key={groupName} className="flex flex-col gap-1">
                      <div className="sticky top-0 z-10 bg-dark-surface-container/95 px-gutter-xs py-0.5 font-label text-[11px] text-dark-primary uppercase border-b border-dark-outline-variant/50">
                        {groupName} ({items.length})
                      </div>
                      {items.map(([id, b]) => (
                        <BoardOptionRow
                          key={id}
                          id={id}
                          board={b}
                          selected={id === boardId}
                          badge={M5_IOT_ORDER.has(id) ? "Curated" : undefined}
                          onPick={(picked) => {
                            onSelectBoard(picked);
                            setDropdownOpen(false);
                          }}
                        />
                      ))}
                    </div>
                  ))
                )}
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
                  className={`inline-flex items-center gap-1.5 px-gutter-md py-1.5 rounded transition-colors duration-state-change ease-state-change font-label text-label-lg whitespace-nowrap ${
                    selected
                      ? "bg-dark-surface-container-high text-dark-primary"
                      : "text-dark-on-surface-variant hover:text-dark-on-surface"
                  }`}
                >
                  {tab.icon ? (
                    <span
                      className="material-symbols-outlined"
                      style={{ fontSize: "16px" }}
                      aria-hidden="true"
                    >
                      {tab.icon}
                    </span>
                  ) : null}
                  <span>{tab.label}</span>
                  {tab.badge !== undefined && tab.badge > 0 ? (
                    <span
                      aria-label={`${tab.badge} split functions selected`}
                      className="px-1.5 py-0.5 rounded-full bg-dark-primary text-dark-on-primary font-mono text-[10px] leading-none tabular-nums"
                    >
                      {tab.badge}
                    </span>
                  ) : null}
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
