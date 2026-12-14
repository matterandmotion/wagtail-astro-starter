// @ts-check
// A throwaway Wagtail backend: the real project in backend/, with its
// database and media in a temporary directory (e2e/backend_settings.py).
import { spawn } from 'node:child_process';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { freePort, run, stopProcessGroup, stripAnsi, waitForHttp } from './util.mjs';

export const E2E_DIR = fileURLToPath(new URL('../', import.meta.url));
export const REPO_DIR = join(E2E_DIR, '..');
export const BACKEND_DIR = join(REPO_DIR, 'backend');
const CMS_SCRIPT = join(E2E_DIR, 'cms.py');

export const BUILD_TOKEN = 'e2e-build-token';
export const PREVIEW_TOKEN = 'e2e-preview-token';
export const SIGNING_SECRET = 'e2e-forms-signing-secret';

/**
 * @typedef {{ method: string, path: string, status: number }} RequestLine
 * @param {{
 *   workDir: string,
 *   env?: NodeJS.ProcessEnv,
 *   server?: 'runserver' | 'gunicorn',
 *   debug?: boolean,
 * }} options
 */
export async function createBackend({ workDir, env: extraEnv = {}, server = 'runserver', debug = true }) {
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  /** @type {NodeJS.ProcessEnv} */
  const env = {
    ...process.env,
    WORK_ENV: 'local',
    DJANGO_SETTINGS_MODULE: 'backend_settings',
    PYTHONPATH: [E2E_DIR, process.env.PYTHONPATH].filter(Boolean).join(':'),
    E2E_WORK_DIR: workDir,
    E2E_DEBUG: debug ? '1' : '0',
    PYTHONUNBUFFERED: '1',
    HEADLESS_BUILD_TOKEN: BUILD_TOKEN,
    HEADLESS_PREVIEW_TOKEN: PREVIEW_TOKEN,
    FORMS_SIGNING_SECRET: SIGNING_SECRET,
    ALLOWED_HOSTS: 'localhost,127.0.0.1,testserver',
    // No real Cloudflare: the hook and the build status API are a local
    // stand-in (lib/hook.mjs) when a suite passes its URLs and credentials;
    // otherwise no build is triggered and no build status is fetched.
    CLOUDFLARE_DEPLOY_HOOK_URL: '',
    CLOUDFLARE_ACCOUNT_ID: '',
    CLOUDFLARE_API_TOKEN: '',
    BUILD_DEBOUNCE_SECONDS: '0',
    ...extraEnv,
  };
  // uv warns when an unrelated virtualenv is active.
  delete env.VIRTUAL_ENV;

  /** Output lines of the server process (request log included). */
  const serverLines = /** @type {string[]} */ ([]);
  /** @type {import('node:child_process').ChildProcess | null} */
  let child = null;

  async function uv(/** @type {string[]} */ args, /** @type {import('./util.mjs').RunOptions} */ options = {}) {
    const result = await run('uv', ['run', '--quiet', ...args], { ...options, cwd: BACKEND_DIR, env });
    if (result.code !== 0) throw new Error(`uv run ${args.join(' ')} failed (exit ${result.code}):\n${result.text}`);
    return result;
  }

  const serverCommand =
    server === 'gunicorn'
      ? // As in production (ops/site/templates/systemd/web.service): one gthread worker, four threads.
        ['gunicorn', 'config.wsgi', '--bind', `127.0.0.1:${port}`, '--workers', '1', '--threads', '4', '--worker-class', 'gthread', '--access-logfile', '-']
      : ['python', 'manage.py', 'runserver', `127.0.0.1:${port}`, '--noreload'];

  return {
    url,
    env,
    serverLines,
    /** Runs `manage.py` with the backend's environment. */
    manage: (/** @type {string[]} */ args, /** @type {import('./util.mjs').RunOptions} */ options = {}) =>
      uv(['python', 'manage.py', ...args], options),
    /**
     * Runs an e2e/cms.py command; returns the JSON object it prints last.
     * @param {string[]} args
     * @returns {Promise<Record<string, any>>}
     */
    async cms(args) {
      const result = await uv(['python', CMS_SCRIPT, ...args]);
      const last = result.stdout.trim().split('\n').at(-1) ?? '';
      try {
        return JSON.parse(last);
      } catch {
        throw new Error(`cms.py ${args.join(' ')} printed no JSON result:\n${result.text}`);
      }
    },
    async start() {
      if (child) return;
      // Its own process group, so stopping it also stops what `uv run` started.
      const started = spawn('uv', ['run', '--quiet', ...serverCommand], { cwd: BACKEND_DIR, env, detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
      child = started;
      for (const stream of [started.stdout, started.stderr]) {
        let pending = '';
        stream?.on('data', (/** @type {Buffer} */ chunk) => {
          pending += chunk.toString();
          const lines = pending.split('\n');
          pending = lines.pop() ?? '';
          serverLines.push(...lines.map(stripAnsi));
        });
      }
      started.on('exit', () => {
        if (child === started) child = null;
      });
      try {
        await waitForHttp(`${url}/healthz`);
      } catch (error) {
        throw new Error(`${error instanceof Error ? error.message : error}\n${serverLines.slice(-30).join('\n')}`);
      }
    },
    async stop() {
      if (child) await stopProcessGroup(child);
      child = null;
    },
    get pid() {
      return child?.pid;
    },
    /** A position in the request log, for `requestsSince`. */
    mark: () => serverLines.length,
    /** Requests the server logged since `mark`. */
    requestsSince(/** @type {number} */ mark) {
      return serverLines.slice(mark).flatMap((line) => {
        const match = /"(GET|POST|HEAD) (\S+) HTTP\/[\d.]+" (\d{3})/.exec(line);
        return match ? [{ method: match[1] ?? '', path: match[2] ?? '', status: Number(match[3]) }] : [];
      });
    },
    /** Entry ids the server was asked for since `mark` (GET entries?ids=…). */
    fetchedIdsSince(/** @type {number} */ mark) {
      return this.requestsSince(mark)
        .filter((request) => request.path.startsWith('/api/headless/v1/entries?'))
        .flatMap((request) => new URL(request.path, url).searchParams.get('ids')?.split(',') ?? []);
    },
  };
}

/** @typedef {Awaited<ReturnType<typeof createBackend>>} Backend */

/** Migrates and seeds the demo content (seed_demo runs the tasks it queues). */
export async function setUpBackend(/** @type {Backend} */ backend) {
  await backend.manage(['migrate', '--noinput']);
  await backend.manage(['seed_demo']);
  await backend.cms(['prepare']);
}
