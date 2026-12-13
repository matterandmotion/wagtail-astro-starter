// Read access to the synced CMS content for pages and endpoints.
import { getCollection, getEntry } from 'astro:content';
import { GLOBALS_ID, REDIRECTS_ID } from './cms/collections.ts';
import type { Entry, Globals, Redirects } from './cms/schemas.ts';
import { requireDigest, type Synced } from './routes.ts';

export async function getGlobals(): Promise<Synced<Globals>> {
  const entry = await getEntry('globals', GLOBALS_ID);
  if (!entry) throw new Error('Globals are missing from the content store: the CMS sync did not run.');
  return { data: entry.data, digest: requireDigest('globals', entry.id, entry.digest) };
}

export async function getRedirects(): Promise<Redirects> {
  const entry = await getEntry('redirects', REDIRECTS_ID);
  if (!entry) throw new Error('Redirects are missing from the content store: the CMS sync did not run.');
  return entry.data;
}

export async function getPages(): Promise<Synced<Entry>[]> {
  const pages = await getCollection('pages');
  if (pages.length === 0) throw new Error('The content store has no pages: refusing to build an empty site.');
  return pages.map((page) => ({ data: page.data, digest: requireDigest('pages', page.id, page.digest) }));
}
