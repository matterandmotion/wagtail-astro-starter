// @ts-check
// Process, port and cleanup helpers shared by the e2e scripts.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:net';
import { setTimeout as sleep } from 'node:timers/promises';

export const stripAnsi = (/** @type {string} */ text) => text.replace(/\x1b\[[0-9;]*m/g, '');

/**
 * @typedef {{ code: number, stdout: string, stderr: string, text: string }} RunResult
 * @typedef {{
 *   cwd?: string,
 *   env?: NodeJS.ProcessEnv,
 *   input?: string,
 *   onLine?: (line: string) => void,
 *   onSpawn?: (child: import('node:child_process').ChildProcess) => void,
 * }} RunOptions
 */

/**
 * Runs a command to completion and collects its output (never rejects for a
 * non-zero exit; callers decide what a failure means).
 * @param {string} command @param {string[]} args @param {RunOptions} [options]
 * @returns {Promise<RunResult>}
 */
export function run(command, args, { cwd, env, input, onLine, onSpawn } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { cwd, env, stdio: ['pipe', 'pipe', 'pipe'] });
    onSpawn?.(child);
    let stdout = '';
    let stderr = '';
    let text = '';
    let pending = '';
    const collect = (/** @type {'out' | 'err'} */ stream) => (/** @type {Buffer} */ chunk) => {
      const value = chunk.toString();
      if (stream === 'out') stdout += value;
      else stderr += value;
      text += value;
      if (onLine) {
        pending += value;
        const lines = pending.split('\n');
        pending = lines.pop() ?? '';
        for (const line of lines) onLine(stripAnsi(line));
      }
    };
    child.stdout.on('data', collect('out'));
    child.stderr.on('data', collect('err'));
    child.on('error', reject);
    child.on('close', (code) => {
      if (onLine && pending) onLine(stripAnsi(pending));
      resolve({ code: code ?? 1, stdout, stderr, text: stripAnsi(text) });
    });
    child.stdin.end(input ?? '');
  });
}

/** A TCP port that was free a moment ago on 127.0.0.1. */
export function freePort() {
  return new Promise((/** @type {(port: number) => void} */ resolve, reject) => {
    const server = createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : 0;
      server.close(() => resolve(port));
    });
  });
}

/** Polls `url` until it answers 2xx; throws after `timeoutMs`. */
export async function waitForHttp(/** @type {string} */ url, timeoutMs = 60_000) {
  const deadline = Date.now() + timeoutMs;
  let last = '';
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2_000) });
      if (response.ok) return;
      last = `HTTP ${response.status}`;
    } catch (error) {
      last = error instanceof Error ? error.message : String(error);
    }
    await sleep(250);
  }
  throw new Error(`${url} did not come up within ${timeoutMs} ms (${last})`);
}

/**
 * Stops a child started with `detached: true` (its own process group) and
 * everything it started: SIGTERM to the group, SIGKILL after `graceMs`.
 */
export async function stopProcessGroup(/** @type {import('node:child_process').ChildProcess} */ child, graceMs = 10_000) {
  if (child.pid === undefined || child.exitCode !== null || child.signalCode !== null) return;
  const pid = child.pid;
  const exited = once(child, 'exit');
  const signal = (/** @type {NodeJS.Signals} */ name) => {
    try {
      process.kill(-pid, name);
    } catch {
      // the group is gone
    }
  };
  signal('SIGTERM');
  const timer = setTimeout(() => signal('SIGKILL'), graceMs);
  await exited;
  clearTimeout(timer);
  // Children that outlive the leader (a server's workers) go too.
  signal('SIGKILL');
}

/** Cleanup steps, run once in reverse order on exit, failure or Ctrl+C. */
const cleanups = /** @type {(() => Promise<void> | void)[]} */ ([]);
let cleaning = false;

export function onCleanup(/** @type {() => Promise<void> | void} */ step) {
  cleanups.push(step);
}

export async function cleanup() {
  if (cleaning) return;
  cleaning = true;
  for (const step of cleanups.reverse()) {
    try {
      await step();
    } catch (error) {
      console.error(`cleanup: ${error instanceof Error ? error.message : error}`);
    }
  }
}

for (const signal of /** @type {NodeJS.Signals[]} */ (['SIGINT', 'SIGTERM'])) {
  process.on(signal, () => {
    console.error(`\n${signal}: cleaning up`);
    cleanup().finally(() => process.exit(130));
  });
}
