"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Led } from "@/components/ui";
import {
  PROVIDERS,
  providerById,
  testConnection,
  validateSettings,
} from "@/lib/aiSettings";
import type { AiSettings, ProviderId, TestResult } from "@/lib/aiSettings";
import { DrawerShell, Field, TestBanner } from "@/components/AiSettingsParts";

export interface AiSettingsDrawerProps {
  open: boolean;
  onClose: () => void;
  /** null until localStorage has been read on the client. */
  settings: AiSettings | null;
  onSave: (next: AiSettings) => void;
  onClear: () => void;
}

type TestState =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "done"; result: TestResult };

/**
 * Cline-style API provider configuration drawer.
 *
 * Accessibility: role="dialog" + aria-modal, Escape closes, focus moves to the
 * first field on open and returns to the gear button on close, and the backdrop
 * is a real <button> so pointer users can dismiss it too.
 */
export function AiSettingsDrawer({
  open,
  onClose,
  settings,
  onSave,
  onClear,
}: AiSettingsDrawerProps) {
  const titleId = useId();
  const [draft, setDraft] = useState<AiSettings | null>(settings);
  const [touched, setTouched] = useState(false);
  const [test, setTest] = useState<TestState>({ kind: "idle" });
  const [showKey, setShowKey] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const firstFieldRef = useRef<HTMLSelectElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Re-seed the draft when the drawer opens or the stored value arrives.
  useEffect(() => {
    if (open) {
      setDraft(settings);
      setTouched(false);
      setTest({ kind: "idle" });
      setShowKey(false);
      setJustSaved(false);
    }
    return () => abortRef.current?.abort();
  }, [open, settings]);

  // Escape to close + focus management.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const timer = window.setTimeout(() => firstFieldRef.current?.focus(), 40);
    const previous = document.activeElement as HTMLElement | null;
    return () => {
      window.removeEventListener("keydown", onKey);
      window.clearTimeout(timer);
      previous?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  const current = draft ?? settings;
  if (!current) {
    return (
      <DrawerShell titleId={titleId} onClose={onClose}>
        <p className="text-sm text-ink-dim">Loading saved settingsâ€¦</p>
      </DrawerShell>
    );
  }

  // `current` is narrowed here, but TypeScript does not preserve that narrowing
  // inside the closures below (they may run later), so bind a non-null alias.
  const active: AiSettings = current;
  const preset = providerById(active.provider);
  const validation = validateSettings(active);
  const errors = touched ? validation.errors : {};
  const dirty =
    settings !== null && JSON.stringify(active) !== JSON.stringify(settings);

  function patch(next: Partial<AiSettings>) {
    setDraft((prev) => ({ ...(prev ?? active), ...next }));
    setTest({ kind: "idle" });
    setJustSaved(false);
  }

  function changeProvider(id: ProviderId) {
    const next = providerById(id);
    // Switching provider resets the endpoint and model to that provider's
    // defaults and clears the key: an OpenRouter key must not be sent to
    // Anthropic by accident.
    setDraft({
      provider: id,
      baseUrl: next.baseUrl,
      apiKey: "",
      model: next.defaultModel,
    });
    setTest({ kind: "idle" });
    setTouched(false);
  }

  async function runTest() {
    setTouched(true);
    if (!validateSettings(active).ok) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setTest({ kind: "running" });
    const result = await testConnection(active, controller.signal);
    if (controller.signal.aborted) return;
    setTest({ kind: "done", result });
  }

  function save() {
    setTouched(true);
    if (!validateSettings(active).ok) return;
    const next: AiSettings = {
      provider: active.provider,
      apiKey: active.apiKey.trim(),
      baseUrl: active.baseUrl.trim().replace(/\/+$/, ""),
      model: active.model.trim(),
    };
    if (test.kind === "done" && test.result.ok) {
      next.verifiedAt = new Date().toISOString();
    } else if (active.verifiedAt) {
      next.verifiedAt = active.verifiedAt;
    }
    onSave(next);
    setJustSaved(true);
  }


  return (
    <DrawerShell titleId={titleId} onClose={onClose}>
      <div className="space-y-5">
        <p className="text-xs leading-relaxed text-ink-dim">
          Credentials stay in this browser only. The key is write-only after
          saving and is only ever sent to the endpoint you configure here.
        </p>

        <Field label="Provider" htmlFor="ai-provider">
          <select
            id="ai-provider"
            ref={firstFieldRef}
            value={active.provider}
            onChange={(event) => changeProvider(event.target.value as ProviderId)}
            className="field"
          >
            {PROVIDERS.map((provider) => (
              <option key={provider.id} value={provider.id}>
                {provider.label}
              </option>
            ))}
          </select>
          <p className="mt-1 text-[11px] text-ink-faint">
            {preset.id === "ollama"
              ? "Runs locally â€” no key needed."
              : preset.id === "openai-compatible"
                ? "Any OpenAI-compatible gateway: vLLM, LiteLLM, LM Studio, Azure."
                : `Docs: ${preset.docs}`}
          </p>
        </Field>

        <Field label="API Base URL" htmlFor="ai-base-url" error={errors.baseUrl}>
          <input
            id="ai-base-url"
            type="url"
            inputMode="url"
            spellCheck={false}
            autoComplete="off"
            placeholder="https://openrouter.ai/api/v1"
            value={active.baseUrl}
            aria-invalid={errors.baseUrl ? true : undefined}
            onChange={(event) => patch({ baseUrl: event.target.value })}
            className="field font-mono"
          />
        </Field>

        <Field
          label="API Key"
          htmlFor="ai-api-key"
          error={errors.apiKey}
          hint={preset.keyHint}
        >
          <div className="flex gap-2">
            <input
              id="ai-api-key"
              type={showKey ? "text" : "password"}
              spellCheck={false}
              autoComplete="off"
              placeholder={preset.requiresKey ? "sk-â€¦" : "not required"}
              value={active.apiKey}
              aria-invalid={errors.apiKey ? true : undefined}
              onChange={(event) => patch({ apiKey: event.target.value })}
              className="field min-w-0 flex-1 font-mono"
            />
            <button
              type="button"
              onClick={() => setShowKey((v) => !v)}
              aria-label={showKey ? "Hide API key" : "Show API key"}
              aria-pressed={showKey}
              className="shrink-0 rounded-md border border-bench-600 px-2.5 text-xs text-ink-dim transition hover:border-bench-500 hover:text-ink"
            >
              {showKey ? "Hide" : "Show"}
            </button>
          </div>
        </Field>

        <Field label="Model ID" htmlFor="ai-model" error={errors.model}>
          <input
            id="ai-model"
            type="text"
            spellCheck={false}
            autoComplete="off"
            list="ai-model-suggestions"
            placeholder={preset.defaultModel || "model-id"}
            value={active.model}
            aria-invalid={errors.model ? true : undefined}
            onChange={(event) => patch({ model: event.target.value })}
            className="field font-mono"
          />
          <datalist id="ai-model-suggestions">
            {preset.models.map((model) => (
              <option key={model} value={model} />
            ))}
          </datalist>
        </Field>

        {test.kind === "done" && <TestBanner result={test.result} />}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            onClick={runTest}
            disabled={test.kind === "running"}
            className="btn-ghost"
          >
            {test.kind === "running" ? "Testingâ€¦" : "Test connection"}
          </button>
          <button type="button" onClick={save} className="btn-primary">
            Save settings
          </button>
          <button
            type="button"
            onClick={() => {
              onClear();
              setDraft({
                provider: "openrouter",
                baseUrl: "",
                apiKey: "",
                model: "",
              });
              setJustSaved(false);
            }}
            className="btn-link ml-auto"
          >
            Clear saved
          </button>
        </div>

        {justSaved && (
          <p role="status" className="flex items-center gap-2 text-xs text-phosphor">
            <Led tone="ok" label="saved" /> Saved to localStorage.
            {dirty ? " Unsaved draft changes remain." : ""}
          </p>
        )}
      </div>
    </DrawerShell>
  );
}
