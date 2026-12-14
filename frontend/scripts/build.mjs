// @ts-check
// `pnpm build`: the production build. Chooses a full or incremental Astro
// build, runs it, runs the gates, and only then records the build as good.
// An incremental `astro build` that exits with an error once the content has
// synced (a stale cache, an Astro bug) is retried once as a full build; a
// failed gate (a content problem) or a stop request is not. If the build
// fails, the previous output is put back and the next build is a full one.
//
// Workers Builds (root directory: frontend/):
//   build command:  pnpm run build
//   deploy command: npx cf deploy --prebuilt
// (`npx cf build` would run `astro build` directly and skip this wrapper.)
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { cmsOptionsFromEnv, createCmsClient } from '../src/lib/cms/client.ts';
import { runGates } from './gates/index.mjs';
import { decideBuild, nextState } from './lib/build-decision.mjs';
import { computeFingerprint } from './lib/fingerprint.mjs';
import { formsAlertWarning } from './lib/forms-alert.mjs';
import { CACHE_DIR, OUTPUT_DIR, ROOT, SYNC_FACTS_DIR } from './lib/paths.mjs';

const STATE_FILE = join(CACHE_DIR, 'build-state.json');
const ASTRO_MANIFEST = join(CACHE_DIR, 'incremental-build.json');
const BACKUP_DIR = `${OUTPUT_DIR}.previous`;
// What every CMS loader records once its content has synced (src/lib/cms/loader.ts).
const SYNC_FACTS = ['pages', 'globals', 'redirects'].map((name) => join(SYNC_FACTS_DIR, `${name}.json`));

const log = (/** @type {string} */ message) => console.log(`[build] ${message}`);

/** @returns {Promise<import('./lib/build-decision.mjs').BuildState | null>} */
async function readState() {
  try {
    return JSON.parse(await readFile(STATE_FILE, 'utf8'));
  } catch {
    return null;
  }
}

async function writeState(/** @type {unknown} */ state) {
  await mkdir(CACHE_DIR, { recursive: true });
  await writeFile(`${STATE_FILE}.tmp`, `${JSON.stringify(state, null, 2)}\n`);
  await rename(`${STATE_FILE}.tmp`, STATE_FILE);
}

/** Set once Ctrl+C or SIGTERM arrives: the build stops instead of retrying. */
let stopRequested = false;

/**
 * Runs `astro build`; resolves with how it ended: an exit code, or the
 * signal that stopped it.
 * @returns {Promise<{ code: number | null, signal: NodeJS.Signals | null }>}
 */
function astroBuild(/** @type {boolean} */ force) {
  const args = [join(ROOT, 'node_modules', 'astro', 'bin', 'astro.mjs'), 'build', ...(force ? ['--force'] : [])];
  return new Promise((resolve) => {
    const child = spawn(process.execPath, args, { cwd: ROOT, stdio: 'inherit' });
    // On Ctrl+C or SIGTERM, stop Astro but stay alive to put the previous output back.
    const forward = (/** @type {NodeJS.Signals} */ signal) => {
      stopRequested = true;
      child.kill(signal);
    };
    process.on('SIGINT', forward);
    process.on('SIGTERM', forward);
    child.on('close', (code, signal) => {
      process.off('SIGINT', forward);
      process.off('SIGTERM', forward);
      resolve({ code, signal });
    });
  });
}

/**
 * One `astro build` and, if it succeeded, the gates. The sync facts are
 * removed first, so afterwards they show whether this attempt's content
 * sync completed.
 * @returns {Promise<{ passed: boolean, failure: string, retryable: boolean }>}
 */
async function attempt(/** @type {boolean} */ force) {
  await rm(SYNC_FACTS_DIR, { recursive: true, force: true });
  const { code, signal } = await astroBuild(force);
  if (code === 0) {
    const passed = await runGates();
    return { passed, failure: passed ? '' : 'A gate failed', retryable: false };
  }
  if (signal !== null || stopRequested) {
    return { passed: false, failure: `astro build was stopped (${signal ?? 'stop requested'})`, retryable: false };
  }
  // Only a failure after the content synced can be the incremental cache;
  // without the content there was nothing to build from.
  const synced = SYNC_FACTS.every((file) => existsSync(file));
  return { passed: false, failure: `astro build exited with ${code}`, retryable: synced };
}

async function main() {
  const started = Date.now();
  const dotenv = join(ROOT, '.env');
  if (existsSync(dotenv)) process.loadEnvFile(dotenv);

  // Fail-closed: without a reachable CMS there is nothing to build.
  const cms = createCmsClient({
    ...cmsOptionsFromEnv(process.env),
    onRetry: (message) => log(`retrying: ${message}`),
  });
  const manifest = await cms.manifest();

  const { FORMS_ALERT_EMAIL } = await import('../cloudflare.config.ts');
  const alertWarning = formsAlertWarning({
    alertEmail: FORMS_ALERT_EMAIL,
    formPages: manifest.entries.filter((entry) => entry.type === 'pages.FormPage').length,
  });
  if (alertWarning) console.warn(`[build] WARNING: ${alertWarning}. Set it and push.`);

  const state = await readState();
  const fingerprint = await computeFingerprint();
  const decision = decideBuild({
    state,
    hasAstroCache: existsSync(ASTRO_MANIFEST),
    fingerprint,
    fullRebuildToken: manifest.full_rebuild_token,
    now: new Date(),
    incrementalDisabled: process.env.ASTRO_INCREMENTAL === '0',
  });
  log(`${decision.mode} build (${manifest.count} pages in the CMS)`);
  for (const reason of decision.reasons) log(`  - ${reason}`);

  // Until this build has passed every gate, nothing vouches for the cache.
  await rm(STATE_FILE, { force: true });
  await rm(BACKUP_DIR, { recursive: true, force: true });
  const hadOutput = existsSync(OUTPUT_DIR);
  if (hadOutput) await rename(OUTPUT_DIR, BACKUP_DIR);

  let mode = decision.mode;
  let result = await attempt(mode === 'full');
  // A stale incremental cache or an Astro bug can make `astro build` fail
  // after the content synced, and --force bypasses the cache. A gate failure
  // is a content problem a full build would repeat, at the cost of a second
  // build against Workers Builds' 20-minute limit.
  if (!result.passed && result.retryable && mode === 'incremental') {
    log(`retrying as a full build: ${result.failure} after the content synced`);
    await rm(OUTPUT_DIR, { recursive: true, force: true });
    mode = 'full';
    result = await attempt(true);
  }
  if (!result.passed) {
    await rm(OUTPUT_DIR, { recursive: true, force: true });
    if (hadOutput) await rename(BACKUP_DIR, OUTPUT_DIR);
    const kept = hadOutput ? 'the previous output was restored' : 'there was no previous output';
    throw new Error(`${result.failure}; ${kept}. The next build will be a full build.`);
  }

  await rm(BACKUP_DIR, { recursive: true, force: true });
  await writeState(
    nextState({ previous: state, decision: { ...decision, mode }, fingerprint, fullRebuildToken: manifest.full_rebuild_token, now: new Date() }),
  );
  log(`${mode} build passed all gates in ${((Date.now() - started) / 1000).toFixed(1)} s`);
}

main().catch((error) => {
  console.error(`[build] failed: ${error instanceof Error ? error.message : error}`);
  process.exitCode = 1;
});
