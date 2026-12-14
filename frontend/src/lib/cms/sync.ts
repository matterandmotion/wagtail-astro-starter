// The content sync, kept free of Astro imports so it can be tested directly.
// Fail-closed and all-or-nothing: everything is fetched and validated before
// the store is touched, because Astro's data store autosaves and a half-
// updated store would leak into the next build.
import { MAX_IDS_PER_REQUEST, type CmsClient } from './client.ts';
import type { Entry, Manifest, ManifestEntry } from './schemas.ts';

/** The subset of Astro's loader DataStore that the sync uses. */
export interface SyncStore {
  get(id: string): { digest?: string | number | undefined } | undefined;
  keys(): string[];
  set(entry: { id: string; data: Record<string, unknown>; digest: string }): boolean;
  delete(id: string): void;
}

/** The subset of Astro's loader MetaStore that the sync uses. */
export interface SyncMeta {
  get(key: string): string | undefined;
  set(key: string, value: string): void;
}

export class ContentSyncError extends Error {
  override name = 'ContentSyncError';
}

export interface PagesSyncOptions {
  client: Pick<CmsClient, 'manifest' | 'entries'>;
  store: SyncStore;
  meta: SyncMeta;
  /**
   * Fingerprint of the entry schema. Entries are stored as parsed (unknown
   * fields stripped), so when the schema changes every entry is fetched again
   * even though its hash did not change.
   */
  schemaFingerprint: string;
  batchSize?: number;
  concurrency?: number;
}

export interface PagesSyncResult {
  manifest: Manifest;
  fetched: number;
  unchanged: number;
  deleted: number;
  /** The store held entries parsed with a different entry schema (all were refetched). */
  schemaChanged: boolean;
}

export const SCHEMA_FINGERPRINT_KEY = 'schema-fingerprint';

export async function syncPages(options: PagesSyncOptions): Promise<PagesSyncResult> {
  const { client, store, meta, schemaFingerprint } = options;
  const batchSize = Math.min(options.batchSize ?? MAX_IDS_PER_REQUEST, MAX_IDS_PER_REQUEST);
  const concurrency = options.concurrency ?? 4;

  const manifest = await client.manifest();
  checkManifest(manifest);

  const rows = new Map(manifest.entries.map((row) => [row.id, row]));
  const storedFingerprint = meta.get(SCHEMA_FINGERPRINT_KEY);
  // An empty store has no fingerprint yet; everything is fetched either way.
  const refetchAll = storedFingerprint !== schemaFingerprint;
  const changedIds = manifest.entries
    .filter((row) => refetchAll || digestOf(store, row.id) !== row.hash)
    .map((row) => row.id);
  const removedIds = store.keys().filter((id) => !rows.has(id));

  const fetched = await fetchEntries(client, changedIds, rows, batchSize, concurrency);

  // Everything is fetched and validated: only now is the store mutated.
  for (const entry of fetched) {
    // store.set() ignores an entry whose digest is unchanged, which a refetch
    // after a schema change must bypass.
    if (digestOf(store, entry.id) === entry.hash) store.delete(entry.id);
    store.set({ id: entry.id, data: entry, digest: entry.hash });
  }
  for (const id of removedIds) store.delete(id);

  verifyStore(store, manifest);
  meta.set(SCHEMA_FINGERPRINT_KEY, schemaFingerprint);

  return {
    manifest,
    fetched: fetched.length,
    unchanged: manifest.count - fetched.length,
    deleted: removedIds.length,
    schemaChanged: refetchAll && storedFingerprint !== undefined,
  };
}

/** Replaces the single entry of the globals or redirects collection. */
export function storeSingle(store: SyncStore, id: string, data: { hash: string } & Record<string, unknown>): void {
  for (const key of store.keys()) store.delete(key);
  store.set({ id, data, digest: data.hash });
  if (store.keys().length !== 1 || digestOf(store, id) !== data.hash) {
    throw new ContentSyncError(`Content store for "${id}" did not accept the new data.`);
  }
}

function digestOf(store: SyncStore, id: string): string | undefined {
  const digest = store.get(id)?.digest;
  return digest === undefined ? undefined : String(digest);
}

