// @ts-check
// A stand-in for Cloudflare Workers Builds, so the backend's build trigger
// and build tracking run for real without reaching Cloudflare: the deploy
// hook (records every call) and the build status API (every build it was
// asked for has succeeded; the backend's CLOUDFLARE_API_URL points here).
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';

const BUILD_STATUS = /^\/client\/v4\/accounts\/[^/]+\/builds\/builds\/([0-9a-f-]{36})$/;

export async function startDeployHook() {
  /** @type {{ at: string }[]} */
  const calls = [];
  const builds = new Set();
  const server = createServer((request, response) => {
    const json = (/** @type {number} */ status, /** @type {unknown} */ body) => {
      response.writeHead(status, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(body));
    };
    if (request.method === 'POST' && request.url === '/deploy-hook') {
      calls.push({ at: new Date().toISOString() });
      const buildUuid = randomUUID();
      builds.add(buildUuid);
      json(200, { success: true, errors: [], messages: [], result: { build_uuid: buildUuid } });
      return;
    }
    const status = request.method === 'GET' ? BUILD_STATUS.exec(request.url ?? '') : null;
    if (status && builds.has(status[1])) {
      json(200, { success: true, errors: [], messages: [], result: { build_uuid: status[1], status: 'stopped', build_outcome: 'success' } });
      return;
    }
    response.writeHead(404).end();
  });
  await new Promise((/** @type {(value?: unknown) => void} */ resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : 0;
  return {
    url: `http://127.0.0.1:${port}/deploy-hook`,
    apiUrl: `http://127.0.0.1:${port}/client/v4`,
    calls,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}
