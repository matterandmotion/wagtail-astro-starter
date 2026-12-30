// @ts-check
// Reads what the CMS loaders recorded during the last content sync
// (src/lib/cms/loader.ts writes these files into cacheDir).
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { SYNC_FACTS_DIR } from '../../lib/paths.mjs';

/**
 * @typedef {{ ga4: string | null, gtm: string | null, meta_pixel: string | null }} TrackingFacts
 * @typedef {{
 *   status: 'staging' | 'live', production_url: string, tracking?: TrackingFacts, indexnow_key?: string | null
 * }} GlobalsFacts
 * @typedef {{ entries: { id: string, hash: string, path: string, type: string }[] }} PagesFacts
 */

/** @returns {Promise<any>} */
async function read(/** @type {string} */ dir, /** @type {string} */ name) {
  try {
    return JSON.parse(await readFile(join(dir, `${name}.json`), 'utf8'));
  } catch (cause) {
    throw new Error(`No record of the last content sync (${name}.json in ${dir}); run a build first.`, { cause });
  }
}

/** @returns {Promise<GlobalsFacts>} */
export const readGlobalsFacts = (dir = SYNC_FACTS_DIR) => read(dir, 'globals');

/** @returns {Promise<PagesFacts>} */
export const readPagesFacts = (dir = SYNC_FACTS_DIR) => read(dir, 'pages');
