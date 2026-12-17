import type { ReactNode } from "react";

/* -------------------------------------------------------------------------- */
/* Small shared primitives for the bench-instrument look.                      */
/* -------------------------------------------------------------------------- */

export function Panel({
  children,
  className = "",
  as: Tag = "section",
}: {
  children: ReactNode;
  className?: string;
  as?: "section" | "div" | "aside";
}) {
  return <Tag className={`panel panel-inset ${className}`}>{children}</Tag>;
}

export function SilkLabel({
  children,
  className = "",
  as: Tag = "span",
}: {
  children: ReactNode;
  className?: string;
  as?: "span" | "h2" | "h3" | "p" | "label";
}) {
  return <Tag className={`label-silk ${className}`}>{children}</Tag>;
}

/** A hardware-style status lamp. */
export function Led({
  tone,
  pulse = false,
  label,
}: {
  tone: "idle" | "ok" | "run" | "warn" | "bad";
  pulse?: boolean;
  label: string;
}) {
  const color = {
    idle: "text-ink-faint bg-ink-faint/40",
    ok: "text-phosphor bg-phosphor",
    run: "text-phosphor bg-phosphor",
    warn: "text-amber bg-amber",
    bad: "text-flare bg-flare",
  }[tone];
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={`led inline-block size-2 shrink-0 rounded-full ${color} ${
        pulse ? "stage-pulse" : ""
      }`}
    />
  );
}

export function Meter({
  value,
  tone = "ok",
  label,
}: {
  /** 0..1 */
  value: number;
  tone?: "ok" | "warn" | "bad";
  label: string;
}) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  const bar = {
    ok: "bg-phosphor",
    warn: "bg-amber",
    bad: "bg-flare",
  }[tone];
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
      className="relative h-1 w-full overflow-hidden rounded-full bg-bench-800"
    >
      <div
        className={`h-full rounded-full transition-[width] duration-500 ease-out ${bar}`}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

export function Chip({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "ok" | "warn" | "bad" | "accent";
}) {
  const cls = {
    neutral: "border-bench-600 text-ink-dim",
    ok: "border-phosphor/40 text-phosphor",
    warn: "border-amber/40 text-amber",
    bad: "border-flare/40 text-flare",
    accent: "border-phosphor/50 bg-phosphor/10 text-phosphor",
  }[tone];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] leading-none tracking-wide ${cls}`}
    >
      {children}
    </span>
  );
}
