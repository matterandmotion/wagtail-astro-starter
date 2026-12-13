// @ts-check
// The deployed Worker must stay small and must not embed the content store:
// on-demand routes that import astro:content would ship every page's data.
// Entry hashes from the last sync are distinctive enough to detect that.
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';
import { readPagesFacts } from './lib/facts.mjs';
import { isMain, listSiteFiles, runGateCli } from './lib/html.mjs';
import { SYNC_FACTS_DIR, WORKER_DIR } from '../lib/paths.mjs';

/** Gzipped Worker code budget; Cloudflare's own limit is 3 MiB (free) / 10 MiB (paid). */
export const BUNDLE_LIMIT_BYTES = 1024 * 1024;

/** @param {{ workerDir?: string, factsDir?: string, limitBytes?: number }} [options] */
export async function checkBundle({ workerDir = WORKER_DIR, factsDir = SYNC_FACTS_DIR, limitBytes = BUNDLE_LIMIT_BYTES } = {}) {
  const name = 'check:bundle';
  const code = (await listSiteFiles(workerDir)).filter((file) => !file.startsWith('/assets/') && /\.(m?js|wasm)$/.test(file));
  if (code.length === 0) return { name, errors: [], notes: ['assets-only build: no Worker code'] };

  const sentinels = (await readPagesFacts(factsDir)).entries.map((entry) => entry.hash);
  const errors = [];
  let gzipped = 0;
  for (const file of code) {
    const bytes = await readFile(join(workerDir, file));
    gzipped += gzipSync(bytes).length;
    const text = bytes.toString('latin1');
    const leaked = sentinels.filter((hash) => text.includes(hash));
    if (leaked.length > 0) {
      errors.push(`${file} contains content data (${leaked.length} entry hashes): an on-demand route imports the content store`);
    }
  }
  if (gzipped > limitBytes) {
    errors.push(`Worker code is ${(gzipped / 1024).toFixed(0)} KiB gzipped, over the ${(limitBytes / 1024).toFixed(0)} KiB budget`);
  }
  return { name, errors, notes: [`${code.length} Worker files, ${(gzipped / 1024).toFixed(1)} KiB gzipped`] };
}

if (isMain(import.meta.url)) await runGateCli(() => checkBundle());
