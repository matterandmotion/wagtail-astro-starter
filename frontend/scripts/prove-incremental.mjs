// @ts-check
// `pnpm test:incremental`: proves incremental builds end to end, with the real
// wrapper, Astro and the Cloudflare adapter against the mock CMS:
//
//   1. a full build (the CMS asks for one)
//   2. an unchanged rebuild skips every page and fetches no entry
//   3. one changed entry: only that entry is fetched and only its page renders
//      (3b: a form page, whose new field label also reaches the Worker's form
//      registry, while the content store stays out of the Worker)
//   4. a globals change re-renders every page and fetches no entry
//   5. a CMS failure fails the build (without a retry) and leaves the
//      previous output intact
//   6. the next build after a failure is a full build
//   7. an incremental `astro build` that fails after the content synced
//      (here: a corrupted entry in Astro's cache manifest) is retried once as
//      a full build; a gate failure (7b: a corrupted cached page with a
//      broken link) is not retried, and the previous output stays
//
// It uses this project's real cache and output folders, like `pnpm build`.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { readPagesFacts } from './gates/lib/facts.mjs';
import { listSiteFiles } from './gates/lib/html.mjs';
import { startMockCms } from './mock-cms.mjs';
import { ASSETS_DIR, CACHE_DIR, ROOT, WORKER_DIR } from './lib/paths.mjs';

const mock = await startMockCms();
/** @type {NodeJS.ProcessEnv} */
const env = {
  ...process.env,
  CMS_URL: mock.url,
  CMS_BUILD_TOKEN: mock.token,
  CMS_TIMEOUT_MS: '5000',
  IMAGE_TRANSFORMS: 'on',
  PUBLIC_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
};
delete env.ASTRO_INCREMENTAL;

/** @param {string} action @param {unknown} [body] */
async function control(action, body) {
  const response = await fetch(`${mock.url}/__mock/${action}`, body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) });
  if (!response.ok) throw new Error(`mock control ${action} failed: HTTP ${response.status}`);
  return response.json();
}

/** @returns {Promise<{ endpoint: string, ids?: string[] }[]>} */
const requestLog = async () => (await control('state')).requests;

/** Runs the wrapper; returns its exit code, output lines and the entry ids it fetched. */
async function build() {
  const before = (await requestLog()).length;
  const output = await new Promise((/** @type {(result: { code: number, text: string }) => void} */ resolve) => {
    const child = spawn(process.execPath, [join(ROOT, 'scripts', 'build.mjs')], { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] });
    let text = '';
    child.stdout.on('data', (chunk) => (text += chunk));
    child.stderr.on('data', (chunk) => (text += chunk));
    child.on('close', (code) => resolve({ code: code ?? 1, text }));
  });
  const lines = output.text.replace(/\x1b\[[0-9;]*m/g, '').split('\n');
  const fetchedIds = (await requestLog())
    .slice(before)
    .filter((request) => request.endpoint === 'entries')
    .flatMap((request) => request.ids ?? []);
  return { code: output.code, lines, fetchedIds };
}

/** Rendered and skipped CMS pages, from Astro's "├─ /path/index.html (+5ms|cached|restored)" lines. */
async function pageResults(/** @type {string[]} */ lines) {
  const cmsFiles = new Set((await readPagesFacts()).entries.map((row) => `${row.path}index.html`));
  /** @type {string[]} */
  const rendered = [];
  /** @type {string[]} */
  const skipped = [];
  for (const line of lines) {
    const match = /├─ (\S+) \((cached|restored|\+[\d.]+m?s)\)/.exec(line);
    if (!match || !cmsFiles.has(match[1] ?? '')) continue;
    (match[2] === 'cached' || match[2] === 'restored' ? skipped : rendered).push(match[1] ?? '');
  }
  return { rendered, skipped, total: cmsFiles.size };
}

async function outputDigest() {
  const hash = createHash('sha256');
  for (const file of await listSiteFiles(ASSETS_DIR)) hash.update(file).update(await readFile(join(ASSETS_DIR, file)));
  return hash.digest('hex');
}

