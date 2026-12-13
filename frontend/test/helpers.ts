// Fixture access for tests: the same files and hashing as the mock CMS.
import { readdirSync, readFileSync } from 'node:fs';
import { contractHash } from '../scripts/mock-cms.mjs';
import type { Entry, Globals, Manifest, Redirects } from '../src/lib/cms/schemas.ts';

const dir = new URL('./fixtures/', import.meta.url);
const read = (path: string): Record<string, any> => JSON.parse(readFileSync(new URL(path, dir), 'utf8'));

export function fixtureEntries(): Entry[] {
  return readdirSync(new URL('entries/', dir))
    .filter((file) => file.endsWith('.json'))
    .sort()
    .map((file) => {
      const entry = read(`entries/${file}`);
      return { ...entry, hash: contractHash(entry) } as Entry;
    });
}

export function fixtureEntry(id: string): Entry {
  const entry = fixtureEntries().find((candidate) => candidate.id === id);
  if (!entry) throw new Error(`No fixture entry ${id}`);
  return structuredClone(entry);
}

export function fixtureGlobals(overrides: (globals: Globals) => void = () => {}): Globals {
  const raw = read('globals.json');
  const globals = { schema_version: 1, ...raw, hash: contractHash(raw) } as unknown as Globals;
  overrides(globals);
  return globals;
}

export function fixtureRedirects(): Redirects {
  const raw = read('redirects.json');
  return { schema_version: 1, ...raw, hash: contractHash(raw) } as unknown as Redirects;
}

export function manifestFor(entries: readonly Entry[], token = '1:1'): Manifest {
  return {
    schema_version: 1,
    generated_at: '2026-12-14T10:00:00Z',
    full_rebuild_token: token,
    globals_hash: 'a'.repeat(64),
    redirects_hash: 'b'.repeat(64),
    count: entries.length,
    entries: entries.map(({ id, hash, path, type }) => ({ id, hash, path, type })),
  };
}

/** A changed copy of an entry with a recomputed hash. */
export function withTitle(entry: Entry, title: string): Entry {
  const { hash: _hash, ...rest } = { ...structuredClone(entry), title };
  return { ...rest, hash: contractHash(rest) } as Entry;
}
