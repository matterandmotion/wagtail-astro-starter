// @ts-check
// Runs a command against the mock CMS serving test/fixtures/:
//
//   node scripts/with-mock-cms.mjs [--fail <mode>] <command> [args...]
//
// `pnpm build:mock` runs the real build wrapper (all gates included) this
// way. `pnpm check` needs it too: `astro check` syncs content to generate the
// collection types, and the loaders refuse to run without a CMS.
import { spawn } from 'node:child_process';
import { FAILURE_MODES, startMockCms } from './mock-cms.mjs';

// Only a leading --fail is ours; everything after belongs to the command.
const argv = process.argv.slice(2);
const failMode = argv[0] === '--fail' ? argv[1] : undefined;
const [command, ...args] = failMode === undefined ? argv : argv.slice(2);
if (!command) {
  console.error('Usage: node scripts/with-mock-cms.mjs [--fail <mode>] <command> [args...]');
  process.exit(2);
}
const mode = /** @type {import('./mock-cms.mjs').Failure} */ (failMode ? { mode: /** @type {any} */ (failMode) } : null);
if (mode && !FAILURE_MODES.includes(mode.mode)) {
  console.error(`Unknown failure mode "${mode.mode}". Modes: ${FAILURE_MODES.join(', ')}`);
  process.exit(2);
}

const mock = await startMockCms({ failure: mode });
console.log(`[mock-cms] serving test/fixtures/ on ${mock.url}${mode ? `, failing with "${mode.mode}"` : ''}`);

// Explicit values win over frontend/.env, which the build loads without overriding.
const env = {
  ...process.env,
  CMS_URL: mock.url,
  CMS_BUILD_TOKEN: mock.token,
  // Short, so the "timeout" failure mode fails in seconds rather than minutes.
  CMS_TIMEOUT_MS: process.env.CMS_TIMEOUT_MS ?? '5000',
  IMAGE_TRANSFORMS: 'on',
  // Cloudflare's always-passing Turnstile test key.
  PUBLIC_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
};
const code = await new Promise((resolve) => {
  const child = spawn(command, args, { env, stdio: 'inherit' });
  // Keep the mock up until the command has stopped (the build restores its output).
  const forward = (/** @type {NodeJS.Signals} */ signal) => child.kill(signal);
  process.on('SIGINT', forward);
  process.on('SIGTERM', forward);
  child
    .on('error', (error) => {
      console.error(`[mock-cms] could not run ${command}: ${error.message}`);
      resolve(1);
    })
    .on('close', (exit) => resolve(exit ?? 1));
});
await mock.close();
process.exitCode = /** @type {number} */ (code);
