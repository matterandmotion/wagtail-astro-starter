// @ts-check
// `pnpm build`: the production build. Chooses a full or incremental Astro
// build, runs it, runs the gates, and only then records the build as good.
// An incremental build that fails once the content has synced (a stale
// cache, an Astro bug) is retried once as a full build. If that fails too,
// or the content could not be fetched, the previous output is put back and
// the next build is a full one.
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
import { checkFormsAlert } from './lib/forms-alert.mjs';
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

/** Runs `astro build`; resolves with its exit code. */
function astroBuild(/** @type {boolean} */ force) {
  const args = [join(ROOT, 'node_modules', 'astro', 'bin', 'astro.mjs'), 'build', ...(force ? ['--force'] : [])];
  return new Promise((resolve) => {
    const child = spawn(process.execPath, args, { cwd: ROOT, stdio: 'inherit' });
    // On Ctrl+C or SIGTERM, stop Astro but stay alive to put the previous output back.
    const forward = (/** @type {NodeJS.Signals} */ signal) => child.kill(signal);
    process.on('SIGINT', forward);
    process.on('SIGTERM', forward);
    child.on('close', (code) => {
      process.off('SIGINT', forward);
      process.off('SIGTERM', forward);
      resolve(code ?? 1);
    });
  });
}

/**
 * One `astro build` and the gates. The sync facts are removed first, so
 * afterwards they show whether this attempt's content sync completed.
 * @returns {Promise<{ passed: boolean, code: number, synced: boolean }>}
 */
async function attempt(/** @type {boolean} */ force) {
  await rm(SYNC_FACTS_DIR, { recursive: true, force: true });
  const code = await astroBuild(force);
  const passed = code === 0 && (await runGates());
  return { passed, code, synced: SYNC_FACTS.every((file) => existsSync(file)) };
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
  const alert = checkFormsAlert({
    alertEmail: FORMS_ALERT_EMAIL,
    status: (await cms.globals()).site.status,
    formPages: manifest.entries.filter((entry) => entry.type === 'pages.FormPage').length,
  });
  if (alert.level === 'error') throw new Error(`${alert.message}. Set it before building the live site.`);
  if (alert.level === 'warning') log(`warning: ${alert.message}; set it before going live`);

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
  // Content problems would fail a full build the same way; anything after a
  // completed sync may be the incremental cache, which --force bypasses.
  if (!result.passed && mode === 'incremental' && result.synced) {
    log('retrying as a full build: the incremental build failed after the content synced');
    await rm(OUTPUT_DIR, { recursive: true, force: true });
    mode = 'full';
    result = await attempt(true);
  }
  if (!result.passed) {
    await rm(OUTPUT_DIR, { recursive: true, force: true });
    if (hadOutput) await rename(BACKUP_DIR, OUTPUT_DIR);
    const kept = hadOutput ? 'the previous output was restored' : 'there was no previous output';
    const reason = result.code === 0 ? 'A gate failed' : `astro build exited with ${result.code}`;
    throw new Error(`${reason}; ${kept}. The next build will be a full build.`);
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
