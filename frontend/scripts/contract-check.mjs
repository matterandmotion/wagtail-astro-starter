// @ts-check
// `pnpm contract:check`: validates the backend's real responses in
// ../contract/fixtures/ against the frontend's zod schemas, and checks that
// the manifest and the entries agree. Each subdirectory is a further set
// checked the same way (edge-cases/: awkward content the backend accepts).
// Skips only when there are no fixtures.
import { readdir, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { z } from 'astro/zod';
import {
  entriesResponseSchema,
  globalsSchema,
  manifestSchema,
  previewResponseSchema,
  redirectsSchema,
} from '../src/lib/cms/schemas.ts';

const FIXTURES_DIR = fileURLToPath(new URL('../../contract/fixtures/', import.meta.url));

/** @type {Record<string, z.ZodType>} */
const SCHEMAS = {
  'manifest.json': manifestSchema,
  'entries.json': entriesResponseSchema,
  'globals.json': globalsSchema,
  'redirects.json': redirectsSchema,
  'preview.json': previewResponseSchema,
};

/**
 * Cross-checks a parsed manifest against a parsed entries response.
 * @param {z.infer<typeof manifestSchema>} manifest
 * @param {z.infer<typeof entriesResponseSchema>} entries
 */
export function crossCheck(manifest, entries) {
  const errors = [];
  const byId = new Map(entries.items.map((entry) => [entry.id, entry]));
  if (manifest.count !== manifest.entries.length) {
    errors.push(`manifest count ${manifest.count} != ${manifest.entries.length} entries`);
  }
  for (const row of manifest.entries) {
    const entry = byId.get(row.id);
    if (!entry) errors.push(`manifest lists ${row.id}, entries.json does not contain it`);
    else if (entry.hash !== row.hash || entry.path !== row.path || entry.type !== row.type) {
      errors.push(`${row.id}: manifest hash/path/type differ from the entry`);
    }
  }
  const listed = new Set(manifest.entries.map((row) => row.id));
  for (const id of byId.keys()) if (!listed.has(id)) errors.push(`entries.json has ${id}, the manifest does not list it`);
  return errors;
}

/** @param {{ dir?: string }} [options] */
export async function checkContractFixtures({ dir = FIXTURES_DIR } = {}) {
  /** @type {import('node:fs').Dirent[]} */
  let entries;
  try {
    entries = await readdir(dir, { withFileTypes: true });
  } catch {
    entries = [];
  }
  const files = entries.filter((entry) => entry.isFile() && entry.name.endsWith('.json')).map((entry) => entry.name).sort();
  const sets = entries.filter((entry) => entry.isDirectory()).map((entry) => entry.name).sort();
  if (files.length === 0 && sets.length === 0) return { skipped: true, errors: [], checked: [] };

  const result = await checkFixtureSet(dir, files);
  for (const set of sets) {
    const nested = await checkContractFixtures({ dir: join(dir, set) });
    result.errors.push(...nested.errors.map((error) => `${set}/${error}`));
    result.checked.push(...nested.checked.map((file) => `${set}/${file}`));
  }
  return { skipped: false, ...result };
}

/** Validates one directory's fixtures and cross-checks its manifest and entries. */
async function checkFixtureSet(/** @type {string} */ dir, /** @type {string[]} */ files) {
  const errors = [];
  /** @type {Record<string, any>} */
  const parsed = {};
  for (const file of files) {
    const schema = SCHEMAS[file];
    if (!schema) {
      errors.push(`${file}: no schema for this fixture; add it to scripts/contract-check.mjs`);
      continue;
    }
    let json;
    try {
      json = JSON.parse(await readFile(join(dir, file), 'utf8'));
    } catch (error) {
      errors.push(`${file}: not valid JSON (${error instanceof Error ? error.message : error})`);
      continue;
    }
    const result = schema.safeParse(json);
    if (result.success) parsed[file] = result.data;
    else errors.push(`${file} does not match the contract:\n${z.prettifyError(result.error)}`);
  }
  if (parsed['manifest.json'] && parsed['entries.json']) {
    errors.push(...crossCheck(parsed['manifest.json'], parsed['entries.json']).map((error) => `manifest vs entries: ${error}`));
  }
  return { errors, checked: [...files] };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const result = await checkContractFixtures();
  if (result.skipped) {
    console.log(`contract:check skipped: no fixtures in ${FIXTURES_DIR} (the backend exports them)`);
  } else if (result.errors.length > 0) {
    for (const error of result.errors) console.error(`✗ ${error}`);
    process.exitCode = 1;
  } else {
    console.log(`✓ contract:check: ${result.checked.join(', ')} match the schemas`);
  }
}
