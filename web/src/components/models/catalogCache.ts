import { fetchProviderModels } from "../../api/client";
import type { ModelInfo } from "../../api/client.types";

/** One catalog request per provider, shared by the ring, the main popover and the "All" layer. A failure is not kept
 *  (the next open asks again); a success is reused for TTL_MS so a changed key or base URL shows up. */
const TTL_MS = 5 * 60_000;
const cache = new Map<number, { at: number; p: Promise<ModelInfo[]> }>();

export function providerCatalog(id: number): Promise<ModelInfo[]> {
  const hit = cache.get(id);
  if (hit && Date.now() - hit.at < TTL_MS) return hit.p;
  // Deferred into the promise so an unavailable client (offline, a test's partial mock) is a rejection.
  const p = Promise.resolve().then(() => fetchProviderModels(id)).then((r) => r.models);
  cache.set(id, { at: Date.now(), p });
  p.catch(() => { if (cache.get(id)?.p === p) cache.delete(id); });
  return p;
}

export function resetCatalogCache() { cache.clear(); }
