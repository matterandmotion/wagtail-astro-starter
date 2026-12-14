// @ts-check
// End-to-end suite: the real Wagtail backend and the real frontend build.
//
//   node e2e/run.mjs            (from the repository root; Node 24, pnpm, uv)
//
// It creates a throwaway backend (SQLite and media in a temp directory),
// seeds the demo content, serves it with `runserver`, and builds a private
// copy of frontend/ with the production wrapper (`pnpm build`) after each
// content change, checking which entries were fetched, which pages were
// rendered or restored from the incremental cache, and what was written.
// Everything it starts is stopped and its temp directory removed, also on
// failure (E2E_KEEP=1 keeps the directory for inspection).
//
// How changes reach a build: content changes mark snapshots dirty, and the
// manifest drains them before it answers, so a build always sees current
// content even if no task worker runs (scenario 3 shows this). The other
// scenarios run `manage.py tick` after each change, as the worker and the
// tick timer do in production, because Wagtail updates its reference index
// (what uses an image or a snippet) in a background task, and the deploy
// hook is called from one. The hook and the build status API are a local
// stand-in (lib/hook.mjs).
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { BUILD_TOKEN, createBackend, setUpBackend } from './lib/backend.mjs';
import { prepareFrontend } from './lib/frontend.mjs';
import { startDeployHook } from './lib/hook.mjs';
import { cleanup, onCleanup } from './lib/util.mjs';

/** @typedef {import('./lib/frontend.mjs').BuildResult} BuildResult */

const started = performance.now();
const results = /** @type {{ n: string, title: string, checks: { label: string, ok: boolean, detail: string }[], seconds: number[] }[]} */ ([]);

function scenario(/** @type {string} */ n, /** @type {string} */ title) {
  const entry = { n, title, checks: /** @type {{ label: string, ok: boolean, detail: string }[]} */ ([]), seconds: /** @type {number[]} */ ([]) };
  results.push(entry);
  console.log(`\n## ${n}. ${title}`);
  return {
    check(/** @type {string} */ label, /** @type {boolean} */ ok, /** @type {unknown} */ detail = '') {
      const text = typeof detail === 'string' ? detail : JSON.stringify(detail);
      entry.checks.push({ label, ok, detail: text });
      console.log(`  ${ok ? 'PASS' : 'FAIL'} ${label}${!ok && text ? ` (got ${text})` : ''}`);
    },
    /** Records a build's duration and prints the log lines that matter. */
    build(/** @type {BuildResult} */ build) {
      entry.seconds.push(build.seconds);
      const shown = build.lines.filter((line) =>
        /\[build\] (full|incremental|failed|retrying|WARNING|  -)|\[cms-pages\] pages|├─ \S*\/index\.html|^\s*[✓✗] check:/.test(line),
      );
      for (const line of shown) console.log(`    | ${line.replace(/^\d\d:\d\d:\d\d /, '').trim()}`);
    },
  };
}

const sameSet = (/** @type {Iterable<string>} */ actual, /** @type {Iterable<string>} */ expected) => {
  const a = [...new Set(actual)].sort();
  const b = [...new Set(expected)].sort();
  return a.length === b.length && a.every((value, i) => value === b[i]);
};
const file = (/** @type {string} */ path) => `${path}index.html`;
const allGatesPassed = (/** @type {BuildResult} */ build) =>
  ['check:links', 'check:redirects', 'check:assets', 'check:seo', 'check:bundle'].every((gate) => build.gates[gate] === true);

const workDir = await mkdtemp(join(tmpdir(), 'wagtail-astro-e2e-'));
onCleanup(async () => {
  if (process.env.E2E_KEEP === '1') console.log(`\nKept ${workDir}`);
  else await rm(workDir, { recursive: true, force: true });
});

