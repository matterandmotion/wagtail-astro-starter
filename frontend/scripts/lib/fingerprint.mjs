// @ts-check
// Inputs that change the output without Astro's incremental cache noticing:
// Astro hashes page code and a list of config values, but not middleware,
// integrations, Vite plugins, environment values or the content schemas
// (a schema change can change parsed data while entry digests stay the same).
// Any change here makes the wrapper run a full build.
import { createHash } from 'node:crypto';
import { glob, readFile } from 'node:fs/promises';
import { ROOT } from './paths.mjs';

export const FINGERPRINT_FILES = [
  'astro.config.*',
  'cloudflare.config.*',
  'src/middleware.*',
  'src/middleware/**',
  'src/integrations/**',
  'src/content.config.*',
  'src/lib/cms/**',
  'scripts/build.mjs',
  'scripts/lib/**',
];

// Not CMS_URL: content is identified by its hashes, wherever it comes from.
const FINGERPRINT_ENV = ['SITE_URL', 'IMAGE_TRANSFORMS'];

const sha256 = (/** @type {string | Buffer} */ value) => createHash('sha256').update(value).digest('hex');

/**
 * @param {{ root?: string, env?: NodeJS.ProcessEnv, nodeVersion?: string }} [options]
 * @returns {Promise<import('./build-decision.mjs').Fingerprint>}
 */
export async function computeFingerprint({ root = ROOT, env = process.env, nodeVersion = process.versions.node } = {}) {
  /** @type {Record<string, string>} */
  const inputs = {};
  const files = [];
  for await (const entry of glob(FINGERPRINT_FILES, { cwd: root, withFileTypes: true })) {
    if (entry.isFile()) files.push(`${entry.parentPath}/${entry.name}`);
  }
  for (const file of files.sort()) {
    inputs[`file:${file.slice(root.length).replace(/^\/+/, '')}`] = sha256(await readFile(file));
  }
  const envNames = [...FINGERPRINT_ENV, ...Object.keys(env).filter((name) => name.startsWith('PUBLIC_'))];
  for (const name of [...new Set(envNames)].sort()) {
    // Unset and empty mean the same to the build.
    if (env[name]) inputs[`env:${name}`] = sha256(env[name]);
  }
  inputs['node:major'] = nodeVersion.split('.')[0] ?? nodeVersion;
  return inputs;
}
