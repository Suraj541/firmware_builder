"use client";

import { useEffect, useState } from "react";
import { featureEstimatedDeltaBytes } from "@/lib/payload";
import { featureCompatibilityError } from "@/lib/pins";
import { searchM5Burner } from "@/lib/studioApi";
import type { M5BurnerItem } from "@/lib/studioApi";
import type { Board, Feature } from "@/types/catalog";

const MARKETPLACE_CATEGORIES = [
  "All",
  "M5Stack Hardware",
  "Wi-Fi & BLE",
  "IR & RF",
  "Mesh & LoRa",
  "Sensors & UI",
  "Web & Storage",
] as const;

type MarketplaceCategory = (typeof MARKETPLACE_CATEGORIES)[number];

const CATEGORY_TO_M5_QUERY: Record<MarketplaceCategory, string> = {
  All: "",
  "M5Stack Hardware": "m5unified stickc cardputer display",
  "Wi-Fi & BLE": "wifi ble scanner mqtt",
  "IR & RF": "ir remote infrared tv",
  "Mesh & LoRa": "lora espnow mesh",
  "Sensors & UI": "oled bme280 dht sensor",
  "Web & Storage": "web portal sd littlefs ota",
};

const FEATURE_TO_MKT_CAT: Record<string, MarketplaceCategory> = {
  m5_unified: "M5Stack Hardware",
  wifi: "Wi-Fi & BLE",
  mqtt: "Wi-Fi & BLE",
  net_scanner: "Wi-Fi & BLE",
  ir_remote: "IR & RF",
  espnow_mesh: "Mesh & LoRa",
  lora_radio: "Mesh & LoRa",
  dht22: "Sensors & UI",
  bme280: "Sensors & UI",
  mpu6050: "Sensors & UI",
  ultrasonic: "Sensors & UI",
  oled: "Sensors & UI",
  tft: "Sensors & UI",
  neopixel: "Sensors & UI",
  relay: "Web & Storage",
  servo: "Sensors & UI",
  ota: "Web & Storage",
  web_portal: "Web & Storage",
  sd_logger: "Web & Storage",
  deep_sleep: "M5Stack Hardware",
  usb_hid: "Sensors & UI",
};

export interface ComponentCatalogProps {
  board: Board | null;
  features: Feature[];
  enabledFeatures: readonly string[];
  requestedFunctions: readonly string[];
  building?: boolean;
  onToggleFeature: (featureId: string, enabled: boolean) => void;
  onAddFunctions: (fns: string[], featureIds?: string[]) => void;
  onCancelBuild?: () => void;
  onOpenMixer: () => void;
}

function inferFeatureIdsFromM5Item(item: M5BurnerItem): string[] {
  const hay = `${item.name} ${item.description} ${item.tags.join(" ")}`.toLowerCase();
  const ids = new Set<string>();
  if (/\bir\b|infrared|remote|tvbgone|nec/.test(hay)) ids.add("ir_remote");
  if (/wifi|wi-fi|scan|beacon|ble|bluetooth/.test(hay)) ids.add("net_scanner");
  if (/lora|sx126|sx127/.test(hay)) ids.add("lora_radio");
  if (/espnow|esp-now|mesh/.test(hay)) ids.add("espnow_mesh");
  if (/web|portal|http|file|littlefs/.test(hay)) ids.add("web_portal");
  if (/mqtt/.test(hay)) {
    ids.add("mqtt");
    ids.add("wifi");
  }
  if (/m5|stick|cardputer|core2|display|lcd/.test(hay)) ids.add("m5_unified");
  if (/rgb|led|neopixel/.test(hay)) ids.add("neopixel");
  return [...ids];
}

