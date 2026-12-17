"use client";

import { useEffect, useId, useRef, useState } from "react";
import {
  PROVIDERS,
  normalizeBaseUrl,
  providerById,
  testConnection,
  validateSettings,
} from "@/lib/aiSettings";
import type { AiSettings, ProviderId, TestResult } from "@/lib/aiSettings";

export interface AIProviderSettingsProps {
  open: boolean;
  onClose: () => void;
  settings: AiSettings | null;
  onSave: (next: AiSettings) => void;
  onClear: () => void;
}

type TestState =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "done"; result: TestResult };

export function AIProviderSettings({
  open,
  onClose,
  settings,
  onSave,
  onClear,
}: AIProviderSettingsProps) {
  if (!open) return null;
  return (
    <AIProviderSettingsDrawer
      onClose={onClose}
      settings={settings}
      onSave={onSave}
      onClear={onClear}
    />
  );
}

function AIProviderSettingsDrawer({
  onClose,
  settings,
  onSave,
  onClear,
}: Omit<AIProviderSettingsProps, "open">) {
  const titleId = useId();
  const base = settings ?? {
    provider: "openrouter" as ProviderId,
    baseUrl: PROVIDERS[0]!.baseUrl,
    apiKey: "",
    model: PROVIDERS[0]!.defaultModel,
  };

  const [provider, setProvider] = useState<ProviderId>(base.provider);
  const [baseUrl, setBaseUrl] = useState(base.baseUrl);
  // Security: keep saved apiKey write-only in the DOM input until the user types a replacement.
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [model, setModel] = useState(base.model);
  const [touched, setTouched] = useState(false);
  const [testState, setTestState] = useState<TestState>({ kind: "idle" });
  const [savedNotice, setSavedNotice] = useState(false);

  const selectRef = useRef<HTMLSelectElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const timer = window.setTimeout(() => selectRef.current?.focus(), 40);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.clearTimeout(timer);
    };
  }, [onClose]);

  const preset = providerById(provider);
  const hasStoredKey = Boolean(settings?.apiKey?.trim());
  const effectiveKey = apiKeyInput.trim() || settings?.apiKey || "";
  const candidate: AiSettings = {
    provider,
    baseUrl: baseUrl.trim(),
    apiKey: effectiveKey,
    model: model.trim(),
    ...(settings?.verifiedAt ? { verifiedAt: settings.verifiedAt } : {}),
  };
  const validation = validateSettings(candidate);

  function selectProvider(nextProvider: ProviderId) {
    const nextPreset = providerById(nextProvider);
    setProvider(nextProvider);
    setBaseUrl(nextPreset.baseUrl);
    setModel(nextPreset.defaultModel);
    setTestState({ kind: "idle" });
    setSavedNotice(false);
  }

  async function handleTestConnection() {
    setTouched(true);
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setTestState({ kind: "running" });

    const result = await testConnection(candidate, controller.signal);
    setTestState({ kind: "done", result });
    if (result.ok) {
      onSave({
        ...candidate,
        verifiedAt: new Date().toISOString(),
      });
    }
  }

  function handleSave() {
    setTouched(true);
    if (!validation.ok) return;
    const verifiedAt =
      testState.kind === "done" && testState.result.ok
        ? new Date().toISOString()
        : settings?.verifiedAt;
    onSave({
      ...candidate,
      ...(verifiedAt ? { verifiedAt } : {}),
    });
    setApiKeyInput("");
    setSavedNotice(true);
  }

  function handleClear() {
    onClear();
    const def = PROVIDERS[0]!;
    setProvider(def.id);
    setBaseUrl(def.baseUrl);
    setModel(def.defaultModel);
    setApiKeyInput("");
    setTestState({ kind: "idle" });
    setSavedNotice(false);
  }

  const normalizedUrl = normalizeBaseUrl(baseUrl);

  return (
    <div className="fixed inset-0 z-50 bg-dark-surface-container-lowest/80 backdrop-blur-[2px] flex justify-end">
      <button
        type="button"
        aria-label="Dismiss AI Provider Settings"
        onClick={onClose}
        className="flex-1 cursor-default"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-md bg-dark-surface-container border-l border-dark-outline-variant min-h-screen max-h-screen overflow-y-auto p-gutter-xl flex flex-col justify-between gap-gutter-lg rise"
      >
        <div className="flex flex-col gap-gutter-lg">
          <div className="flex items-center justify-between border-b border-dark-outline-variant pb-gutter-md">
            <div className="flex items-center gap-gutter-sm">
              <span
                className="material-symbols-outlined text-dark-primary"
                style={{ fontSize: "20px" }}
                aria-hidden="true"
              >
                settings
              </span>
              <h2
                id={titleId}
                className="font-headline text-headline-md text-dark-on-surface"
              >
                AI Provider Settings
              </h2>
            </div>
            <button
              type="button"
              aria-label="Close AI Provider Settings"
              onClick={onClose}
              className="inline-flex items-center justify-center w-9 h-9 rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                close
              </span>
            </button>
          </div>

          <p className="font-body text-body-sm text-dark-on-surface-variant">
            Configure the LLM endpoint used to discover M5Burner functions and synthesize validated C++ modules alongside your Custom AI Behavior Rule.
          </p>

          <div className="flex flex-col gap-gutter-md">
            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-dark-on-surface-variant">
                Provider Preset
              </span>
              <select
                ref={selectRef}
                value={provider}
                onChange={(e) => selectProvider(e.target.value as ProviderId)}
                className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-md py-gutter-sm font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              >
                {PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-dark-on-surface-variant">
                Base URL
              </span>
              <input
                type="url"
                value={baseUrl}
                onChange={(e) => {
                  setBaseUrl(e.target.value);
                  setSavedNotice(false);
                }}
                placeholder="https://openrouter.ai/api/v1"
                className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-md py-gutter-sm font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              />
              {touched && validation.errors.baseUrl ? (
                <span className="font-body text-body-sm text-blocked">
                  {validation.errors.baseUrl}
                </span>
              ) : null}
            </label>

            <div className="flex flex-col gap-gutter-xs">
              <div className="flex items-center justify-between">
                <span className="font-label text-label-sm text-dark-on-surface-variant">
                  API Key {preset.requiresKey ? "" : "(Optional for Ollama)"}
                </span>
                {hasStoredKey ? (
                  <span className="font-mono text-mono-sm text-safe">
                    Stored locally
                  </span>
                ) : null}
              </div>
              <div className="relative flex items-center">
                <input
                  type={showKey ? "text" : "password"}
                  value={apiKeyInput}
                  onChange={(e) => {
                    setApiKeyInput(e.target.value);
                    setSavedNotice(false);
                  }}
                  placeholder={
                    hasStoredKey
                      ? "•••••••••••• (saved — leave blank to keep)"
                      : preset.requiresKey
                        ? "Enter API key..."
                        : "Not required"
                  }
                  autoComplete="new-password"
                  className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant pl-gutter-md pr-10 py-gutter-sm font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((s) => !s)}
                  aria-label={showKey ? "Hide API key" : "Show API key"}
                  className="absolute right-2.5 text-dark-on-surface-variant hover:text-dark-on-surface"
                >
                  <span
                    className="material-symbols-outlined"
                    style={{ fontSize: "18px" }}
                    aria-hidden="true"
                  >
                    {showKey ? "visibility_off" : "visibility"}
                  </span>
                </button>
              </div>
              <span className="font-body text-body-sm text-dark-on-surface-variant">
                {preset.keyHint}
              </span>
              {touched && validation.errors.apiKey ? (
                <span className="font-body text-body-sm text-blocked">
                  {validation.errors.apiKey}
                </span>
              ) : null}
            </div>

            <label className="flex flex-col gap-gutter-xs">
              <span className="font-label text-label-sm text-dark-on-surface-variant">
                Model ID
              </span>
              <input
                type="text"
                list={`models-${provider}`}
                value={model}
                onChange={(e) => {
                  setModel(e.target.value);
                  setSavedNotice(false);
                }}
                placeholder={preset.defaultModel || "gpt-4.1-mini"}
                className="w-full rounded bg-dark-surface-container-lowest border border-dark-outline-variant px-gutter-md py-gutter-sm font-mono text-mono-sm text-dark-on-surface focus:border-dark-primary focus:ring-1 focus:ring-dark-primary focus:outline-none"
              />
              <datalist id={`models-${provider}`}>
                {preset.models.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
              {touched && validation.errors.model ? (
                <span className="font-body text-body-sm text-blocked">
                  {validation.errors.model}
                </span>
              ) : null}
            </label>
          </div>

          {/* API Connection Test View */}
          {testState.kind !== "idle" ? (
            <div className="rounded-md bg-dark-surface-container-low border border-dark-outline-variant p-gutter-md flex flex-col gap-gutter-sm">
              <div className="flex items-center justify-between gap-gutter-sm">
                <div className="flex items-center gap-gutter-xs">
                  <span
                    className={`material-symbols-outlined ${
                      testState.kind === "running"
                        ? "text-dark-primary animate-spin"
                        : testState.result.ok
                          ? "text-safe"
                          : "text-blocked"
                    }`}
                    style={{ fontSize: "18px" }}
                    aria-hidden="true"
                  >
                    {testState.kind === "running"
                      ? "progress_activity"
                      : testState.result.ok
                        ? "check_circle"
                        : "error"}
                  </span>
                  <span className="font-label text-label-lg text-dark-on-surface">
                    API Connection Test
                  </span>
                </div>
                {testState.kind === "done" ? (
                  <span
                    className={`inline-flex items-center px-gutter-sm py-0.5 rounded font-mono text-mono-sm tabular-nums ${
                      testState.result.ok
                        ? "bg-safe-container text-on-safe-container"
                        : "bg-blocked-container text-on-blocked-container"
                    }`}
                  >
                    {testState.result.status
                      ? `${testState.result.status} · `
                      : ""}
                    {testState.result.latencyMs} ms
                  </span>
                ) : (
                  <span className="font-mono text-mono-sm text-dark-primary">
                    Probing...
                  </span>
                )}
              </div>

              {testState.kind === "done" ? (
                <>
                  <ul className="flex flex-col gap-1.5 border-t border-dark-outline-variant pt-gutter-sm">
                    <li className="flex items-center justify-between gap-gutter-sm">
                      <span className="font-body text-body-sm text-dark-on-surface-variant">
                        Endpoint &amp; Auth
                      </span>
                      <span
                        className={`font-mono text-mono-sm ${
                          testState.result.ok ? "text-safe" : "text-blocked"
                        }`}
                      >
                        {testState.result.ok ? "Verified" : "Check Failed"}
                      </span>
                    </li>
                    <li className="flex items-center justify-between gap-gutter-sm">
                      <span className="font-body text-body-sm text-dark-on-surface-variant">
                        Model Target
                      </span>
                      <span className="font-mono text-mono-sm text-dark-on-surface truncate max-w-[190px]">
                        {candidate.model || "—"}
                      </span>
                    </li>
                    <li className="flex items-center justify-between gap-gutter-sm">
                      <span className="font-body text-body-sm text-dark-on-surface-variant">
                        Target Origin
                      </span>
                      <span className="font-mono text-mono-sm text-dark-primary truncate max-w-[190px]">
                        {normalizedUrl ?? "invalid"}
                      </span>
                    </li>
                  </ul>

                  <pre className="rounded bg-dark-surface-container-lowest border border-dark-outline-variant p-gutter-sm font-mono text-mono-sm text-dark-on-surface-variant overflow-x-auto whitespace-pre-wrap">
                    {testState.result.message}
                    {testState.result.detail ? `\n${testState.result.detail}` : ""}
                  </pre>
                </>
              ) : null}
            </div>
          ) : null}

          {savedNotice ? (
            <div className="rounded-md bg-safe-container text-on-safe-container px-gutter-md py-gutter-sm flex items-center gap-gutter-sm">
              <span
                className="material-symbols-outlined text-safe"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                check_circle
              </span>
              <span className="font-body text-body-sm">
                Provider settings saved to browser storage.
              </span>
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-md border-t border-dark-outline-variant">
          <button
            type="button"
            onClick={handleClear}
            className="inline-flex items-center justify-center px-gutter-sm py-gutter-sm rounded-md text-dark-on-surface-variant hover:text-blocked font-label text-label-sm transition-colors duration-state-change"
          >
            Clear
          </button>

          <div className="flex items-center gap-gutter-sm">
            <button
              type="button"
              disabled={testState.kind === "running"}
              onClick={handleTestConnection}
              className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:border-dark-primary transition-colors duration-state-change disabled:opacity-50"
            >
              <span
                className="material-symbols-outlined"
                style={{ fontSize: "18px" }}
                aria-hidden="true"
              >
                network_check
              </span>
              <span className="font-label text-label-lg">Test Connection</span>
            </button>
            <button
              type="button"
              onClick={handleSave}
              className="inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded-md bg-dark-primary text-dark-on-primary hover:bg-dark-secondary transition-colors duration-state-change"
            >
              <span className="font-label text-label-lg">Save Settings</span>
            </button>
          </div>
        </div>
      </aside>
    </div>
  );
}
