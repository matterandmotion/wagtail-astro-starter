import { describe, expect, it } from 'vitest';
import { pageCacheKey, pathParam, requireDigest } from '../src/lib/routes.ts';
import { fixtureEntry, fixtureGlobals } from './helpers.ts';

describe('cacheKey', () => {
  it('combines the page digest and the globals digest', () => {
    const page = { data: fixtureEntry('page:4'), digest: 'page-hash' };
    const globals = { data: fixtureGlobals(), digest: 'globals-hash' };
    expect(pageCacheKey(page, globals)).toBe('page-hash:globals-hash');
  });

  it('refuses a missing digest instead of caching on "undefined"', () => {
    expect(() => requireDigest('pages', 'page:4', undefined)).toThrow(/has no digest/);
    expect(() => requireDigest('pages', 'page:4', '')).toThrow(/has no digest/);
    expect(requireDigest('pages', 'page:4', 'abc')).toBe('abc');
  });
});

describe('pathParam', () => {
  it('maps site paths to the catch-all param', () => {
    expect(pathParam('/')).toBeUndefined();
    expect(pathParam('/about/')).toBe('about');
    expect(pathParam('/journal/new-studio/')).toBe('journal/new-studio');
  });

  it.each(['/api/', '/media/x/', '/cdn-cgi/', '/_astro/', '/_headers/', '/404/'])('refuses the reserved path %s', (path) => {
    expect(() => pathParam(path)).toThrow(/collides with a path the frontend owns/);
  });

  it('allows reserved names below the top level', () => {
    expect(pathParam('/docs/api/')).toBe('docs/api');
  });
});