export function ComponentCatalog({
  board,
  features,
  enabledFeatures,
  requestedFunctions,
  building = false,
  onToggleFeature,
  onAddFunctions,
  onCancelBuild,
  onOpenMixer,
}: ComponentCatalogProps) {
  const [query, setQuery] = useState("");
  const [activeCat, setActiveCat] = useState<MarketplaceCategory>("All");
  const [m5State, setM5State] = useState<{
    searchKey: string;
    items: M5BurnerItem[];
    source: "live" | "cache";
    total: number;
    error: string | null;
  }>({
    searchKey: "",
    items: [],
    source: "cache",
    total: 0,
    error: null,
  });

  const effectiveQ =
    query.trim() || CATEGORY_TO_M5_QUERY[activeCat] || "m5unified ir wifi";
  const currentSearchKey = `${board?.board_id ?? ""}|${effectiveQ}`;

  useEffect(() => {
    const controller = new AbortController();

    const timer = window.setTimeout(async () => {
      try {
        const res = await searchM5Burner(
          {
            q: effectiveQ,
            board: board?.board_id,
            limit: 9,
          },
          controller.signal,
        );
        setM5State({
          searchKey: currentSearchKey,
          items: res.items,
          source: res.source,
          total: res.total_matches,
          error: null,
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setM5State((prev) => ({
          ...prev,
          searchKey: currentSearchKey,
          error: (err as Error).message || "Unable to query M5Burner feed",
        }));
      }
    }, 180);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [effectiveQ, currentSearchKey, board?.board_id]);

  const m5Loading = m5State.searchKey !== currentSearchKey;
  const { items: m5Items, source: m5Source, total: m5Total, error: m5Error } = m5State;

  const filteredDrivers = features.filter((feat) => {
    const mktCat = FEATURE_TO_MKT_CAT[feat.id] ?? "Sensors & UI";
    const catOk = activeCat === "All" || mktCat === activeCat;
    const q = query.trim().toLowerCase();
    const qOk =
      !q ||
      feat.name.toLowerCase().includes(q) ||
      feat.id.toLowerCase().includes(q) ||
      (feat.description ?? "").toLowerCase().includes(q) ||
      (feat.notes ?? "").toLowerCase().includes(q);
    return catOk && qOk;
  });

  return (
    <main className="flex-1 max-w-7xl w-full mx-auto p-gutter-lg flex flex-col gap-gutter-lg">
      {/* Active Build Lock Banner */}
      {building ? (
        <div
          role="status"
          className="rounded-lg bg-caution-container/25 border border-caution/60 px-gutter-lg py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-sm"
        >
          <div className="flex items-center gap-gutter-sm">
            <span
              className="material-symbols-outlined text-caution"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              lock
            </span>
            <span className="font-body text-body-sm text-on-caution-container">
              Build in progress — module additions and recipe changes are locked until the active job finishes or is cancelled.
            </span>
          </div>
          <div className="flex items-center gap-gutter-xs">
            {onCancelBuild ? (
              <button
                type="button"
                onClick={onCancelBuild}
                className="inline-flex items-center gap-1 px-gutter-md py-1 rounded-md bg-blocked-container border border-blocked text-on-blocked-container hover:bg-blocked/30 font-label text-label-sm"
              >
                <span className="material-symbols-outlined" style={{ fontSize: "15px" }} aria-hidden="true">
                  cancel
                </span>
                <span>Cancel Build</span>
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Top Filter & Search Header */}
      <section className="bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
        <div className="flex flex-wrap items-center justify-between gap-gutter-md">
          <div>
            <h2 className="font-headline text-headline-lg text-dark-on-surface">
              Component Library &amp; M5Burner Function Marketplace
            </h2>
            <p className="font-body text-body-md text-dark-on-surface-variant">
              Discover top-liked &amp; most-downloaded community firmwares (metadata-only, zero .bin pre-downloading) and toggle open-source C++ drivers into your active recipe.
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenMixer}
            className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary transition-colors duration-state-change"
          >
            <span
              className="material-symbols-outlined"
              style={{ fontSize: "18px" }}
              aria-hidden="true"
            >
              tune
            </span>
            <span className="font-label text-label-lg">
              Open Firmware Mixer ({enabledFeatures.length} modules)
            </span>
          </button>
        </div>

        {/* Search & Category Filter Row */}
        <div className="flex flex-wrap items-center justify-between gap-gutter-md pt-gutter-xs">
          <label className="relative flex items-center w-full sm:w-96">
            <span
              aria-hidden="true"
              className="material-symbols-outlined text-dark-on-surface-variant absolute left-3 pointer-events-none"
              style={{ fontSize: "18px" }}
            >
              search
            </span>
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search IR remote, Wi-Fi scanner, LoRa, M5Unified..."
              className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant pl-9 pr-gutter-md py-gutter-sm font-body text-body-md text-dark-on-surface placeholder:text-dark-outline focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
            />
          </label>

          <div
            className="flex flex-wrap items-center gap-gutter-xs"
            role="group"
            aria-label="Marketplace categories"
          >
            {MARKETPLACE_CATEGORIES.map((cat) => {
              const active = activeCat === cat;
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setActiveCat(cat)}
                  className={`px-gutter-md py-1.5 rounded-full font-label text-label-sm transition-colors duration-state-change ${
                    active
                      ? "bg-dark-primary text-dark-on-primary"
                      : "bg-dark-surface-container-high text-dark-on-surface-variant border border-dark-outline-variant hover:text-dark-on-surface"
                  }`}
                >
                  {cat}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* Section 1: Live M5Burner Top-Liked & Most-Downloaded Match Feed */}
      <section aria-label="Live M5Burner Community Rankings" className="flex flex-col gap-gutter-md">
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
          <div className="flex items-center gap-gutter-sm">
            <span
              className="material-symbols-outlined text-dark-tertiary"
              style={{ fontSize: "20px" }}
              aria-hidden="true"
            >
              local_fire_department
            </span>
            <h3 className="font-headline text-headline-md text-dark-on-surface">
              M5Burner Top-Liked &amp; Most-Downloaded Inspirations
            </h3>
            <span
              className={`px-gutter-sm py-0.5 rounded font-mono text-mono-sm ${
                m5Loading
                  ? "bg-dark-surface-container-high text-dark-primary border border-dark-outline-variant"
                  : m5Source === "live"
                    ? "bg-safe-container text-on-safe-container"
                    : "bg-dark-secondary-container text-dark-on-secondary-container"
              }`}
            >
              {m5Loading
                ? "QUERYING M5BURNER..."
                : `${m5Source === "live" ? "LIVE FEED" : "CACHED FEED"} · ${m5Total} matches`}
            </span>
          </div>
          {board ? (
            <span className="font-mono text-mono-sm text-dark-on-surface-variant">
              Ranked for {board.name} · 0 .bin downloads
            </span>
          ) : null}
        </div>

        {m5Error ? (
          <div className="rounded-lg bg-blocked-container/30 border border-blocked p-gutter-md font-body text-body-sm text-on-blocked-container">
            {m5Error}
          </div>
        ) : m5Loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-gutter-md">
            {[0, 1, 2].map((n) => (
              <div
                key={n}
                className="h-44 rounded-lg bg-dark-surface-container border border-dark-outline-variant p-gutter-lg animate-pulse"
              />
            ))}
          </div>
        ) : m5Items.length === 0 ? (
          <div className="rounded-lg bg-dark-surface-container border border-dark-outline-variant p-gutter-lg font-body text-body-md text-dark-on-surface-variant">
            No M5Burner firmwares matched this search query for {board?.name ?? "this target"}.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-gutter-md items-stretch">
            {m5Items.map((item) => {
              const inferredFeatures = inferFeatureIdsFromM5Item(item);
              const fnLabel = item.name;
              const alreadyAdded =
                requestedFunctions.includes(fnLabel) ||
                (inferredFeatures.length > 0 &&
                  inferredFeatures.every((id) => enabledFeatures.includes(id)));

              return (
                <article
                  key={item.fid}
                  className="h-full bg-dark-surface-container border border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col justify-between gap-gutter-md"
                >
                  <div className="flex flex-col gap-gutter-sm">
                    <header className="flex items-start justify-between gap-gutter-sm">
                      <div className="min-w-0">
                        <h4 className="font-headline text-headline-sm text-dark-on-surface truncate">
                          {item.name}
                        </h4>
                        <p className="font-body text-body-sm text-dark-on-surface-variant truncate">
                          {item.author} · {item.version || "latest"}
                        </p>
                      </div>
                      <span className="px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-mono-sm text-dark-primary shrink-0 uppercase">
                        {item.category}
                      </span>
                    </header>

                    <p className="font-body text-body-sm text-dark-on-surface-variant line-clamp-3">
                      {item.description || "Community ESP32/M5Stack firmware package."}
                    </p>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-mono-sm tabular-nums">
                        <span aria-hidden="true">⬇️</span>
                        {item.downloads.toLocaleString()}
                      </span>
                      <span className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded bg-dark-surface-container-high border border-dark-outline-variant text-dark-tertiary font-mono text-mono-sm tabular-nums">
                        <span aria-hidden="true">❤️</span>
                        {item.likes !== null && item.likes !== undefined
                          ? item.likes.toLocaleString()
                          : "N/A"}
                      </span>
                      {item.board_match ? (
                        <span className="px-gutter-sm py-0.5 rounded bg-safe-container text-on-safe-container font-mono text-mono-sm">
                          Board Match
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <footer className="flex items-center justify-between gap-gutter-sm pt-gutter-sm border-t border-dark-outline-variant">
                    {item.github ? (
                      <a
                        href={item.github}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 font-mono text-mono-sm text-dark-primary hover:underline truncate"
                      >
                        <span>GitHub Repo</span>
                        <span
                          className="material-symbols-outlined"
                          style={{ fontSize: "14px" }}
                          aria-hidden="true"
                        >
                          open_in_new
                        </span>
                      </a>
                    ) : (
                      <span className="font-mono text-mono-sm text-dark-on-surface-variant">
                        Metadata only
                      </span>
                    )}

                    <button
                      type="button"
                      disabled={building}
                      title={
                        building
                          ? "Cancel active build before modifying modules"
                          : undefined
                      }
                      onClick={() => {
                        if (building) return;
                        onAddFunctions(
                          [item.name, ...(item.matched_terms ?? [])].slice(0, 2),
                          inferredFeatures,
                        );
                      }}
                      className={`px-gutter-md py-1.5 rounded-md font-label text-label-sm transition-colors duration-state-change shrink-0 disabled:opacity-50 disabled:cursor-not-allowed ${
                        alreadyAdded
                          ? "bg-safe-container text-on-safe-container"
                          : "bg-dark-primary text-dark-on-primary hover:bg-dark-secondary"
                      }`}
                    >
                      {building
                        ? "Build Locked"
                        : alreadyAdded
                          ? "Added Functions"
                          : "Merge Functions"}
                    </button>
                  </footer>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Section 2: Open-Source Modular C++ Drivers */}
      <section aria-label="Modular C++ Drivers" className="flex flex-col gap-gutter-md">
        <div className="flex items-center justify-between">
          <h3 className="font-headline text-headline-md text-dark-on-surface">
            Modular Open-Source C++ Hardware Drivers ({filteredDrivers.length})
          </h3>
          <span className="font-mono text-mono-sm text-dark-on-surface-variant">
            #ifdef guarded · PlatformIO verified
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-gutter-md items-stretch">
          {filteredDrivers.map((feat) => {
            const added = enabledFeatures.includes(feat.id);
            const mktCat = FEATURE_TO_MKT_CAT[feat.id] ?? "Sensors & UI";
            const compatErr = featureCompatibilityError(board, feat);
            return (
              <article
                key={feat.id}
                className={`h-full bg-dark-surface-container border rounded-lg p-gutter-lg flex flex-col justify-between gap-gutter-md ${
                  compatErr
                    ? "border-blocked/40 opacity-75"
                    : "border-dark-outline-variant"
                }`}
              >
                <div className="flex flex-col gap-gutter-sm">
                  <header className="flex items-start justify-between gap-gutter-sm">
                    <div className="min-w-0">
                      <h4 className="font-headline text-headline-sm text-dark-on-surface">
                        {feat.name}
                      </h4>
                      <p className="font-mono text-mono-sm text-dark-on-surface-variant">
                        {feat.module ?? `modules/${feat.id}_mod.h`}
                      </p>
                    </div>
                    <span className="px-gutter-sm py-0.5 rounded bg-dark-secondary-container text-dark-on-secondary-container font-mono text-mono-sm tabular-nums shrink-0">
                      +{Math.round(featureEstimatedDeltaBytes(feat.id, enabledFeatures, board?.chip_family) / 1000)} KB
                    </span>
                  </header>

                  <p className="font-body text-body-md text-dark-on-surface-variant">
                    {feat.description ?? feat.notes ?? `Compiled with -D${feat.flag}`}
                  </p>

                  {compatErr ? (
                    <div className="px-gutter-sm py-1 rounded bg-blocked-container/40 border border-blocked/50 font-mono text-[11px] text-on-blocked-container">
                      Incompatible: {compatErr}
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-mono-sm text-dark-on-surface-variant">
                      {mktCat}
                    </span>
                    <span className="px-gutter-sm py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-mono-sm text-dark-primary">
                      {feat.flag}
                    </span>
                    {(feat.allowed_vendors ?? []).map((v) => (
                      <span
                        key={v}
                        className="px-gutter-sm py-0.5 rounded bg-caution-container text-on-caution-container font-mono text-mono-sm"
                      >
                        vendor: {v}
                      </span>
                    ))}
                    {(feat.requires ?? []).map((dep) => (
                      <span
                        key={dep}
                        className="px-gutter-sm py-0.5 rounded bg-caution-container text-on-caution-container font-mono text-mono-sm"
                      >
                        req: {dep}
                      </span>
                    ))}
                  </div>
                </div>

                <footer className="flex items-center justify-between gap-gutter-sm pt-gutter-sm border-t border-dark-outline-variant">
                  <span className="font-mono text-mono-sm text-dark-on-surface-variant truncate">
                    {feat.lib_deps?.[0] ?? "Arduino Core"}
                  </span>
                  <button
                    type="button"
                    disabled={building || Boolean(compatErr)}
                    title={
                      building
                        ? "Cancel active build before modifying modules"
                        : compatErr ?? undefined
                    }
                    onClick={() => {
                      if (building) return;
                      onToggleFeature(feat.id, !added);
                    }}
                    className={`px-gutter-md py-1.5 rounded-md font-label text-label-sm transition-colors duration-state-change shrink-0 disabled:cursor-not-allowed ${
                      compatErr
                        ? "bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-on-surface-variant opacity-60"
                        : building
                          ? "bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-on-surface-variant opacity-50"
                          : added
                            ? "bg-safe-container text-on-safe-container"
                            : "bg-dark-primary text-dark-on-primary hover:bg-dark-secondary"
                    }`}
                  >
                    {compatErr
                      ? "Incompatible"
                      : building
                        ? "Build Locked"
                        : added
                          ? "Added to Mixer"
                          : "Add to Mixer"}
                  </button>
                </footer>
              </article>
            );
          })}
        </div>
      </section>
    </main>
  );
}
