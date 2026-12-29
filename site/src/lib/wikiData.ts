import type {
  CardsDoc,
  DrinksDoc,
  IdolsDoc,
  SupportsDoc,
  WikiDataset,
  WikiManifest,
} from "./types.ts";

async function fetchJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { cache: "no-cache" });
  if (!res.ok) {
    throw new Error(`${url} returned HTTP ${res.status}`);
  }
  const ct = res.headers.get("content-type") ?? "";
  if (ct.includes("text/html")) {
    throw new Error(`${url} returned HTML instead of JSON`);
  }
  return (await res.json()) as T;
}

export async function loadWikiDataset(baseDir: "./data" | "./data-sample" = "./data"): Promise<WikiDataset> {
  const [manifest, supports, cards, drinks, idols] = await Promise.all([
    fetchJson<WikiManifest>(`${baseDir}/manifest.json`),
    fetchJson<SupportsDoc>(`${baseDir}/supports.json`),
    fetchJson<CardsDoc>(`${baseDir}/cards.json`),
    fetchJson<DrinksDoc>(`${baseDir}/drinks.json`),
    fetchJson<IdolsDoc>(`${baseDir}/idols.json`),
  ]);

  if (manifest.schema !== "computed_wiki_v1") {
    throw new Error(`Unexpected manifest schema: ${manifest.schema}`);
  }

  return {
    source: baseDir === "./data" ? "live" : "sample",
    manifest,
    supports,
    cards,
    drinks,
    idols,
  };
}