/** Whether the Worker's code (everything outside assets/) contains `text`. */
async function workerContains(/** @type {string} */ text) {
  const files = await readdir(WORKER_DIR, { recursive: true, withFileTypes: true });
  for (const file of files) {
    const path = join(file.parentPath, file.name);
    if (!file.isFile() || path.startsWith(ASSETS_DIR) || !/\.m?js$/.test(file.name)) continue;
    if ((await readFile(path, 'utf8')).includes(text)) return true;
  }
  return false;
}

const evidence = /** @type {string[]} */ ([]);
let failures = 0;
function report(/** @type {string} */ title, /** @type {{ lines: string[] }} */ result, /** @type {[string, boolean][]} */ checks) {
  const relevant = result.lines.filter((line) =>
    /\[build\] (?:full|incremental|failed|retrying|  -)|\[cms-pages\]|├─ |✓ check|✗|does not match the contract|✖|→ at|\[ERROR\]/.test(line),
  );
  evidence.push(`\n## ${title}`, ...relevant.map((line) => `  ${line}`));
  for (const [label, ok] of checks) {
    evidence.push(`  ${ok ? 'PASS' : 'FAIL'} ${label}`);
    if (!ok) failures++;
  }
}

/** The build state the wrapper recorded, or {} without one. */
const buildState = async () => JSON.parse(await readFile(join(CACHE_DIR, 'build-state.json'), 'utf8').catch(() => '{}'));

