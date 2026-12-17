import { StitchStudioApp } from "@/components/StitchStudioApp";
import { loadCatalog } from "@/lib/catalog";

// The catalog is read on every request so edits to features_catalog.json show
// up without a rebuild.
export const dynamic = "force-dynamic";

export default async function Home() {
  const catalog = await loadCatalog();
  return <StitchStudioApp catalog={catalog} />;
}
