// @ts-check
// A stand-in for the Cloudflare Workers Builds deploy hook, so the backend's
// build trigger runs for real without reaching Cloudflare. It answers like
// the real hook and records every call.
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';

export async function startDeployHook() {
  /** @type {{ at: string }[]} */
  const calls = [];
  const server = createServer((request, response) => {
    if (request.method === 'POST' && request.url === '/deploy-hook') {
      calls.push({ at: new Date().toISOString() });
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ success: true, errors: [], messages: [], result: { build_uuid: randomUUID() } }));
      return;
    }
    response.writeHead(404).end();
  });
  await new Promise((/** @type {(value?: unknown) => void} */ resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : 0;
  return {
    url: `http://127.0.0.1:${port}/deploy-hook`,
    calls,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}
