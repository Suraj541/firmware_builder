"use client";

import type { ReactNode } from "react";
import { Led, SilkLabel } from "@/components/ui";
import type { TestResult } from "@/lib/aiSettings";

/** Slide-over chassis shared by the settings drawer. */
export function DrawerShell({
  titleId,
  onClose,
  children,
}: {
  titleId: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      {/* Backdrop is a real button so it is keyboard- and pointer-dismissable. */}
      <button
        type="button"
        aria-label="Close settings"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-bench-950/80 backdrop-blur-sm"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative flex h-full w-full max-w-md flex-col border-l border-bench-700 bg-bench-925 shadow-2xl rise"
      >
        <header className="flex items-start justify-between gap-4 border-b border-bench-700 px-5 py-4">
          <div>
            <SilkLabel>Configuration</SilkLabel>
            <h2
              id={titleId}
              className="mt-1 text-base font-semibold text-ink"
            >
              AI Provider Settings
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="rounded-md border border-bench-600 p-1.5 text-ink-dim transition hover:border-bench-500 hover:text-ink"
          >
            <svg viewBox="0 0 20 20" className="size-4" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M5 5l10 10M15 5L5 15" strokeLinecap="round" />
            </svg>
          </button>
        </header>
        <div className="flex-1 overflow-y-auto px-5 py-5">{children}</div>
      </div>
    </div>
  );
}

/** Label + control + error/hint, wired for a11y. */
export function Field({
  label,
  htmlFor,
  error,
  hint,
  children,
}: {
  label: string;
  htmlFor: string;
  error?: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={htmlFor} className="label-silk mb-1.5 block">
        {label}
      </label>
      {children}
      {error ? (
        <p role="alert" className="mt-1.5 text-[11px] text-flare">
          {error}
        </p>
      ) : hint ? (
        <p className="mt-1.5 text-[11px] text-ink-faint">{hint}</p>
      ) : null}
    </div>
  );
}

/** Outcome of a "Test connection" probe. */
export function TestBanner({ result }: { result: TestResult }) {
  const tone = result.ok
    ? "border-phosphor/40 bg-phosphor/5 text-phosphor"
    : "border-flare/40 bg-flare/5 text-flare";
  return (
    <div
      role="status"
      className={`rounded-lg border px-3 py-2.5 text-xs ${tone}`}
    >
      <p className="flex items-center gap-2 font-medium">
        <Led tone={result.ok ? "ok" : "bad"} label={result.ok ? "reachable" : "failed"} />
        {result.message}
        <span className="ml-auto font-mono text-[10px] text-ink-faint">
          {result.latencyMs} ms
        </span>
      </p>
      {result.detail && (
        <pre className="mt-2 max-h-24 overflow-auto whitespace-pre-wrap break-words font-mono text-[10px] leading-relaxed text-ink-dim">
          {result.detail}
        </pre>
      )}
      {!result.ok && (
        <p className="mt-2 text-[11px] text-ink-faint">
          Browsers block cross-origin reads the remote API does not allow. A CORS
          failure here does not necessarily mean the key is wrong.
        </p>
      )}
    </div>
  );
}
