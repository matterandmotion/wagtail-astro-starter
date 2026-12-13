// @ts-check
// `pnpm contract:check`: validates the backend's real responses in
// ../contract/fixtures/ against the frontend's zod schemas, and checks that
// the manifest and the entries agree. Skips only when there are no fixtures.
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
  /** @type {string[]} */
  let files;
  try {
    files = (await readdir(dir)).filter((file) => file.endsWith('.json')).sort();
  } catch {
    files = [];
  }
  if (files.length === 0) return { skipped: true, errors: [], checked: [] };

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
  return { skipped: false, errors, checked: files };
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
