// @ts-check
// A private copy of frontend/ to build, so the e2e builds never touch the
// developer's cache (node_modules/.astro), output (.cloudflare/) or
// src/generated/. Builds run the real wrapper (`pnpm build`) and are judged
// by its log, Astro's log and the files it writes.
import { createHash } from 'node:crypto';
import { cp, readdir, readFile, writeFile } from 'node:fs/promises';
import { join, relative } from 'node:path';
import { REPO_DIR } from './backend.mjs';
import { run } from './util.mjs';

const FRONTEND_DIR = join(REPO_DIR, 'frontend');

/** Astro, the cf CLI and Cloudflare's dev tooling report usage by default; tests send nothing. */
export const NO_TELEMETRY = { ASTRO_TELEMETRY_DISABLED: '1', CF_SEND_TELEMETRY: '0', WRANGLER_SEND_METRICS: 'false', DO_NOT_TRACK: '1' };
// Machine-local state of the checkout being copied, and local secrets.
const NOT_COPIED = ['node_modules', '.astro', '.cloudflare', '.wrangler', 'dist', 'src/generated', '.env', '.dev.vars'];

/**
 * @typedef {{
 *   code: number,
 *   text: string,
 *   lines: string[],
 *   seconds: number,
 *   mode: 'full' | 'incremental' | null,
 *   reasons: string[],
 *   sync: { fetched: number, unchanged: number, deleted: number, live: number } | null,
 *   rendered: string[],
 *   restored: string[],
 *   gates: Record<string, boolean>,
 *   failure: string | null,
 * }} BuildResult
 */

/** Copies frontend/ into `workDir` and installs its dependencies (from pnpm's store when possible). */
export async function prepareFrontend(/** @type {string} */ workDir) {
  const dir = join(workDir, 'frontend');
  await cp(FRONTEND_DIR, dir, {
    recursive: true,
    filter: (source) => {
      const path = relative(FRONTEND_DIR, source);
      return !NOT_COPIED.some((excluded) => path === excluded || path.startsWith(`${excluded}/`));
    },
  });
  let install = await run('pnpm', ['install', '--frozen-lockfile', '--offline'], { cwd: dir });
  if (install.code !== 0) install = await run('pnpm', ['install', '--frozen-lockfile'], { cwd: dir });
  if (install.code !== 0) throw new Error(`pnpm install failed in ${dir}:\n${install.text}`);
  return createFrontend(dir);
}

/** @param {string} dir a frontend directory with its dependencies installed */
export function createFrontend(dir) {
  const assetsDir = join(dir, '.cloudflare', 'output', 'v1', 'workers', 'default', 'assets');
  const cacheDir = join(dir, 'node_modules', '.astro');

  return {
    dir,
    assetsDir,
    cacheDir,
    /**
     * Runs `pnpm build` (scripts/build.mjs) with the given build variables.
     * @param {NodeJS.ProcessEnv} buildEnv
     * @param {{ onLine?: (line: string) => void, onSpawn?: (child: import('node:child_process').ChildProcess) => void }} [options]
     * @returns {Promise<BuildResult>}
     */
    async build(buildEnv, { onLine, onSpawn } = {}) {
      /** @type {NodeJS.ProcessEnv} */
      const env = { ...process.env, ...NO_TELEMETRY, ...buildEnv };
      delete env.ASTRO_INCREMENTAL;
      const started = performance.now();
      const result = await run('pnpm', ['run', 'build'], { cwd: dir, env, onLine, onSpawn });
      return { ...parseBuildLog(result.text), code: result.code, text: result.text, seconds: (performance.now() - started) / 1000 };
    },
    /** Sets FORMS_ALERT_EMAIL in the copy's cloudflare.config.ts (a live site with forms needs it). */
    async setFormsAlertEmail(/** @type {string} */ address) {
      const config = join(dir, 'cloudflare.config.ts');
      const text = await readFile(config, 'utf8');
      const pattern = /^export const FORMS_ALERT_EMAIL: string = '.*';$/m;
      if (!pattern.test(text)) throw new Error(`No FORMS_ALERT_EMAIL line to set in ${config}`);
      await writeFile(config, text.replace(pattern, `export const FORMS_ALERT_EMAIL: string = '${address}';`));
    },
    /** A built file's text, or null if it does not exist. */
    async read(/** @type {string} */ file) {
      try {
        return await readFile(join(assetsDir, file), 'utf8');
      } catch {
        return null;
      }
    },
    /** A hash of every built static file (names and contents). */
    async outputDigest() {
      const hash = createHash('sha256');
      let files;
      try {
        files = await readdir(assetsDir, { recursive: true, withFileTypes: true });
      } catch {
        return 'no output';
      }
      const paths = files.filter((file) => file.isFile()).map((file) => join(file.parentPath, file.name)).sort();
      for (const path of paths) hash.update(relative(assetsDir, path)).update('\0').update(await readFile(path));
      return hash.digest('hex');
    },
    /** What the CMS loaders recorded during the last sync (node_modules/.astro/cms-sync/). */
    async syncedPages() {
      /** @type {{ entries: { id: string, path: string, hash: string, type: string }[] }} */
      const facts = JSON.parse(await readFile(join(cacheDir, 'cms-sync', 'pages.json'), 'utf8'));
      return facts.entries;
    },
  };
}

/** @typedef {ReturnType<typeof createFrontend>} Frontend */

/** @param {string} text @returns {Omit<BuildResult, 'code' | 'text' | 'seconds'>} */
export function parseBuildLog(text) {
  const lines = text.split('\n');
  /** @type {BuildResult['mode']} */
  let mode = null;
  const reasons = [];
  /** @type {BuildResult['sync']} */
  let sync = null;
  /** @type {string[]} */
  const rendered = [];
  /** @type {string[]} */
  const restored = [];
  /** @type {Record<string, boolean>} */
  const gates = {};
  let failure = null;
  for (const line of lines) {
    const modeMatch = /\[build\] (full|incremental) build \(\d+ pages in the CMS\)/.exec(line);
    if (modeMatch) mode = /** @type {'full' | 'incremental'} */ (modeMatch[1]);
    const reason = /\[build\] {3}- (.*)$/.exec(line);
    if (reason) reasons.push(reason[1] ?? '');
    const syncMatch = /\[cms-pages\] pages: (\d+) fetched, (\d+) unchanged, (\d+) deleted \((\d+) live\)/.exec(line);
    if (syncMatch) {
      const [fetched, unchanged, deleted, live] = syncMatch.slice(1).map(Number);
      sync = { fetched: fetched ?? 0, unchanged: unchanged ?? 0, deleted: deleted ?? 0, live: live ?? 0 };
    }
    // Astro's prerender log: "├─ /about/index.html (+6ms)" or "(restored)".
    // Every CMS page is a directory index; the site-wide files are not.
    const page = /├─ (\S*\/index\.html) \((restored|cached|\+[\d.]+m?s)\)/.exec(line);
    if (page) (page[2] === 'restored' || page[2] === 'cached' ? restored : rendered).push(page[1] ?? '');
    const gate = /^([✓✗]) (check:[a-z]+)/.exec(line.trim());
    if (gate) gates[gate[2] ?? ''] = gate[1] === '✓';
    const failed = /\[build\] failed: (.*)$/.exec(line);
    if (failed) failure = failed[1] ?? '';
  }
  return { lines, mode, reasons, sync, rendered: rendered.sort(), restored: restored.sort(), gates, failure };
}
