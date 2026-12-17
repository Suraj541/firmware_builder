"use client";

import { useCallback, useEffect, useState } from "react";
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

/**
 * localStorage-backed settings. Reads happen in an effect (never during render)
 * so the server-rendered HTML and the first client paint agree, and a corrupt or
 * tampered entry degrades to "unconfigured" instead of throwing.
 */
export function useAiSettings(): AiSettingsStore {
  const [settings, setSettings] = useState<AiSettings | null>(null);

  useEffect(() => {
    let stored: string | null = null;
    try {
      stored = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
    } catch {
      // Private mode / storage disabled: fall through to unconfigured.
    }
    setSettings(parseSettings(stored) ?? EMPTY_SETTINGS);
  }, []);

  const save = useCallback((next: AiSettings) => {
    setSettings(next);
    try {
      window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Quota or disabled storage: keep the in-memory value for this session.
    }
  }, []);

  const clear = useCallback(() => {
    setSettings(EMPTY_SETTINGS);
    try {
      window.localStorage.removeItem(SETTINGS_STORAGE_KEY);
    } catch {
      // ignore
    }
  }, []);

  return { settings, save, clear };
}
