import { readFile } from "node:fs/promises";
import path from "node:path";
import type { Catalog } from "../types/catalog";

/**
 * The catalog lives at the repo root and is shared with backend/compiler.py.
 * It is read from disk on every request so edits show up without a rebuild.
 */
export async function loadCatalog(): Promise<Catalog> {
  const file = path.join(process.cwd(), "..", "features_catalog.json");
  return JSON.parse(await readFile(file, "utf8")) as Catalog;
}