function checkManifest(manifest: Manifest): void {
  if (manifest.count !== manifest.entries.length) {
    throw new ContentSyncError(
      `CMS manifest is inconsistent: count is ${manifest.count} but it lists ${manifest.entries.length} entries.`,
    );
  }
  if (manifest.count === 0) {
    throw new ContentSyncError('CMS manifest lists no entries. A site always has a home page; refusing to build an empty site.');
  }
  for (const key of ['id', 'path'] as const) {
    const seen = new Set<string>();
    for (const row of manifest.entries) {
      if (seen.has(row[key])) {
        throw new ContentSyncError(`CMS manifest lists ${key} ${JSON.stringify(row[key])} more than once.`);
      }
      seen.add(row[key]);
    }
  }
}

async function fetchEntries(
  client: Pick<CmsClient, 'entries'>,
  ids: string[],
  rows: Map<string, ManifestEntry>,
  batchSize: number,
  concurrency: number,
): Promise<Entry[]> {
  const batches: string[][] = [];
  for (let i = 0; i < ids.length; i += batchSize) batches.push(ids.slice(i, i + batchSize));
  const responses = await mapWithConcurrency(batches, concurrency, (batch) => client.entries(batch));

  const missing = responses.flatMap((response) => response.missing);
  if (missing.length > 0) {
    throw new ContentSyncError(
      `CMS reports ${missing.length} requested ${plural(missing.length, 'entry', 'entries')} as no longer live ` +
        `(${preview(missing)}). The unpublish has queued another build.`,
    );
  }

  const requested = new Set(ids);
  const entries = new Map<string, Entry>();
  for (const entry of responses.flatMap((response) => response.items)) {
    const row = rows.get(entry.id);
    if (!row || !requested.has(entry.id)) {
      throw new ContentSyncError(`CMS returned entry ${entry.id}, which was not requested.`);
    }
    if (entries.has(entry.id)) {
      throw new ContentSyncError(`CMS returned entry ${entry.id} more than once.`);
    }
    if (entry.hash !== row.hash) {
      throw new ContentSyncError(
        `Entry ${entry.id} (${row.path}) changed while the build was syncing (manifest hash ${row.hash}, ` +
          `entry hash ${entry.hash || '(empty)'}). The change has queued another build.`,
      );
    }
    if (entry.path !== row.path || entry.type !== row.type) {
      throw new ContentSyncError(
        `Entry ${entry.id} does not match the manifest: ${entry.type} at ${entry.path}, ` +
          `manifest says ${row.type} at ${row.path}.`,
      );
    }
    entries.set(entry.id, entry);
  }

  const notReturned = ids.filter((id) => !entries.has(id));
  if (notReturned.length > 0) {
    throw new ContentSyncError(
      `CMS did not return ${notReturned.length} requested ${plural(notReturned.length, 'entry', 'entries')} ` +
        `(${preview(notReturned)}).`,
    );
  }
  return ids.map((id) => entries.get(id)!);
}

function verifyStore(store: SyncStore, manifest: Manifest): void {
  const size = store.keys().length;
  if (size !== manifest.count) {
    throw new ContentSyncError(`Content store holds ${size} entries after syncing, but the manifest lists ${manifest.count}.`);
  }
  const stale = manifest.entries.filter((row) => digestOf(store, row.id) !== row.hash);
  if (stale.length > 0) {
    throw new ContentSyncError(
      `Content store does not match the manifest after syncing (${preview(stale.map((row) => row.id))}).`,
    );
  }
}

/** Runs `task` over `items` with at most `limit` in flight; stops starting new work after a failure. */
export async function mapWithConcurrency<T, R>(
  items: readonly T[],
  limit: number,
  task: (item: T) => Promise<R>,
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let next = 0;
  let failed = false;
  async function worker(): Promise<void> {
    while (!failed && next < items.length) {
      const index = next++;
      try {
        results[index] = await task(items[index]!);
      } catch (error) {
        failed = true;
        throw error;
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return results;
}

function plural(count: number, one: string, many: string): string {
  return count === 1 ? one : many;
}

function preview(ids: readonly string[]): string {
  return ids.length > 10 ? `${ids.slice(0, 10).join(', ')}, …` : ids.join(', ');
}
