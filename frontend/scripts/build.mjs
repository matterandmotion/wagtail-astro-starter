// @ts-check
// `pnpm build`: the production build. Chooses a full or incremental Astro
// build, runs it, runs the gates, and only then records the build as good.
// If anything fails, the previous output is put back and the next build is
// a full one.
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
import { CACHE_DIR, OUTPUT_DIR, ROOT } from './lib/paths.mjs';

const STATE_FILE = join(CACHE_DIR, 'build-state.json');
const ASTRO_MANIFEST = join(CACHE_DIR, 'incremental-build.json');
const BACKUP_DIR = `${OUTPUT_DIR}.previous`;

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

async function main() {
  const started = Date.now();
  const dotenv = join(ROOT, '.env');
  if (existsSync(dotenv)) process.loadEnvFile(dotenv);

  // Fail-closed: without a reachable CMS there is nothing to build.
  const manifest = await createCmsClient({
    ...cmsOptionsFromEnv(process.env),
    onRetry: (message) => log(`retrying: ${message}`),
  }).manifest();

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

  const code = await astroBuild(decision.mode === 'full');
  const passed = code === 0 && (await runGates());
  if (!passed) {
    await rm(OUTPUT_DIR, { recursive: true, force: true });
    if (hadOutput) await rename(BACKUP_DIR, OUTPUT_DIR);
    const kept = hadOutput ? 'the previous output was restored' : 'there was no previous output';
    throw new Error(`${code === 0 ? 'A gate failed' : `astro build exited with ${code}`}; ${kept}. The next build will be a full build.`);
  }

  await rm(BACKUP_DIR, { recursive: true, force: true });
  await writeState(nextState({ previous: state, decision, fingerprint, fullRebuildToken: manifest.full_rebuild_token, now: new Date() }));
  log(`${decision.mode} build passed all gates in ${((Date.now() - started) / 1000).toFixed(1)} s`);
}

main().catch((error) => {
  console.error(`[build] failed: ${error instanceof Error ? error.message : error}`);
  process.exitCode = 1;
});
