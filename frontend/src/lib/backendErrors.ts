/**
 * Parse structured FastAPI / Stage 2 validation errors (`missing_fields`,
 * `invalid_fields`, `fields`, `issues`, `log_tail`) into readable multi-line text.
 */
export function extractBackendError(
  detail: unknown,
  extraMissingFields?: unknown,
  extraInvalidFields?: unknown,
): string | null {
  const formatMissing = (raw: unknown): string | null => {
    if (Array.isArray(raw) && raw.length) {
      return `Missing required config fields: ${raw.map(String).join(", ")}`;
    }
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      const entries = Object.entries(raw as Record<string, unknown>);
      if (entries.length) {
        return (
          "Missing required config fields:\n" +
          entries.map(([k, v]) => `• ${k}: ${String(v)}`).join("\n")
        );
      }
    }
    return null;
  };

  const formatInvalid = (raw: unknown): string | null => {
    if (Array.isArray(raw) && raw.length) {
      const lines = raw.map((item) => {
        if (typeof item === "string") return `• ${item}`;
        if (item && typeof item === "object") {
          const rec = item as Record<string, unknown>;
          const fld = rec.field ?? rec.key ?? rec.name;
          const reason = rec.reason ?? rec.message ?? rec.error ?? rec.detail;
          if (fld && reason) return `• ${String(fld)}: ${String(reason)}`;
        }
        return `• ${JSON.stringify(item)}`;
      });
      return `Invalid config fields:\n${lines.join("\n")}`;
    }
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      const entries = Object.entries(raw as Record<string, unknown>);
      if (entries.length) {
        return (
          "Invalid config fields:\n" +
          entries.map(([k, v]) => `• ${k}: ${String(v)}`).join("\n")
        );
      }
    }
    return null;
  };

  const pushUnique = (parts: string[], text: string | null) => {
    if (!text) return;
    if (!parts.some((p) => p.includes(text) || text.includes(p))) {
      parts.push(text);
    }
  };

  if (!detail) {
    const fallbackParts: string[] = [];
    pushUnique(fallbackParts, formatMissing(extraMissingFields));
    pushUnique(fallbackParts, formatInvalid(extraInvalidFields));
    return fallbackParts.length ? fallbackParts.join("\n") : null;
  }

  if (typeof detail === "string") {
    const parts: string[] = [detail];
    const missText = formatMissing(extraMissingFields);
    if (missText && !detail.toLowerCase().includes("missing required")) {
      parts.push(missText);
    }
    const invText = formatInvalid(extraInvalidFields);
    if (invText) parts.push(invText);
    return parts.join("\n");
  }

  if (Array.isArray(detail)) {
    return detail
      .map((item) =>
        typeof item?.msg === "string" ? item.msg : JSON.stringify(item),
      )
      .join("\n");
  }

  if (typeof detail === "object") {
    const d = detail as Record<string, unknown>;
    const parts: string[] = [];
    if (typeof d.detail === "string") parts.push(d.detail);
    else if (typeof d.error === "string") parts.push(d.error);
    else if (typeof d.message === "string") parts.push(d.message);

    const missing = d.missing_fields ?? extraMissingFields ?? d.missing;
    const missText = formatMissing(missing);
    if (missText) {
      const firstKey = Array.isArray(missing) && missing.length ? String(missing[0]) : null;
      if (!firstKey || !parts.some((p) => p.includes(firstKey))) {
        parts.push(missText);
      }
    }

    const invalidFields = d.invalid_fields ?? extraInvalidFields ?? d.fields;
    pushUnique(parts, formatInvalid(invalidFields));

    if (Array.isArray(d.invalid) && d.invalid.length) {
      pushUnique(parts, `Invalid keys: ${d.invalid.map(String).join(", ")}`);
    } else if (typeof d.invalid === "string" && d.invalid) {
      pushUnique(parts, `Invalid: ${d.invalid}`);
    }

    if (Array.isArray(d.issues) && d.issues.length) {
      parts.push(d.issues.map((x) => `• ${String(x)}`).join("\n"));
    }
    if (typeof d.log_tail === "string" && d.log_tail.trim()) {
      parts.push(d.log_tail.trim());
    }
    if (parts.length) return parts.join("\n");
    return JSON.stringify(detail);
  }
  return null;
}
