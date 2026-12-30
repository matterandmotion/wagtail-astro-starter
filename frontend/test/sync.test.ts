import { describe, expect, it } from 'vitest';
import type { CmsClient } from '../src/lib/cms/client.ts';
import type { EntriesResponse, Entry, Manifest } from '../src/lib/cms/schemas.ts';
import {
  ContentSyncError,
  mapWithConcurrency,
  SCHEMA_FINGERPRINT_KEY,
  storeSingle,
  syncPages,
  type SyncMeta,
  type SyncStore,
} from '../src/lib/cms/sync.ts';
import { fixtureEntries, manifestFor, withTitle } from './helpers.ts';

/** Mirrors Astro's DataStore: set() skips an entry whose digest is unchanged. */
class MemoryStore implements SyncStore {
  entries = new Map<string, { data: Record<string, unknown>; digest: string }>();
  writes = 0;
  get(id: string) {
    return this.entries.get(id);
  }
  keys() {
    return [...this.entries.keys()];
  }
  set({ id, data, digest }: { id: string; data: Record<string, unknown>; digest: string }) {
    if (this.entries.get(id)?.digest === digest) return false;
    this.entries.set(id, { data, digest });
    this.writes++;
    return true;
  }
  delete(id: string) {
    this.entries.delete(id);
    this.writes++;
  }
  snapshot() {
    return JSON.stringify([...this.entries]);
  }
}

class MemoryMeta implements SyncMeta {
  values = new Map<string, string>();
  get(key: string) {
    return this.values.get(key);
  }
  set(key: string, value: string) {
    this.values.set(key, value);
  }
}

type Client = Pick<CmsClient, 'manifest' | 'entries'>;

/** A fake CMS over a list of entries; `respond` can tamper with entries responses. */
function fakeCms(entries: Entry[], respond: (ids: readonly string[], response: EntriesResponse) => EntriesResponse = (_, r) => r) {
  const requests: string[][] = [];
  let manifest: Manifest = manifestFor(entries);
  const client: Client = {
    manifest: async () => manifest,
    entries: async (ids) => {
      requests.push([...ids]);
      const byId = new Map(entries.map((entry) => [entry.id, entry]));
      const items = ids.flatMap((id) => (byId.has(id) ? [structuredClone(byId.get(id)!)] : []));
      return respond(ids, { schema_version: 1, items, missing: ids.filter((id) => !byId.has(id)) });
    },
  };
  return {
    client,
    requests,
    setManifest: (next: Manifest) => (manifest = next),
  };
}

async function seeded(entries = fixtureEntries()) {
  const store = new MemoryStore();
  const meta = new MemoryMeta();
  await syncPages({ client: fakeCms(entries).client, store, meta, schemaFingerprint: 'v1' });
  return { store, meta };
}