try {
  // The CMS asks for a full build with a token the last recorded build has
  // not seen (a previous run of this script ends on the same mock token).
  const recorded = (await buildState()).fullRebuildToken;
  while ((await control('full-rebuild', {})).full_rebuild_token === recorded);
  const first = await build();
  report('1. Full build', first, [
    ['exit code 0', first.code === 0],
    ['full build chosen', first.lines.some((line) => line.includes('[build] full build'))],
  ]);

  const second = await build();
  const secondPages = await pageResults(second.lines);
  report('2. Unchanged rebuild', second, [
    ['exit code 0', second.code === 0],
    ['incremental build chosen', second.lines.some((line) => line.includes('[build] incremental build'))],
    [`all ${secondPages.total} CMS pages skipped`, secondPages.skipped.length === secondPages.total && secondPages.rendered.length === 0],
    ['no entry fetched', second.fetchedIds.length === 0],
  ]);

  await control('mutate', { target: 'page:4', set: { title: 'About the studio' } });
  const third = await build();
  const thirdPages = await pageResults(third.lines);
  report('3. One entry changed (page:4, /about/)', third, [
    ['exit code 0', third.code === 0],
    ['only page:4 fetched', JSON.stringify(third.fetchedIds) === '["page:4"]'],
    ['only /about/ rendered', JSON.stringify(thirdPages.rendered) === '["/about/index.html"]'],
    [`${thirdPages.total - 1} pages skipped`, thirdPages.skipped.length === thirdPages.total - 1],
  ]);

  // A form page: its fields change the page and the Worker's form registry.
  const label = 'Tell us about your project';
  /** @type {{ data: { form: { fields: { name: string, label: string }[] } } }} */
  const formPage = JSON.parse(await readFile(join(ROOT, 'test', 'fixtures', 'entries', 'page-7.json'), 'utf8'));
  const fields = formPage.data.form.fields.map((field) => (field.name === 'message' ? { ...field, label } : field));
  await control('mutate', { target: 'page:7', set: { data: { form: { fields } } } });
  const thirdB = await build();
  const thirdBPages = await pageResults(thirdB.lines);
  const registry = await readFile(join(ROOT, 'src', 'generated', 'forms.json'), 'utf8');
  const otherTitle = 'Opening our new studio';
  report('3b. A form field changed (page:7, /contact/)', thirdB, [
    ['exit code 0', thirdB.code === 0],
    ['only page:7 fetched', JSON.stringify(thirdB.fetchedIds) === '["page:7"]'],
    ['only /contact/ rendered', JSON.stringify(thirdBPages.rendered) === '["/contact/index.html"]'],
    ['the form registry has the new label', registry.includes(label)],
    ['the Worker bundle has the new label', await workerContains(label)],
    ['the Worker bundle has no other page content', !(await workerContains(otherTitle))],
  ]);

  await control('mutate', { target: 'globals', set: { footer: { text: [{ kind: 'html', html: '<p>© Example Co, 2027</p>' }] } } });
  const fourth = await build();
  const fourthPages = await pageResults(fourth.lines);
  report('4. Globals changed (footer text)', fourth, [
    ['exit code 0', fourth.code === 0],
    ['no entry fetched', fourth.fetchedIds.length === 0],
    [`all ${fourthPages.total} CMS pages rendered`, fourthPages.rendered.length === fourthPages.total],
  ]);

  const digest = await outputDigest();
  await control('mutate', { target: 'page:7', set: { title: 'Contact us' } });
  await control('fail', { mode: 'invalid-entry', endpoint: 'entries' });
  const fifth = await build();
  report('5a. CMS sends an invalid entry during the sync', fifth, [
    ['build fails', fifth.code !== 0],
    ['not retried: a full build would fail on the same content', !fifth.lines.some((line) => line.includes('[build] retrying as a full build'))],
    ['previous output intact', (await outputDigest()) === digest],
    ['build state cleared (next build is full)', !existsSync(join(CACHE_DIR, 'build-state.json'))],
  ]);

  await control('fail', { mode: '500' });
  const fifthB = await build();
  report('5b. CMS answers HTTP 500', fifthB, [
    ['build fails', fifthB.code !== 0],
    ['previous output intact', (await outputDigest()) === digest],
  ]);

  await control('fail', { mode: null });
  const sixth = await build();
  const contact = await readFile(join(ASSETS_DIR, 'contact', 'index.html'), 'utf8');
  report('6. Recovery after the failures', sixth, [
    ['exit code 0', sixth.code === 0],
    ['full build chosen', sixth.lines.some((line) => line.includes('[build] full build'))],
    ['the change that failed to sync is now built', contact.includes('<h1 class="text-4xl font-bold tracking-tight">Contact us</h1>')],
  ]);

  // Astro reads its cache manifest to decide which pages to skip; a corrupt
  // entry there (no paths for a route) makes `astro build` itself fail.
  const cacheManifestFile = join(CACHE_DIR, 'incremental-build.json');
  const cacheManifest = JSON.parse(await readFile(cacheManifestFile, 'utf8'));
  for (const route of Object.values(cacheManifest.routes)) route.paths = null;
  await writeFile(cacheManifestFile, JSON.stringify(cacheManifest));
  const seventh = await build();
  const state = await buildState();
  report('7. Incremental astro build fails after the sync (corrupted cache)', seventh, [
    ['exit code 0', seventh.code === 0],
    ['incremental build chosen', seventh.lines.some((line) => line.includes('[build] incremental build'))],
    ['retried once as a full build after astro build failed', seventh.lines.filter((line) => /\[build\] retrying as a full build: astro build exited with/.test(line)).length === 1],
    ['recorded as a full build', state.mode === 'full'],
  ]);

  // Astro restores unchanged pages from its cache; a bad copy there fails a gate.
  const unchanged = await outputDigest();
  const cachedAbout = join(CACHE_DIR, 'dist', 'about', 'index.html');
  const broken = '<a href="/no-such-page/">stale</a>';
  await writeFile(cachedAbout, (await readFile(cachedAbout, 'utf8')).replace('</body>', `${broken}</body>`));
  const seventhB = await build();
  report('7b. A gate fails on an incremental build', seventhB, [
    ['build fails', seventhB.code !== 0],
    ['check:links failed', seventhB.lines.some((line) => line.includes('✗ check:links'))],
    ['not retried: a gate failure is not the cache', !seventhB.lines.some((line) => line.includes('[build] retrying as a full build'))],
    ['previous output intact', (await outputDigest()) === unchanged],
    ['build state cleared (next build is full)', !existsSync(join(CACHE_DIR, 'build-state.json'))],
  ]);
} finally {
  await mock.close();
}

console.log(evidence.join('\n'));
console.log(failures === 0 ? '\nIncremental build proof: all checks passed.' : `\nIncremental build proof: ${failures} check(s) failed.`);
process.exitCode = failures === 0 ? 0 : 1;
