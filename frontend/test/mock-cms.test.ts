// The mock CMS against the real client and sync: proves each failure mode the
// build relies on is detected end to end, over HTTP.
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { checkContractFixtures, crossCheck } from '../scripts/contract-check.mjs';
import { canonicalJson, contractHash, startMockCms } from '../scripts/mock-cms.mjs';
import { createCmsClient } from '../src/lib/cms/client.ts';
import { syncPages, type SyncStore } from '../src/lib/cms/sync.ts';
import { fixtureEntries } from './helpers.ts';

let mock: Awaited<ReturnType<typeof startMockCms>>;
/** The mock serves the fixture entries. */
const pageCount = fixtureEntries().length;
const control = (action: string, body?: unknown) =>
  fetch(`${mock.url}/__mock/${action}`, body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }).then(
    (response) => response.json(),
  );
const client = (token = mock.token) =>
  createCmsClient({ baseUrl: mock.url, token, timeoutMs: 300, attempts: 2, retryDelayMs: 1 });

function memoryStore(): SyncStore & { size: () => number } {
  const map = new Map<string, { digest: string }>();
  return {
    get: (id) => map.get(id),
    keys: () => [...map.keys()],
    set: ({ id, digest }) => (map.get(id)?.digest === digest ? false : (map.set(id, { digest }), true)),
    delete: (id) => void map.delete(id),
    size: () => map.size,
  };
}
const sync = (store = memoryStore()) => {
  const meta = new Map<string, string>();
  return syncPages({
    client: client(),
    store,
    meta: { get: (key) => meta.get(key), set: (key, value) => void meta.set(key, value) },
    schemaFingerprint: 'v1',
  });
};

beforeAll(async () => {
  mock = await startMockCms();
});
afterAll(() => mock.close());
beforeEach(() => control('reset', {}));

describe('hashing', () => {
  it('matches the contract: sorted keys, no whitespace, without the own hash', () => {
    expect(canonicalJson({ b: 1, a: { d: [1, { f: 2, e: 3 }], c: 'é' } })).toBe('{"a":{"c":"é","d":[1,{"e":3,"f":2}]},"b":1}');
    expect(contractHash({ a: 1, hash: 'ignored' })).toBe(contractHash({ a: 1 }));
  });
});

describe('mock CMS with the real client', () => {
  it('serves a consistent manifest, entries, globals and redirects', async () => {
    const cms = client();
    const manifest = await cms.manifest();
    const entries = await cms.entries(manifest.entries.map((row) => row.id));
    expect(crossCheck(manifest, entries)).toEqual([]);
    expect((await cms.globals()).hash).toBe(manifest.globals_hash);
    expect((await cms.redirects()).hash).toBe(manifest.redirects_hash);
  });

  it('changes exactly one hash when an entry is mutated', async () => {
    const before = await client().manifest();
    await control('mutate', { target: 'page:4', set: { title: 'Changed' } });
    const after = await client().manifest();
    const changed = after.entries.filter((row, i) => row.hash !== before.entries[i]!.hash);
    expect(changed.map((row) => row.id)).toEqual(['page:4']);
    expect(after.globals_hash).toBe(before.globals_hash);
  });

  it.each([
    ['500', 'manifest', /HTTP 500 \(server_error: Injected failure\)/],
    ['timeout', 'manifest', /timed out after 300 ms/],
    ['401', 'manifest', /HTTP 401 \(unauthorized/],
    ['malformed', 'manifest', /malformed JSON/],
    ['schema-version', 'manifest', /schema_version 2/],
    ['zero', 'manifest', /lists no entries/],
    ['count-mismatch', 'manifest', `count is ${pageCount + 1} but it lists ${pageCount} entries`],
    ['invalid-entry', 'entries', /does not match the contract[\s\S]*seo\.canonical/],
    ['missing', 'entries', /as no longer live/],
  ])('fails the sync on "%s" (%s)', async (mode, endpoint, message) => {
    await control('fail', { mode, endpoint });
    const store = memoryStore();
    await expect(sync(store)).rejects.toThrow(message);
    expect(store.size()).toBe(0);
  });

  it('rejects a wrong token', async () => {
    await expect(client('wrong').manifest()).rejects.toThrow(/HTTP 401/);
  });

  it('records which entries were requested', async () => {
    await sync();
    const state = (await control('state')) as { requests: { endpoint: string; ids?: string[] }[] };
    expect(state.requests.map((request) => request.endpoint)).toEqual(['manifest', 'entries']);
    expect(state.requests[1]!.ids).toHaveLength(pageCount);
  });
});

describe('contract:check', () => {
  let dir: string;
  beforeEach(async () => {
    dir = await mkdtemp(join(tmpdir(), 'contract-'));
  });
  afterEach(() => rm(dir, { recursive: true, force: true }));

  const authorized = <T = unknown>(path: string) =>
    fetch(`${mock.url}/api/headless/v1/${path}`, { headers: { Authorization: `Bearer ${mock.token}` } }).then(
      (r) => r.json() as Promise<T>,
    );

  it('skips an empty folder', async () => {
    expect(await checkContractFixtures({ dir })).toMatchObject({ skipped: true });
  });

  it('accepts responses that follow the contract', async () => {
    const manifest = await authorized<{ entries: { id: string }[] }>('manifest');
    const ids = manifest.entries.map((row) => row.id).join(',');
    for (const [file, body] of Object.entries({
      'manifest.json': manifest,
      'entries.json': await authorized(`entries?ids=${encodeURIComponent(ids)}`),
      'globals.json': await authorized('globals'),
      'redirects.json': await authorized('redirects'),
    })) {
      await writeFile(join(dir, file), JSON.stringify(body));
    }
    expect(await checkContractFixtures({ dir })).toMatchObject({ skipped: false, errors: [] });
  });

  it('reports schema errors, unknown fixtures and manifest/entries disagreement', async () => {
    const manifest = await authorized('manifest');
    await writeFile(join(dir, 'manifest.json'), JSON.stringify(manifest));
    await writeFile(join(dir, 'entries.json'), JSON.stringify({ schema_version: 1, items: [], missing: [] }));
    await writeFile(join(dir, 'globals.json'), JSON.stringify({ schema_version: 1 }));
    await writeFile(join(dir, 'events.json'), '{}');
    const { errors } = await checkContractFixtures({ dir });
    expect(errors).toContainEqual('events.json: no schema for this fixture; add it to scripts/contract-check.mjs');
    expect(errors).toContainEqual(expect.stringMatching(/^globals\.json does not match the contract/));
    expect(errors).toContainEqual(expect.stringMatching(/manifest vs entries: manifest lists page:20, entries\.json does not contain it/));
  });

  it('checks each subdirectory as a set of its own', async () => {
    await mkdir(join(dir, 'edge-cases'));
    await writeFile(join(dir, 'edge-cases', 'redirects.json'), JSON.stringify(await authorized('redirects')));
    await writeFile(join(dir, 'edge-cases', 'globals.json'), JSON.stringify({ schema_version: 1 }));
    const result = await checkContractFixtures({ dir });
    expect(result.checked).toEqual(['edge-cases/globals.json', 'edge-cases/redirects.json']);
    expect(result.errors).toEqual([expect.stringMatching(/^edge-cases\/globals\.json does not match the contract/)]);
  });
});
