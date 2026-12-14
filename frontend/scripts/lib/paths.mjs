// @ts-check
// Locations shared by astro.config.ts, the build wrapper and the gates.
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = fileURLToPath(new URL('../../', import.meta.url));

// Astro's default cacheDir, set explicitly so the wrapper's state lives next
// to Astro's incremental cache. Workers Builds caches node_modules/.astro.
export const CACHE_DIR = join(ROOT, 'node_modules', '.astro');

// Where the CMS loaders record what they synced (site status, entry hashes)
// for the gates, which must not infer those facts from the output they check.
export const SYNC_FACTS_DIR = join(CACHE_DIR, 'cms-sync');

// @astrojs/cloudflare 15 writes the Build Output Specification here; it is
// what `cf deploy --prebuilt` uploads.
export const OUTPUT_DIR = join(ROOT, '.cloudflare', 'output');
export const WORKER_DIR = join(OUTPUT_DIR, 'v1', 'workers', 'default');
export const ASSETS_DIR = join(WORKER_DIR, 'assets');
