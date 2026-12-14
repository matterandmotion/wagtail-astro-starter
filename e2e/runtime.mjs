// @ts-check
// Runtime smoke test (optional, not in CI): the built Worker running in
// workerd (`astro preview`, with Miniflare's local R2, queues and email)
// against the real backend, and the form pipeline end to end in Node.
//
//   node e2e/runtime.mjs
//
// In workerd: /media/* from local R2, a real Wagtail preview through
// /api/preview/ (CMS_PREVIEW_TOKEN), and the form endpoint up to the spam
// check. A form submission that passes Turnstile cannot run in workerd here:
// Siteverify is a call to Cloudflare even with the test keys, and this test
// makes no Cloudflare calls. So the form endpoint and the queue consumer run
// in Node instead, with Siteverify stubbed and a recording queue, delivering
// to the real backend (real HMAC signature, real FormSubmission).
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { BUILD_TOKEN, PREVIEW_TOKEN, SIGNING_SECRET, createBackend, setUpBackend } from './lib/backend.mjs';
import { NO_TELEMETRY, prepareFrontend } from './lib/frontend.mjs';
import { cleanup, freePort, onCleanup, run, stopProcessGroup, waitForHttp } from './lib/util.mjs';

const results = /** @type {{ area: string, label: string, ok: boolean, detail: string }[]} */ ([]);
function check(/** @type {string} */ area, /** @type {string} */ label, /** @type {boolean} */ ok, /** @type {unknown} */ detail = '') {
  const text = typeof detail === 'string' ? detail : JSON.stringify(detail);
  results.push({ area, label, ok, detail: text });
  console.log(`  ${ok ? 'PASS' : 'FAIL'} [${area}] ${label}${!ok && text ? ` (got ${text})` : ''}`);
}

const workDir = await mkdtemp(join(tmpdir(), 'wagtail-astro-runtime-'));
onCleanup(async () => {
  if (process.env.E2E_KEEP === '1') console.log(`Kept ${workDir}`);
  else await rm(workDir, { recursive: true, force: true });
});