describe('syncPages', () => {
  it('fetches everything into an empty store', async () => {
    const entries = fixtureEntries();
    const store = new MemoryStore();
    const meta = new MemoryMeta();
    const cms = fakeCms(entries);
    const result = await syncPages({ client: cms.client, store, meta, schemaFingerprint: 'v1' });
    expect(result).toMatchObject({ fetched: entries.length, unchanged: 0, deleted: 0, schemaChanged: false });
    expect(store.keys().sort()).toEqual(entries.map((entry) => entry.id).sort());
    expect(store.get('page:4')?.digest).toBe(entries.find((entry) => entry.id === 'page:4')!.hash);
    expect(meta.get(SCHEMA_FINGERPRINT_KEY)).toBe('v1');
  });

  it('fetches nothing when the manifest is unchanged', async () => {
    const { store, meta } = await seeded();
    const entries = fixtureEntries();
    const cms = fakeCms(entries);
    const result = await syncPages({ client: cms.client, store, meta, schemaFingerprint: 'v1' });
    expect(result).toMatchObject({ fetched: 0, unchanged: entries.length, deleted: 0 });
    expect(cms.requests).toEqual([]);
  });

  it('fetches only changed entries and deletes removed ones', async () => {
    const { store, meta } = await seeded();
    const entries = fixtureEntries()
      .filter((entry) => entry.id !== 'page:22')
      .map((entry) => (entry.id === 'page:4' ? withTitle(entry, 'About the studio') : entry));
    const cms = fakeCms(entries);
    const result = await syncPages({ client: cms.client, store, meta, schemaFingerprint: 'v1' });
    expect(result).toMatchObject({ fetched: 1, unchanged: entries.length - 1, deleted: 1 });
    expect(cms.requests).toEqual([['page:4']]);
    expect(store.get('page:22')).toBeUndefined();
    expect((store.get('page:4')!.data as Entry).title).toBe('About the studio');
  });

  it('refetches everything when the entry schema changed, bypassing the digest check', async () => {
    const { store, meta } = await seeded();
    const writes = store.writes;
    const entries = fixtureEntries();
    const cms = fakeCms(entries);
    const result = await syncPages({ client: cms.client, store, meta, schemaFingerprint: 'v2' });
    expect(result).toMatchObject({ fetched: entries.length, schemaChanged: true });
    expect(store.writes).toBeGreaterThan(writes);
    expect(meta.get(SCHEMA_FINGERPRINT_KEY)).toBe('v2');
  });

  it('batches requests (at most 100 ids) with limited concurrency', async () => {
    const base = fixtureEntries()[0]!;
    const entries = Array.from({ length: 250 }, (_, i) => withTitle({ ...base, id: `page:${1000 + i}`, path: `/p${i}/` }, `P${i}`));
    let inFlight = 0;
    let peak = 0;
    const cms = fakeCms(entries);
    const client: Client = {
      manifest: cms.client.manifest,
      entries: async (ids) => {
        peak = Math.max(peak, ++inFlight);
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight--;
        return cms.client.entries(ids);
      },
    };
    await syncPages({ client, store: new MemoryStore(), meta: new MemoryMeta(), schemaFingerprint: 'v1', concurrency: 2 });
    expect(cms.requests.map((ids) => ids.length)).toEqual([100, 100, 50]);
    expect(peak).toBe(2);
  });

  describe('fails without touching the store', () => {
    const changed = () =>
      fixtureEntries().map((entry) => (entry.id === 'page:4' || entry.id === 'page:7' ? withTitle(entry, `${entry.title}!`) : entry));

    async function expectUntouched(client: Client, message: RegExp | string) {
      const { store, meta } = await seeded();
      const before = store.snapshot();
      const writes = store.writes;
      await expect(syncPages({ client, store, meta, schemaFingerprint: 'v1' })).rejects.toThrow(message);
      expect(store.snapshot()).toBe(before);
      expect(store.writes).toBe(writes);
    }

    it('when the CMS reports a requested entry as missing', async () => {
      const cms = fakeCms(changed(), (ids, response) => ({ ...response, items: response.items.slice(1), missing: [ids[0]!] }));
      await expectUntouched(cms.client, /requested entry as no longer live \(page:4\)/);
    });

    it('when an entry is silently not returned', async () => {
      const cms = fakeCms(changed(), (_ids, response) => ({ ...response, items: response.items.slice(1) }));
      await expectUntouched(cms.client, /did not return 1 requested entry \(page:4\)/);
    });

    it('when an entry changed between the manifest and the fetch', async () => {
      const cms = fakeCms(changed(), (_ids, response) => ({
        ...response,
        items: response.items.map((item) => (item.id === 'page:7' ? withTitle(item, 'Newer') : item)),
      }));
      await expectUntouched(cms.client, /page:7 \(\/contact\/\) changed while the build was syncing/);
    });

    it('when an entry contradicts the manifest', async () => {
      const cms = fakeCms(changed(), (_ids, response) => ({
        ...response,
        items: response.items.map((item) => (item.id === 'page:4' ? { ...item, path: '/elsewhere/' } : item)),
      }));
      await expectUntouched(cms.client, /page:4 does not match the manifest/);
    });

    it('when an unrequested entry is returned', async () => {
      const extra = fixtureEntries().find((entry) => entry.id === 'page:3')!;
      const cms = fakeCms(changed(), (_ids, response) => ({ ...response, items: [...response.items, extra] }));
      await expectUntouched(cms.client, /returned entry page:3, which was not requested/);
    });

    it('when a later batch fails', async () => {
      const cms = fakeCms(changed());
      let calls = 0;
      const client: Client = {
        manifest: cms.client.manifest,
        entries: async (ids) => {
          if (++calls === 2) throw new Error('HTTP 500 on the second batch');
          return cms.client.entries(ids);
        },
      };
      const { store, meta } = await seeded();
      const before = store.snapshot();
      await expect(syncPages({ client, store, meta, schemaFingerprint: 'v1', batchSize: 1, concurrency: 1 })).rejects.toThrow(
        /second batch/,
      );
      expect(store.snapshot()).toBe(before);
    });

    it('when the manifest count does not match its entries', async () => {
      const cms = fakeCms(changed());
      const manifest = manifestFor(changed());
      cms.setManifest({ ...manifest, count: manifest.count + 1 });
      await expectUntouched(cms.client, `count is ${manifest.count + 1} but it lists ${manifest.count} entries`);
    });

    it('when the manifest is empty', async () => {
      const cms = fakeCms([]);
      await expectUntouched(cms.client, /lists no entries/);
    });

    it('when the manifest lists a path twice', async () => {
      const entries = changed();
      const cms = fakeCms(entries);
      const manifest = manifestFor(entries);
      manifest.entries[1]!.path = manifest.entries[0]!.path;
      cms.setManifest(manifest);
      await expectUntouched(cms.client, `lists path "${manifest.entries[0]!.path}" more than once`);
    });
  });

  it('verifies the store after mutating it', async () => {
    const store = new MemoryStore();
    // A store that drops writes must not pass as synced.
    store.set = () => false;
    await expect(
      syncPages({ client: fakeCms(fixtureEntries()).client, store, meta: new MemoryMeta(), schemaFingerprint: 'v1' }),
    ).rejects.toThrow(ContentSyncError);
  });
});

describe('storeSingle', () => {
  it('replaces the only entry and checks the digest', () => {
    const store = new MemoryStore();
    storeSingle(store, 'globals', { hash: 'h1', a: 1 });
    storeSingle(store, 'globals', { hash: 'h2', a: 2 });
    expect(store.keys()).toEqual(['globals']);
    expect(store.get('globals')?.digest).toBe('h2');
  });
});

describe('mapWithConcurrency', () => {
  it('keeps order and stops starting work after a failure', async () => {
    const started: number[] = [];
    await expect(
      mapWithConcurrency([1, 2, 3, 4, 5], 1, async (n) => {
        started.push(n);
        if (n === 2) throw new Error('boom');
        return n;
      }),
    ).rejects.toThrow('boom');
    expect(started).toEqual([1, 2]);
    await expect(mapWithConcurrency([3, 1, 2], 2, async (n) => n * 10)).resolves.toEqual([30, 10, 20]);
  });
});
