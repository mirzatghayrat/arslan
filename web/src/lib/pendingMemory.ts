import { companionApi, type MemoryProposal } from "../api/companion";

/**
 * Every memory entry that was not remembered directly, as one list: Memory's "To sort" (v0.1.64, INB2; it left
 * the Inbox, and nothing here is pushed or counted in the badge). They wait because they are sensitive, were
 * written in a conversation that read outside content, or with nobody present, …: /memory/proposals.
 * v0.1.66 (memory merge): the one review inbox. The v1 curation cards (/brain/proposals) and the graph's own
 * inbox are gone; nothing has written a curation card since memory v2.
 * Learned practices are not here since v0.1.64 (INB1): one that is not in effect is listed with its
 * reason in Memory's "learned practices", and nothing waits for an OK.
 */
export interface PendingMemoryItem {
  key: string;
  text: string;
  sensitive: boolean;
  /** A memory entry's proposal says why it waits (INB2): sensitive / external_seen / not_present, or
   *  confirmation_required for the rest, including every one from before v0.1.64. */
  reason?: string;
  createdAt: string | null;
  /** Keep it: confirmed, only for local models (sensitive acknowledged). */
  accept: () => Promise<unknown>;
  reject: () => Promise<unknown>;
  /** The memory proposal itself, for the full review dialog (scope, cloud choice, conflicts). */
  proposal?: MemoryProposal;
}

const PAGE = 100;            // what /memory/proposals returns per call
const MAX_ROWS = 2000;       // a backstop against a source that never says it is done

/** Every row, page by page (#475 review): "To sort" lists all that wait, not the first page. */
async function allPages<T>(page: (offset: number) => Promise<T[]>): Promise<T[]> {
  const out: T[] = [];
  for (let offset = 0; offset < MAX_ROWS; offset += PAGE) {
    const rows = await page(offset);
    out.push(...rows);
    if (rows.length < PAGE) break;
  }
  return out;
}

export async function loadPendingMemory(): Promise<PendingMemoryItem[]> {
  const rows = await allPages((offset) => companionApi.proposals(offset));
  return rows.map((p): PendingMemoryItem => {
    const sensitive = p.entry.sensitivity !== "normal";
    return {
      key: `m:${p.id}`, sensitive, reason: p.reason, createdAt: p.entry.created_at ?? null, proposal: p,
      text: p.candidate?.content ?? p.entry.content ?? "",
      // Kept for local models only: the safe default for something that waited. Both answers name the version
      // the row showed (#475 recheck, G4): one that changed since is refused, and Memory shows it again.
      // v0.1.66 duplicates review: keeping it keeps the write's own use (a form write's cloud choice), never wider
      // for a sensitive one.
      accept: () => companionApi.resolveProposal(p.id, true, sensitive,
        !sensitive && p.candidate?.use_policy === "cloud_allowed", p.entry.version),
      reject: () => companionApi.resolveProposal(p.id, false, false, false, p.entry.version),
    };
  }).sort((a, b) => (b.createdAt ?? "").localeCompare(a.createdAt ?? ""));
}
