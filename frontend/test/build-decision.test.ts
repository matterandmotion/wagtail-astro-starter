import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  changedInputs,
  decideBuild,
  MAX_FULL_BUILD_AGE_MS,
  nextState,
  STATE_VERSION,
  type BuildState,
} from '../scripts/lib/build-decision.mjs';
import { computeFingerprint } from '../scripts/lib/fingerprint.mjs';

const now = new Date('2026-12-14T12:00:00Z');
const fingerprint = { 'file:astro.config.ts': 'a', 'env:SITE_URL': 'b', 'node:major': '24' };
const state = (overrides: Partial<BuildState> = {}): BuildState => ({
  version: STATE_VERSION,
  fingerprint,
  fullRebuildToken: '1:4',
  lastFullBuildAt: '2026-12-12T12:00:00Z',
  lastBuildAt: '2026-12-14T11:00:00Z',
  mode: 'incremental',
  ...overrides,
});
const decide = (overrides: Partial<Parameters<typeof decideBuild>[0]> = {}) =>
  decideBuild({ state: state(), hasAstroCache: true, fingerprint, fullRebuildToken: '1:4', now, incrementalDisabled: false, ...overrides });

describe('decideBuild', () => {
  it('builds incrementally when nothing forces a full build', () => {
    expect(decide()).toEqual({ mode: 'incremental', reasons: ['nothing forces a full build; last full build 2 days ago'] });
  });

  it.each([
    ['there is no state', { state: null }, /no record of a previous successful build/],
    ['the Astro cache is gone', { hasAstroCache: false }, /no Astro incremental build cache/],
    ['the kill switch is set', { incrementalDisabled: true }, /ASTRO_INCREMENTAL=0/],
    ['the CMS asks for it', { fullRebuildToken: '1:5' }, /full_rebuild_token 1:4 → 1:5/],
    ['the state is from another wrapper version', { state: state({ version: 0 }) }, /wrapper version 0/],
    [
      'the last full build is older than 7 days',
      { state: state({ lastFullBuildAt: new Date(now.getTime() - MAX_FULL_BUILD_AGE_MS).toISOString() }) },
      /last full build was 7 days ago \(limit 7 days\)/,
    ],
    ['the last full build date is unreadable', { state: state({ lastFullBuildAt: 'yesterday' }) }, /unreadable/],
    [
      'an untracked input changed',
      { fingerprint: { ...fingerprint, 'env:SITE_URL': 'c', 'env:PUBLIC_X': 'd' } },
      /inputs Astro does not track changed: env:PUBLIC_X, env:SITE_URL/,
    ],
  ])('builds fully when %s', (_name, overrides, reason) => {
    const decision = decide(overrides as Partial<Parameters<typeof decideBuild>[0]>);
    expect(decision.mode).toBe('full');
    expect(decision.reasons.join('\n')).toMatch(reason);
  });

  it('lists every reason at once', () => {
    expect(decide({ fullRebuildToken: '1:5', hasAstroCache: false }).reasons).toHaveLength(2);
  });
});

describe('nextState', () => {
  it('moves lastFullBuildAt only on full builds', () => {
    const previous = state();
    const incremental = nextState({ previous, decision: { mode: 'incremental', reasons: [] }, fingerprint, fullRebuildToken: '1:4', now });
    expect(incremental.lastFullBuildAt).toBe(previous.lastFullBuildAt);
    expect(incremental.lastBuildAt).toBe(now.toISOString());
    const full = nextState({ previous, decision: { mode: 'full', reasons: [] }, fingerprint, fullRebuildToken: '1:5', now });
    expect(full).toMatchObject({ lastFullBuildAt: now.toISOString(), fullRebuildToken: '1:5', mode: 'full' });
  });
});

describe('changedInputs', () => {
  it('reports added, removed and changed inputs', () => {
    expect(changedInputs({ a: '1', b: '2' }, { b: '3', c: '4' })).toEqual(['a', 'b', 'c']);
  });
});

describe('computeFingerprint', () => {
  let root: string;
  afterEach(() => rm(root, { recursive: true, force: true }));

  it('hashes untracked files, relevant env values and the Node major version', async () => {
    root = await mkdtemp(join(tmpdir(), 'fingerprint-'));
    await mkdir(join(root, 'src', 'lib', 'cms'), { recursive: true });
    await writeFile(join(root, 'astro.config.ts'), 'export default {}');
    await writeFile(join(root, 'src', 'middleware.ts'), '');
    await writeFile(join(root, 'src', 'lib', 'cms', 'schemas.ts'), '');
    await writeFile(join(root, 'src', 'page.astro'), '');
    const env = { SITE_URL: 'https://www.example.com', PUBLIC_TURNSTILE_SITE_KEY: 'k', CMS_BUILD_TOKEN: 'secret', IMAGE_TRANSFORMS: '' };
    const first = await computeFingerprint({ root, env, nodeVersion: '24.24.0' });
    expect(Object.keys(first).sort()).toEqual([
      'env:PUBLIC_TURNSTILE_SITE_KEY',
      'env:SITE_URL',
      'file:astro.config.ts',
      'file:src/lib/cms/schemas.ts',
      'file:src/middleware.ts',
      'node:major',
    ]);
    expect(first['node:major']).toBe('24');
    // The token is not an input, and values are hashed, never stored.
    expect(JSON.stringify(first)).not.toContain('example.com');

    await writeFile(join(root, 'astro.config.ts'), 'export default { site: "x" }');
    const second = await computeFingerprint({ root, env, nodeVersion: '24.25.0' });
    expect(changedInputs(first, second)).toEqual(['file:astro.config.ts']);
  });
});
