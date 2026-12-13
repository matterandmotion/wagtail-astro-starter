// @ts-check
// Every /_astro/ file referenced by the output (HTML, CSS, JS) must exist:
// a missing hashed asset means a page restored from the incremental cache
// points at a bundle this build no longer produced.
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { isMain, listSiteFiles, runGateCli } from './lib/html.mjs';
import { ASSETS_DIR } from '../lib/paths.mjs';

const ASSET_REFERENCE = /\/_astro\/[^\s"'`()<>,;\\]+/g;

export async function checkAssets({ assetsDir = ASSETS_DIR } = {}) {
  const files = new Set(await listSiteFiles(assetsDir));
  const sources = [...files].filter((file) => /\.(html|css|js|mjs)$/.test(file));
  const errors = [];
  const referenced = new Set();
  for (const source of sources) {
    const text = await readFile(join(assetsDir, source), 'utf8');
    for (const [reference] of text.matchAll(ASSET_REFERENCE)) {
      const path = reference.replace(/[?#].*$/, '');
      referenced.add(path);
      if (!files.has(path)) errors.push(`${source} references ${path}, which is not in the output`);
    }
  }
  return { name: 'check:assets', errors, notes: [`${referenced.size} /_astro/ files referenced from ${sources.length} files`] };
}

if (isMain(import.meta.url)) await runGateCli(() => checkAssets());
