// Pure helpers for the catch-all page route (kept apart from site.ts, which
// needs the Astro runtime, so they can be unit-tested).
import type { Entry, Globals } from './cms/schemas.ts';

export interface Synced<T> {
  data: T;
  digest: string;
}

/**
 * Every entry must carry its digest: `cacheKey` is built from it, and a
 * missing digest would become the string "undefined" and freeze the page.
 */
export function requireDigest(collection: string, id: string, digest: unknown): string {
  if (typeof digest !== 'string' || digest === '') {
    throw new Error(`Content entry ${collection}/${id} has no digest; the CMS loader must set it.`);
  }
  return digest;
}

/** A page re-renders when its own content or anything shared (globals) changes. */
export function pageCacheKey(page: Synced<Entry>, globals: Synced<Globals>): string {
  return `${requireDigest('pages', page.data.id, page.digest)}:${requireDigest('globals', 'globals', globals.digest)}`;
}

// Top-level paths the frontend owns. The backend refuses these slugs; a
// leading underscore is also refused because Cloudflare reads _headers and
// _redirects from the root of the assets.
const RESERVED_SEGMENTS = new Set(['api', 'media', 'cdn-cgi', '404', '500']);

/** The catch-all route's `path` param for a site path ("/" → undefined, "/a/b/" → "a/b"). */
export function pathParam(path: string): string | undefined {
  const trimmed = path.replace(/^\/+|\/+$/g, '');
  const first = trimmed.split('/')[0]!;
  if (RESERVED_SEGMENTS.has(first) || first.startsWith('_')) {
    throw new Error(`CMS page path ${path} collides with a path the frontend owns (/${first}/).`);
  }
  return trimmed === '' ? undefined : trimmed;
}