try {
  const hook = await startDeployHook();
  onCleanup(() => hook.close());
  // Build tracking is a go-live requirement; its credentials only reach the stand-in.
  const backend = await createBackend({
    workDir,
    env: {
      CLOUDFLARE_DEPLOY_HOOK_URL: hook.url,
      CLOUDFLARE_ACCOUNT_ID: 'e2e-account',
      CLOUDFLARE_API_TOKEN: 'e2e-api-token',
      E2E_CLOUDFLARE_API_URL: hook.apiUrl,
    },
  });
  onCleanup(() => backend.stop());

  console.log(`Work directory: ${workDir}`);
  console.log('Setting up the backend (migrate, seed_demo) and the frontend copy (pnpm install)…');
  const [frontend] = await Promise.all([prepareFrontend(workDir), setUpBackend(backend)]);
  await backend.start();
  console.log(`Backend at ${backend.url}`);

  const buildEnv = {
    CMS_URL: backend.url,
    CMS_BUILD_TOKEN: BUILD_TOKEN,
    CMS_TIMEOUT_MS: '10000',
    IMAGE_TRANSFORMS: 'on',
    // Cloudflare's always-passing Turnstile test site key (nothing calls Turnstile at build time).
    PUBLIC_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
  };

  /** Builds and returns the result with the entry ids the backend served meanwhile. */
  async function build(env = buildEnv) {
    const mark = backend.mark();
    const result = await frontend.build(env);
    return { ...result, fetchedIds: backend.fetchedIdsSince(mark) };
  }
  /** path → entry id, from the last successful sync. */
  async function ids() {
    return new Map((await frontend.syncedPages()).map((row) => [row.path, row.id]));
  }
  const hookCalls = () => hook.calls.length;

  // ---- 1 ----------------------------------------------------------------------
  {
    const s = scenario('1', 'First build');
    const result = await build();
    s.build(result);
    const pages = await frontend.syncedPages();
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('full build chosen', result.mode === 'full', result.mode);
    s.check(`all ${pages.length} entries fetched`, result.sync?.fetched === pages.length && sameSet(result.fetchedIds, pages.map((row) => row.id)), result.fetchedIds);
    s.check('every page rendered', sameSet(result.rendered, pages.map((row) => file(row.path))), result.rendered);
    s.check('all gates passed', allGatesPassed(result), result.gates);
  }
  const pageIds = await ids();
  const id = (/** @type {string} */ path) => {
    const value = pageIds.get(path);
    if (!value) throw new Error(`No entry at ${path} in the first build`);
    return value;
  };
  const demoPages = ['/', '/about/', '/contact/', '/journal/', '/journal/new-studio/', '/journal/natural-light/'];

  // ---- 2 ----------------------------------------------------------------------
  {
    const s = scenario('2', 'Unchanged rebuild');
    const result = await build();
    s.build(result);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('incremental build chosen', result.mode === 'incremental', result.mode);
    s.check('no entry fetched', result.sync?.fetched === 0 && result.fetchedIds.length === 0, result.fetchedIds);
    s.check('every page restored, none rendered', result.rendered.length === 0 && sameSet(result.restored, demoPages.map(file)), result.rendered);
    s.check('all gates passed', allGatesPassed(result), result.gates);
  }

  // ---- 3 ----------------------------------------------------------------------
  {
    const s = scenario('3', 'Edit and publish one standard page (no task worker)');
    await backend.cms(['--no-tick', 'publish', '/about/', '--title', 'About the studio']);
    const result = await build();
    s.build(result);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('only /about/ fetched', sameSet(result.fetchedIds, [id('/about/')]) && result.sync?.fetched === 1, result.fetchedIds);
    s.check('only /about/ rendered', sameSet(result.rendered, [file('/about/')]), result.rendered);
    s.check('the new title is built', (await frontend.read(file('/about/')))?.includes('About the studio') === true);
    const before = hookCalls();
    await backend.manage(['tick']);
    s.check('the deployment the manifest scheduled is triggered by the next tick (1 deploy hook call)', hookCalls() - before === 1, hookCalls() - before);
  }

  // ---- 4 ----------------------------------------------------------------------
  {
    const s = scenario('4', 'Save a draft without publishing');
    const before = hookCalls();
    await backend.cms(['draft', '/contact/', '--title', 'Contact (draft)']);
    s.check('no deploy hook call', hookCalls() === before, hookCalls() - before);
    const result = await build();
    s.build(result);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('no entry fetched', result.sync?.fetched === 0 && result.fetchedIds.length === 0, result.fetchedIds);
    s.check('nothing rendered', result.rendered.length === 0, result.rendered);
    s.check('the draft is not built', (await frontend.read(file('/contact/')))?.includes('Contact (draft)') === false);
  }

  // ---- 5 ----------------------------------------------------------------------
  {
    const s = scenario('5', 'Edit the footer settings');
    const before = hookCalls();
    await backend.cms(['footer', '--html', '<p>© Example Co, since 2027</p>']);
    s.check('one deploy hook call', hookCalls() - before === 1, hookCalls() - before);
    const result = await build();
    s.build(result);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('no entry fetched', result.sync?.fetched === 0 && result.fetchedIds.length === 0, result.fetchedIds);
    s.check('every page rendered', sameSet(result.rendered, demoPages.map(file)) && result.restored.length === 0, result.restored);
    s.check('the new footer is on the pages', (await frontend.read(file('/journal/')))?.includes('since 2027') === true);
  }

  // ---- 6 ----------------------------------------------------------------------
  {
    const s = scenario('6', 'Edit the Person snippet used by the articles');
    await backend.cms(['person', 'Nadia Rahman', '--rename', 'Nadia Rahman-Chowdhury']);
    const result = await build();
    s.build(result);
    const expected = ['/journal/', '/journal/new-studio/', '/journal/natural-light/'];
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('the two articles and the journal index fetched', sameSet(result.fetchedIds, expected.map(id)), result.fetchedIds);
    s.check('only those pages rendered', sameSet(result.rendered, expected.map(file)), result.rendered);
    for (const path of expected) {
      s.check(`${path} shows the new name`, (await frontend.read(file(path)))?.includes('Nadia Rahman-Chowdhury') === true);
    }
  }

  // ---- 7 ----------------------------------------------------------------------
  {
    const s = scenario('7', "Change an image's focal point (the Studio image)");
    await backend.cms(['focal-point', 'Studio', '800', '500', '400', '300']);
    const result = await build();
    s.build(result);
    // Home (hero), About (gallery) and the new-studio article (main image) use
    // it; the journal index lists that article with its image.
    const expected = ['/', '/about/', '/journal/', '/journal/new-studio/'];
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('exactly the pages using the image fetched', sameSet(result.fetchedIds, expected.map(id)), result.fetchedIds);
    s.check('exactly those pages rendered', sameSet(result.rendered, expected.map(file)), result.rendered);
  }

  // ---- 8 ----------------------------------------------------------------------
  {
    const s = scenario('8', 'Unpublish an article');
    await backend.cms(['unpublish', '/journal/natural-light/']);
    const result = await build();
    s.build(result);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('1 entry deleted, only the journal index fetched', result.sync?.deleted === 1 && sameSet(result.fetchedIds, [id('/journal/')]), { sync: result.sync, fetched: result.fetchedIds });
    s.check('only the journal index rendered', sameSet(result.rendered, [file('/journal/')]), result.rendered);
    s.check('the article is gone from the output', (await frontend.read(file('/journal/natural-light/'))) === null);
    s.check('the article is gone from the sitemap', (await frontend.read('sitemap-1.xml'))?.includes('natural-light') === false);
    s.check('the article is gone from llms.txt', (await frontend.read('llms.txt'))?.includes('natural-light') === false);
    s.check('the article is gone from the journal index', (await frontend.read(file('/journal/')))?.includes('Notes on natural light') === false);
  }

  // ---- 9 ----------------------------------------------------------------------
  {
    const s = scenario('9a', 'Add a section with a child page, linked from the home page');
    await backend.cms(['add-section', '--title', 'Services', '--slug', 'services', '--child-title', 'Interiors', '--child-slug', 'interiors']);
    const result = await build();
    s.build(result);
    const expected = ['/', '/services/', '/services/interiors/'];
    const added = await ids();
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('the two new pages and the home page fetched', sameSet(result.fetchedIds, expected.map((path) => added.get(path) ?? path)), result.fetchedIds);
    s.check('only those pages rendered', sameSet(result.rendered, expected.map(file)), result.rendered);
  }
  {
    const s = scenario('9', 'Change a page slug (/services/ → /what-we-do/)');
    const before = await ids();
    await backend.cms(['rename', '/services/', 'what-we-do']);
    const result = await build();
    s.build(result);
    const redirects = (await frontend.read('_redirects')) ?? '';
    const home = (await frontend.read(file('/'))) ?? '';
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('the page, its child and the page linking to it fetched', sameSet(result.fetchedIds, ['/', '/services/', '/services/interiors/'].map((path) => before.get(path) ?? path)), result.fetchedIds);
    s.check('new paths built, the linking page re-rendered, nothing else', sameSet(result.rendered, ['/', '/what-we-do/', '/what-we-do/interiors/'].map(file)), result.rendered);
    s.check('old paths gone', (await frontend.read(file('/services/'))) === null && (await frontend.read(file('/services/interiors/'))) === null);
    s.check('redirects for the page and its child in _redirects', redirects.includes('/services/ /what-we-do/ 301') && redirects.includes('/services/interiors/ /what-we-do/interiors/ 301'), redirects);
    s.check('the home page links to the new path', home.includes('href="/what-we-do/"') && !home.includes('href="/services/"'));
  }

  // ---- 10 ---------------------------------------------------------------------
  {
    const s = scenario('10', 'Add a redirect');
    const before = (await frontend.read('_redirects')) ?? '';
    await backend.cms(['redirect', '/team', '/about/']);
    const result = await build();
    s.build(result);
    const after = (await frontend.read('_redirects')) ?? '';
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('_redirects gains the redirect', !before.includes('/team/ /about/ 301') && after.includes('/team/ /about/ 301'), after);
    s.check('no entry fetched, no page rendered', result.fetchedIds.length === 0 && result.rendered.length === 0, { fetched: result.fetchedIds, rendered: result.rendered });
  }
  {
    // Cloudflare applies _redirects before serving a file; Wagtail redirects
    // only when no page answers. The page must win here too.
    const s = scenario('10b', 'Add a redirect from a live page (/about/ → /journal/)');
    await backend.cms(['redirect', '/about', '/journal/']);
    const result = await build();
    s.build(result);
    const redirects = (await frontend.read('_redirects')) ?? '';
    const { skipped } = await backend.cms(['skipped-redirects']);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('the redirect is left out of _redirects', !/^\/about\/ /m.test(redirects), redirects);
    s.check('the page is still built', (await frontend.read(file('/about/'))) !== null);
    s.check('check:redirects passed', result.gates['check:redirects'] === true, result.gates);
    s.check(
      'the admin lists it with the reason',
      skipped.some((/** @type {{ old_path: string, reason: string }} */ row) => row.old_path === '/about' && row.reason.includes('a page always wins')),
      skipped,
    );
  }

  {
    // The same rule for files: the website's own robots.txt wins, while an old
    // /index.html address is free (Cloudflare serves the home page at /).
    const s = scenario('10c', 'Add redirects from /robots.txt and /index.html');
    await backend.cms(['redirect', '/robots.txt', '/journal/']);
    await backend.cms(['redirect', '/index.html', '/']);
    const result = await build();
    s.build(result);
    const redirects = (await frontend.read('_redirects')) ?? '';
    const { skipped } = await backend.cms(['skipped-redirects']);
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('/index.html is redirected', redirects.includes('/index.html / 301'), redirects);
    s.check('/robots.txt is left out of _redirects', !/^\/robots\.txt /m.test(redirects), redirects);
    s.check('check:redirects passed', result.gates['check:redirects'] === true, result.gates);
    s.check(
      'the admin lists /robots.txt with the reason',
      skipped.some((/** @type {{ old_path: string, reason: string }} */ row) => row.old_path === '/robots.txt' && row.reason.includes('The website itself uses this address')),
      skipped,
    );
  }

  // ---- 11 ---------------------------------------------------------------------
  {
    const s = scenario('11', 'Backend stopped');
    const digest = await frontend.outputDigest();
    await backend.stop();
    const failed = await build();
    s.build(failed);
    s.check('build fails', failed.code !== 0, failed.code);
    s.check('the error names the unreachable CMS', /CMS GET manifest network error/.test(failed.failure ?? ''), failed.failure);
    s.check('previous output intact', (await frontend.outputDigest()) === digest);
    await backend.start();
    const recovered = await build();
    s.build(recovered);
    s.check('next build after restart succeeds', recovered.code === 0, recovered.failure);
    s.check('and fetches and renders nothing (the cache was kept)', recovered.fetchedIds.length === 0 && recovered.rendered.length === 0, recovered.rendered);
  }

  // ---- 12 ---------------------------------------------------------------------
  {
    const s = scenario('12', 'Go live through the SEO package (go-live checklist)');
    const before = hookCalls();
    const live = await backend.cms(['go-live']);
    s.check('going live requests an immediate build (1 deploy hook call)', hookCalls() - before === 1, hookCalls() - before);
    const result = await build();
    s.build(result);
    s.check(
      'a site with a form and no FORMS_ALERT_EMAIL builds, with a warning',
      result.lines.some((line) => /\[build\] WARNING: .*FORMS_ALERT_EMAIL in cloudflare\.config\.ts is empty/.test(line)),
      result.lines.filter((line) => line.includes('WARNING')),
    );
    const robots = (await frontend.read('robots.txt')) ?? '';
    const headers = (await frontend.read('_headers')) ?? '';
    const pages = await frontend.syncedPages();
    const noindexPages = [];
    for (const row of pages) {
      const html = (await frontend.read(file(row.path))) ?? '';
      if (/<meta name="robots" content="[^"]*noindex/.test(html)) noindexPages.push(row.path);
    }
    s.check('exit code 0', result.code === 0, result.failure);
    s.check('full build because the rebuild token changed', result.mode === 'full' && result.reasons.some((reason) => reason.includes('full_rebuild_token')), result.reasons);
    s.check('every page rendered', sameSet(result.rendered, pages.map((row) => file(row.path))), result.rendered);
    s.check('robots.txt gains the Sitemap line', robots.includes('Sitemap: https://www.example.com/sitemap.xml'), robots);
    s.check('robots.txt gains the Content-Signal line', /^Content-Signal: search=yes, ai-input=yes, ai-train=no$/m.test(robots), robots);
    s.check('no page is noindex any more', noindexPages.length === 0, noindexPages);
    s.check('X-Robots-Tag is lifted on the production host only', headers.includes('https://www.example.com/*\n  ! X-Robots-Tag'), headers);
    const key = String(live.indexnow_key ?? '');
    s.check('the IndexNow key file appears', key !== '' && (await frontend.read(`${key}.txt`)) === key, key);
    s.check('check:seo passes for a live site', result.gates['check:seo'] === true && result.lines.some((line) => /site status live, [1-9]\d* indexable/.test(line)));
    s.check('all gates passed', allGatesPassed(result), result.gates);
  }

  // ---- 13 ---------------------------------------------------------------------
  {
    const s = scenario('13', 'Wrong build token');
    const digest = await frontend.outputDigest();
    const result = await build({ ...buildEnv, CMS_BUILD_TOKEN: 'not-the-token' });
    s.build(result);
    s.check('build fails', result.code !== 0, result.code);
    s.check('with a clear 401 message', /CMS GET manifest failed: HTTP 401 \(unauthorized: /.test(result.failure ?? ''), result.failure);
    s.check('without retrying', !result.lines.some((line) => line.includes('retrying')));
    s.check('previous output intact', (await frontend.outputDigest()) === digest);
  }
} catch (error) {
  console.error(`\nThe e2e suite stopped: ${error instanceof Error ? error.stack : error}`);
  results.push({ n: '!', title: 'suite aborted', checks: [{ label: String(error), ok: false, detail: '' }], seconds: [] });
} finally {
  await cleanup();
}

const failed = results.filter((entry) => entry.checks.some((check) => !check.ok));
console.log('\n| # | Scenario | Builds (s) | Result |\n| --- | --- | --- | --- |');
for (const entry of results) {
  const ok = entry.checks.every((check) => check.ok);
  const seconds = entry.seconds.map((value) => value.toFixed(1)).join(', ') || '–';
  console.log(`| ${entry.n} | ${entry.title} | ${seconds} | ${ok ? 'pass' : `FAIL (${entry.checks.filter((check) => !check.ok).length})`} |`);
}
console.log(`\n${failed.length === 0 ? 'All scenarios passed' : `${failed.length} scenario(s) failed`} in ${((performance.now() - started) / 1000).toFixed(0)} s.`);
process.exitCode = failed.length === 0 ? 0 : 1;