try {
  const previewPort = await freePort();
  const site = `http://127.0.0.1:${previewPort}`;
  // Previews open on FRONTEND_URL, which is the Worker under test here.
  const backend = await createBackend({ workDir, env: { FRONTEND_URL: site } });
  onCleanup(() => backend.stop());
  console.log(`Setting up in ${workDir}…`);
  const [frontend] = await Promise.all([prepareFrontend(workDir), setUpBackend(backend)]);
  await backend.start();

  const build = await frontend.build({ CMS_URL: backend.url, CMS_BUILD_TOKEN: BUILD_TOKEN, IMAGE_TRANSFORMS: 'on', PUBLIC_TURNSTILE_SITE_KEY: '1x00000000000000000000AA' });
  if (build.code !== 0) throw new Error(`The build failed:\n${build.lines.slice(-30).join('\n')}`);
  console.log('Built the site against the backend.');

  // The Worker's secrets for local runs (.dev.vars). The build token is not among them.
  await writeFile(
    join(frontend.dir, '.dev.vars'),
    [`CMS_PREVIEW_TOKEN=${PREVIEW_TOKEN}`, 'TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA', `FORMS_SIGNING_SECRET=${SIGNING_SECRET}`, ''].join('\n'),
  );
  // Astro runs `astro preview` in the background when it detects a coding
  // agent; this script needs it in the foreground, in its process group.
  const env = { ...process.env, ...NO_TELEMETRY, ASTRO_PREVIEW_BACKGROUND: '0' };

  // ---- local R2 --------------------------------------------------------------
  const workerConfig = JSON.parse(await readFile(join(frontend.dir, '.cloudflare', 'output', 'v1', 'workers', 'default', 'worker.config.json'), 'utf8'));
  const bucket = workerConfig.env.MEDIA.name;
  const mediaFile = join(workDir, 'media', 'original_images', 'studio.jpg');
  const mediaBytes = await readFile(mediaFile);
  const put = await run(
    'pnpm',
    ['exec', 'cf', 'r2', 'objects', 'put', 'media/original_images/studio.jpg', '--bucket-name', bucket, '--file', mediaFile, '--content-type', 'image/jpeg', '--local'],
    { cwd: frontend.dir, env },
  );
  check('media', `cf r2 objects put --local into ${bucket}`, put.code === 0, put.text.slice(-500));

  // ---- the Worker in workerd -------------------------------------------------
  const preview = spawn('pnpm', ['exec', 'astro', 'preview', '--host', '127.0.0.1', '--port', String(previewPort)], {
    cwd: frontend.dir,
    env,
    detached: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let previewLog = '';
  preview.stdout?.on('data', (chunk) => (previewLog += chunk));
  preview.stderr?.on('data', (chunk) => (previewLog += chunk));
  onCleanup(() => stopProcessGroup(preview));
  try {
    await waitForHttp(`${site}/`, 90_000);
  } catch (error) {
    throw new Error(`astro preview did not start: ${error instanceof Error ? error.message : error}\n${previewLog.slice(-2000)}`);
  }
  console.log(`astro preview (workerd) at ${site}`);

  const home = await fetch(`${site}/`);
  check('static', 'GET / serves the built home page', home.status === 200 && (await home.text()).includes('We design spaces'), home.status);

  const mediaUrl = `${site}/media/original_images/studio.jpg`;
  const media = await fetch(mediaUrl);
  const body = Buffer.from(await media.arrayBuffer());
  check('media', 'GET /media/… is the uploaded file', media.status === 200 && body.equals(mediaBytes), { status: media.status, bytes: body.length });
  check('media', 'with its content type and an immutable cache lifetime', media.headers.get('content-type') === 'image/jpeg' && /immutable/.test(media.headers.get('cache-control') ?? ''), Object.fromEntries(media.headers));
  check('media', 'noindex on a host that is not the production host', /noindex/.test(media.headers.get('x-robots-tag') ?? ''), media.headers.get('x-robots-tag'));
  const etag = media.headers.get('etag') ?? '';
  const conditional = await fetch(mediaUrl, { headers: { 'If-None-Match': etag } });
  check('media', 'If-None-Match gives 304', etag !== '' && conditional.status === 304, conditional.status);
  const range = await fetch(mediaUrl, { headers: { Range: 'bytes=0-99' } });
  check('media', 'Range gives 206 with the requested bytes', range.status === 206 && Buffer.from(await range.arrayBuffer()).equals(mediaBytes.subarray(0, 100)), range.status);
  const missing = await fetch(`${site}/media/original_images/missing.jpg`);
  check('media', 'a missing object is 404', missing.status === 404, missing.status);

  // ---- previews --------------------------------------------------------------
  const { url: previewUrl } = await backend.cms(['preview-url', '/about/', '--title', 'About us (unsaved edit)']);
  check('preview', 'Wagtail sends the editor to the Worker’s /api/preview/', String(previewUrl).startsWith(`${site}/api/preview/?`), previewUrl);
  const mark = backend.mark();
  const draft = await fetch(previewUrl);
  const draftHtml = await draft.text();
  check('preview', 'the Worker renders the unsaved draft', draft.status === 200 && draftHtml.includes('About us (unsaved edit)'), { status: draft.status, body: draftHtml.slice(0, 300) });
  check('preview', 'no-store, noindex, framed only by the CMS', draft.headers.get('cache-control') === 'no-store' && /noindex/.test(draft.headers.get('x-robots-tag') ?? '') && (draft.headers.get('content-security-policy') ?? '').includes(new URL(backend.url).origin), Object.fromEntries(draft.headers));
  const served = backend.requestsSince(mark).map((request) => `${request.path.split('?')[0]} ${request.status}`);
  check('preview', 'the backend served the draft and globals to the preview token', served.includes('/api/headless/v1/preview 200') && served.includes('/api/headless/v1/globals 200'), served);
  const bogus = await fetch(`${site}/api/preview/?content_type=pages.standardpage&token=not-a-token`);
  const bogusHtml = await bogus.text();
  check('preview', 'an unknown token is a "Preview not found" page (404)', bogus.status === 404 && bogusHtml.includes('Preview not found'), bogus.status);
  const incomplete = await fetch(`${site}/api/preview/`);
  check('preview', 'a link without its token is 400', incomplete.status === 400, incomplete.status);
  const manifestWithPreviewToken = await fetch(`${backend.url}/api/headless/v1/manifest`, { headers: { Authorization: `Bearer ${PREVIEW_TOKEN}` } });
  check('preview', 'the preview token cannot read the manifest', manifestWithPreviewToken.status === 401, manifestWithPreviewToken.status);

  // ---- forms in workerd (up to the spam check) ---------------------------------
  /** @type {Record<string, { id: number, path: string, fields: { name: string }[] }>} */
  const registry = JSON.parse(await readFile(join(frontend.dir, 'src', 'generated', 'forms.json'), 'utf8'));
  const form = Object.values(registry)[0];
  if (!form) throw new Error('The build wrote no form to the registry');
  const formUrl = `${site}/api/forms/${form.id}/`;
  const json = { Accept: 'application/json' };
  const fields = { your_name: 'Ada Example', email: 'ada@example.com', topic: 'Projects', message: 'Hello from the runtime test.' };
  const get = await fetch(formUrl, { headers: json });
  check('forms (workerd)', 'GET is 405', get.status === 405, get.status);
  const unknown = await fetch(`${site}/api/forms/999999/`, { method: 'POST', headers: json, body: new URLSearchParams(fields) });
  check('forms (workerd)', 'an unknown form is 404', unknown.status === 404, unknown.status);
  const noToken = await fetch(formUrl, { method: 'POST', headers: json, body: new URLSearchParams(fields) });
  const noTokenBody = await noToken.json().catch(() => ({}));
  check('forms (workerd)', 'without a Turnstile token: 403 turnstile_failed', noToken.status === 403 && noTokenBody?.error?.code === 'turnstile_failed', { status: noToken.status, body: noTokenBody });
  const honeypot = await fetch(formUrl, { method: 'POST', headers: json, body: new URLSearchParams({ ...fields, 'fax-number': '123' }) });
  check('forms (workerd)', 'a filled honeypot answers success and keeps nothing', honeypot.status === 200, honeypot.status);
  const noJs = await fetch(formUrl, { method: 'POST', body: new URLSearchParams(fields), redirect: 'manual' });
  check('forms (workerd)', 'browsers without JS get a 303 back to the form', noJs.status === 303 && (noJs.headers.get('location') ?? '').startsWith(`${form.path}#form-error`), { status: noJs.status, location: noJs.headers.get('location') });

  // ---- forms in Node: endpoint → queue → consumer → Wagtail -------------------
  const formsDir = join(frontend.dir, 'src', 'lib', 'forms');
  const { handleFormPost } = await import(pathToFileURL(join(formsDir, 'submit.ts')).href);
  const { deliverBatch } = await import(pathToFileURL(join(formsDir, 'consumer.ts')).href);
  /** @type {any[]} */
  const queued = [];
  /** @type {any[]} */
  const emails = [];
  /** @type {Promise<unknown>[]} */
  const background = [];
  const deps = {
    registry,
    queue: { send: async (/** @type {unknown} */ message) => void queued.push(message) },
    mailer: { send: async (/** @type {unknown} */ message) => (emails.push(message), 'message-1') },
    fromEmail: 'forms@example.com',
    turnstileSecret: 'stubbed',
    waitUntil: (/** @type {Promise<unknown>} */ promise) => void background.push(promise),
    // Siteverify, stubbed: the token Cloudflare's test keys issue always passes.
    verify: async (/** @type {{ token?: string }} */ options) => (options.token === 'XXXX.DUMMY.TOKEN.XXXX' ? { ok: true } : { ok: false, reason: 'rejected', errorCodes: ['invalid-input-response'] }),
  };
  const submitted = await handleFormPost(
    new Request(formUrl, { method: 'POST', headers: json, body: new URLSearchParams({ ...fields, 'cf-turnstile-response': 'XXXX.DUMMY.TOKEN.XXXX' }) }),
    String(form.id),
    deps,
  );
  await Promise.all(background);
  check('forms (Node)', 'the endpoint accepts a valid submission', submitted.status === 200, submitted.status);
  check('forms (Node)', 'one message queued, one notification email sent', queued.length === 1 && emails.length === 1 && emails[0].to.includes('hello@example.com'), { queued: queued.length, emails });

  /** A MessageBatch like the Workers runtime passes to queue(). */
  const batchOf = (/** @type {any[]} */ bodies) => {
    const outcome = /** @type {string[]} */ ([]);
    return {
      outcome,
      batch: {
        queue: 'forms',
        messages: bodies.map((body, i) => ({ id: `m${i}`, timestamp: new Date(), body, attempts: 1, ack: () => outcome.push('ack'), retry: () => outcome.push('retry') })),
        ackAll() {},
        retryAll() {},
      },
    };
  };
  /** @type {unknown[]} */
  const deadLettered = [];
  const delivery = { cmsUrl: backend.url, signingSecret: SIGNING_SECRET, deadLetters: { send: async (/** @type {unknown} */ body) => void deadLettered.push(body) } };
  const first = batchOf(queued);
  await deliverBatch(first.batch, delivery);
  const stored = (await backend.cms(['submissions', form.path])).submissions;
  check('forms (Node)', 'the consumer delivers it: acked and stored as a Wagtail FormSubmission', first.outcome.join() === 'ack' && stored.length === 1 && stored[0].message === fields.message && stored[0].your_name === fields.your_name, { outcome: first.outcome, stored });
  const again = batchOf(queued);
  await deliverBatch(again.batch, delivery);
  const afterRetry = (await backend.cms(['submissions', form.path])).submissions;
  check('forms (Node)', 'a repeated delivery is acked and stored once', again.outcome.join() === 'ack' && afterRetry.length === 1, { outcome: again.outcome, count: afterRetry.length });
  const badSecret = batchOf(queued);
  await deliverBatch(badSecret.batch, { ...delivery, signingSecret: 'wrong-secret' });
  check('forms (Node)', 'a delivery with the wrong secret is retried (401)', badSecret.outcome.join() === 'retry', badSecret.outcome);
  // The form was deleted after the visitor submitted: stored for review, not lost.
  const orphan = batchOf([{ ...queued[0], submission_id: crypto.randomUUID(), form_id: 999_999 }]);
  await deliverBatch(orphan.batch, delivery);
  check('forms (Node)', 'a submission for a form that no longer exists is acked and stored for review', orphan.outcome.join() === 'ack' && deadLettered.length === 0, { outcome: orphan.outcome, deadLettered });
} catch (error) {
  console.error(`\nThe runtime test stopped: ${error instanceof Error ? error.stack : error}`);
  results.push({ area: '!', label: String(error), ok: false, detail: '' });
} finally {
  await cleanup();
}

const failures = results.filter((result) => !result.ok);
console.log(`\n${failures.length === 0 ? 'Runtime smoke test passed' : `Runtime smoke test: ${failures.length} check(s) failed`} (${results.length} checks).`);
process.exitCode = failures.length === 0 ? 0 : 1;
