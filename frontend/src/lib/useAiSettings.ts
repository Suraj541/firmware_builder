"use client";

import { useCallback, useSyncExternalStore } from "react";
import {
  EMPTY_SETTINGS,
  SETTINGS_STORAGE_KEY,
  parseSettings,
} from "@/lib/aiSettings";
import type { AiSettings } from "@/lib/aiSettings";

export interface AiSettingsStore {
  /** null until the first client render has read localStorage. */
  settings: AiSettings | null;
  save: (next: AiSettings) => void;
  clear: () => void;
}

const listeners = new Set<() => void>();
let cachedRaw: string | null | undefined;
let cachedSettings: AiSettings = EMPTY_SETTINGS;

function notify(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === SETTINGS_STORAGE_KEY) {
      cachedRaw = undefined;
      listener();
    }
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

function getSnapshot(): AiSettings {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
  } catch {
    // Private mode / storage disabled: fall back to in-memory cache.
    return cachedSettings;
  }
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cachedSettings = parseSettings(raw) ?? EMPTY_SETTINGS;
  }
  return cachedSettings;
}

function getServerSnapshot(): AiSettings | null {
  return null;
}

/**
 * localStorage-backed settings. Reads via useSyncExternalStore (returning null
 * on the server snapshot) so SSR HTML and the first client paint agree, and a
 * corrupt or tampered entry degrades to "unconfigured" instead of throwing.
 */
export function useAiSettings(): AiSettingsStore {
  const settings = useSyncExternalStore(
    subscribe,
    getSnapshot,
    getServerSnapshot,
  );

  const save = useCallback((next: AiSettings) => {
    const serialized = JSON.stringify(next);
    cachedRaw = serialized;
    cachedSettings = next;
    try {
      window.localStorage.setItem(SETTINGS_STORAGE_KEY, serialized);
    } catch {
      // Quota or disabled storage: keep the in-memory value for this session.
    }
    notify();
  }, []);

  const clear = useCallback(() => {
    cachedRaw = null;
    cachedSettings = EMPTY_SETTINGS;
    try {
      window.localStorage.removeItem(SETTINGS_STORAGE_KEY);
    } catch {
      // ignore
    }
    notify();
  }, []);

  return { settings, save, clear };
}
