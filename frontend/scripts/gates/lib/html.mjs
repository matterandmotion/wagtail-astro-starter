// @ts-check
// Small helpers for the post-build gates. The output they read is our own
// (Astro templates plus sanitized CMS HTML), so a tag/attribute scanner is
// enough; no HTML parser dependency is needed.
import { readdir } from 'node:fs/promises';
import { join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

/** @typedef {{ name: string, errors: string[], notes: string[] }} GateResult */

/** Every file below `dir`, as site paths ("/about/index.html"). */
export async function listSiteFiles(/** @type {string} */ dir) {
  const entries = await readdir(dir, { recursive: true, withFileTypes: true });
  return entries
    .filter((entry) => entry.isFile())
    .map((entry) => `/${relative(dir, join(entry.parentPath, entry.name)).split(sep).join('/')}`)
    .sort();
}

const ENTITIES = /** @type {Record<string, string>} */ ({ amp: '&', quot: '"', apos: "'", lt: '<', gt: '>' });

function decodeEntities(/** @type {string} */ value) {
  return value.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, code) => {
    if (code[0] !== '#') return ENTITIES[code.toLowerCase()] ?? match;
    return String.fromCodePoint(code[1] === 'x' || code[1] === 'X' ? parseInt(code.slice(2), 16) : Number(code.slice(1)));
  });
}

/** Parses the attributes of one start tag's source ("<a href=... class=...>"). */
export function parseAttributes(/** @type {string} */ tag) {
  /** @type {Record<string, string>} */
  const attributes = {};
  const body = tag.replace(/^<[^\s>/]+/, '').replace(/\/?>$/, '');
  for (const match of body.matchAll(/([^\s"'=<>`/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g)) {
    const name = /** @type {string} */ (match[1]).toLowerCase();
    attributes[name] = decodeEntities(match[2] ?? match[3] ?? match[4] ?? '');
  }
  return attributes;
}

/**
 * Start tags named `name`, with their attributes. Comments and the contents
 * of <script> and <style> are skipped, so JSON-LD or inline code that happens
 * to contain markup is never mistaken for a tag.
 */
export function findTags(/** @type {string} */ html, /** @type {string} */ name) {
  const markup = html
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/(<(script|style)\b[^>]*>)[\s\S]*?(<\/\2\s*>)/gi, '$1$3');
  const pattern = new RegExp(`<${name}\\b(?:[^>"']|"[^"]*"|'[^']*')*>`, 'gi');
  return [...markup.matchAll(pattern)].map((match) => parseAttributes(match[0]));
}

/** The text content of every <script> whose type is `type`. */
export function scriptContents(/** @type {string} */ html, /** @type {string} */ type) {
  const results = [];
  for (const match of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi)) {
    if (parseAttributes(`<script ${match[1]}>`).type === type) results.push(match[2] ?? '');
  }
  return results;
}

/** Number of <title> elements and the text of the first one. */
export function titles(/** @type {string} */ html) {
  const matches = [...html.matchAll(/<title\b[^>]*>([\s\S]*?)<\/title\s*>/gi)];
  return { count: matches.length, text: decodeEntities(matches[0]?.[1] ?? '').trim() };
}

/** Formats a gate result for the console. */
export function formatResult(/** @type {GateResult} */ result) {
  const lines = [`${result.errors.length === 0 ? '✓' : '✗'} ${result.name}`];
  for (const note of result.notes) lines.push(`    ${note}`);
  for (const error of result.errors) lines.push(`  ✗ ${error}`);
  return lines.join('\n');
}

/** Runs a gate as a CLI: prints the result and sets the exit code. */
export async function runGateCli(/** @type {() => Promise<GateResult>} */ gate) {
  try {
    const result = await gate();
    console.log(formatResult(result));
    if (result.errors.length > 0) process.exitCode = 1;
  } catch (error) {
    console.error(error instanceof Error ? error.message : error);
    process.exitCode = 1;
  }
}

/** True when this module is the script Node was started with. */
export function isMain(/** @type {string} */ moduleUrl) {
  return process.argv[1] !== undefined && fileURLToPath(moduleUrl) === resolve(process.argv[1]);
}
