// @ts-check
// Benchmark: the backend and the frontend build with N generated pages.
//
//   node e2e/benchmark.mjs --pages 5000      (Linux: memory is read from /proc)
//
// A throwaway backend (SQLite in a temp directory, DEBUG off, served by
// gunicorn with production's worker settings) gets the demo content plus N
// generated standard pages and articles (manage.py seed_benchmark). Then it
// measures rebuild_snapshots, the manifest and an entries batch, and four
// builds of a private frontend copy: full, unchanged, one changed page, and
// a globals change. Prints a Markdown table; E2E_KEEP=1 keeps the temp
// directory.
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { BUILD_TOKEN, createBackend } from './lib/backend.mjs';
import { prepareFrontend } from './lib/frontend.mjs';
import { largestPeak, mib, sampleTree } from './lib/proc.mjs';
import { cleanup, onCleanup } from './lib/util.mjs';

const { values } = parseArgs({ options: { pages: { type: 'string', default: '5000' }, runs: { type: 'string', default: '5' } } });
const pages = Number(values.pages);
const runs = Number(values.runs);
if (!Number.isInteger(pages) || pages < 1 || !Number.isInteger(runs) || runs < 1) {
  console.error('Usage: node e2e/benchmark.mjs [--pages 5000] [--runs 5]');
  process.exit(2);
}

const rows = /** @type {[string, string][]} */ ([]);
const record = (/** @type {string} */ what, /** @type {string} */ value) => {
  rows.push([what, value]);
  console.log(`  ${what}: ${value}`);
};
const seconds = (/** @type {number} */ ms) => `${(ms / 1000).toFixed(1)} s`;
const median = (/** @type {number[]} */ list) => [...list].sort((a, b) => a - b)[Math.floor(list.length / 2)] ?? 0;

/** Runs `task` while sampling the memory of the process it reports through `onSpawn`. */
async function measured(/** @type {(onSpawn: (child: import('node:child_process').ChildProcess) => void) => Promise<any>} */ task) {
  /** @type {ReturnType<typeof sampleTree> | null} */
  let sampler = null;
  const started = performance.now();
  const result = await task((child) => {
    if (child.pid !== undefined) sampler = sampleTree(child.pid);
  });
  const elapsed = performance.now() - started;
  const peak = /** @type {ReturnType<typeof sampleTree> | null} */ (sampler)?.stop() ?? { total: 0, largest: 0 };
  return { result, ms: elapsed, peak };
}

const workDir = await mkdtemp(join(tmpdir(), 'wagtail-astro-benchmark-'));
onCleanup(async () => {
  if (process.env.E2E_KEEP === '1') console.log(`Kept ${workDir}`);
  else await rm(workDir, { recursive: true, force: true });
});

let failed = false;
try {
  const backend = await createBackend({ workDir, server: 'gunicorn', debug: false });
  onCleanup(() => backend.stop());
  console.log(`Benchmark with ${pages} generated pages in ${workDir}`);

  const frontendReady = prepareFrontend(workDir);
  await backend.manage(['migrate', '--noinput']);
  const seeding = await measured((onSpawn) => backend.manage(['seed_benchmark', '--pages', String(pages)], { onSpawn }));
  console.log(seeding.result.stdout.trim().split('\n').at(-1));
  record('seed_benchmark (create pages, snapshots, queued tasks)', seconds(seeding.ms));

  const rebuild = await measured((onSpawn) => backend.manage(['rebuild_snapshots', '--no-build'], { onSpawn }));
  record('rebuild_snapshots (re-serialize every entry)', `${seconds(rebuild.ms)}, peak ${mib(rebuild.peak.largest)}`);

  await backend.start();
  const headers = { Authorization: `Bearer ${BUILD_TOKEN}` };
  /** @returns {Promise<{ ms: number, bytes: number, body: any }>} */
  async function timedGet(/** @type {string} */ path) {
    const started = performance.now();
    const response = await fetch(`${backend.url}/api/headless/v1/${path}`, { headers });
    const text = await response.text();
    if (!response.ok) throw new Error(`GET ${path}: HTTP ${response.status}`);
    return { ms: performance.now() - started, bytes: Buffer.byteLength(text), body: JSON.parse(text) };
  }
  const manifests = [];
  for (let i = 0; i < runs; i++) manifests.push(await timedGet('manifest'));
  const manifest = manifests[0]?.body;
  record('entries in the manifest', String(manifest.count));
  record(`manifest response (median of ${runs})`, `${median(manifests.map((m) => m.ms)).toFixed(0)} ms, ${(manifests[0]?.bytes ?? 0).toLocaleString('en')} bytes`);
  const benchIds = manifest.entries.filter((/** @type {{ path: string }} */ row) => row.path.startsWith('/bench-section-')).slice(0, 100).map((/** @type {{ id: string }} */ row) => row.id);
  const batches = [];
  for (let i = 0; i < runs; i++) batches.push(await timedGet(`entries?ids=${encodeURIComponent(benchIds.join(','))}`));
  record(`entries batch of ${benchIds.length} (median of ${runs})`, `${median(batches.map((b) => b.ms)).toFixed(0)} ms, ${(batches[0]?.bytes ?? 0).toLocaleString('en')} bytes`);

  const frontend = await frontendReady;
  const buildEnv = { CMS_URL: backend.url, CMS_BUILD_TOKEN: BUILD_TOKEN, CMS_TIMEOUT_MS: '120000', IMAGE_TRANSFORMS: 'on', PUBLIC_TURNSTILE_SITE_KEY: '1x00000000000000000000AA' };
  async function build(/** @type {string} */ label) {
    const run = await measured((onSpawn) => frontend.build(buildEnv, { onSpawn }));
    /** @type {import('./lib/frontend.mjs').BuildResult} */
    const result = run.result;
    if (result.code !== 0) {
      throw new Error(`${label} failed:\n${result.lines.slice(-40).join('\n')}`);
    }
    const sync = result.sync;
    record(
      label,
      `${seconds(run.ms)} (${result.mode}; ${sync?.fetched} fetched, ${result.rendered.length} rendered, ` +
        `${result.restored.length} restored; peak ${mib(run.peak.largest)} largest process, ${mib(run.peak.total)} all processes)`,
    );
    return result;
  }

  await build('frontend full build');
  await build('frontend incremental, no change');
  await backend.cms(['--no-tick', 'publish', '/bench-section-1/page-1/', '--intro', 'A changed introduction.']);
  await build('frontend incremental, one page changed');
  await backend.cms(['--no-tick', 'footer', '--html', '<p>© Example Co, benchmark edition</p>']);
  await build('frontend incremental, globals changed');

  if (backend.pid !== undefined) record('backend peak memory (largest process: the gunicorn worker)', mib(largestPeak(backend.pid)));
} catch (error) {
  failed = true;
  console.error(`Benchmark failed: ${error instanceof Error ? error.stack : error}`);
} finally {
  await cleanup();
}

console.log(`\n| Measure (${pages} generated pages) | Result |\n| --- | --- |`);
for (const [what, value] of rows) console.log(`| ${what} | ${value} |`);
process.exitCode = failed ? 1 : 0;
