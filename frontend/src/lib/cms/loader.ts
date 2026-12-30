// Astro content loaders for the CMS: `pages` (manifest diff), `globals` and
// `redirects` (one entry each). Each loader reads the environment lazily so
// the build token is never inlined into a bundle. The pages and globals
// loaders also write the little the Worker needs to src/generated/ (bundled
// into the Worker only): the form registry and the indexable host.
import { createHash } from 'node:crypto';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { z } from 'astro/zod';
import type { Loader, LoaderContext } from 'astro/loaders';
import { buildFormRegistry, serializeFormRegistry } from '../forms/registry.ts';
import { indexableHost } from '../seo.ts';
import { cmsOptionsFromEnv, createCmsClient, type CmsClient } from './client.ts';
import { GLOBALS_ID, REDIRECTS_ID } from './collections.ts';
import { entrySchema, type Entry } from './schemas.ts';
import { storeSingle, syncPages } from './sync.ts';

function clientFor(logger: LoaderContext['logger']): CmsClient {
  return createCmsClient({ ...cmsOptionsFromEnv(process.env), onRetry: (message) => logger.warn(message) });
}

const schemaFingerprint = createHash('sha256')
  .update(JSON.stringify(z.toJSONSchema(entrySchema, { unrepresentable: 'any' })))
  .digest('hex');

/**
 * Records what was synced in cacheDir for the post-build gates, which must
 * not infer the site status or the content from the output they check. Each
 * loader writes its record last, so the build wrapper also reads it as "this
 * loader's sync completed" (scripts/build.mjs).
 */
async function writeSyncFacts(config: LoaderContext['config'], name: string, facts: unknown): Promise<void> {
  const dir = new URL('cms-sync/', config.cacheDir);
  await mkdir(dir, { recursive: true });
  const target = fileURLToPath(new URL(`${name}.json`, dir));
  await writeFile(`${target}.tmp`, JSON.stringify(facts));
  await rename(`${target}.tmp`, target);
}

/**
 * Writes src/generated/{name}. Unchanged content is not rewritten, so
 * `astro dev` does not reload for nothing.
 */
async function writeGenerated(config: LoaderContext['config'], name: string, text: string): Promise<void> {
  const dir = new URL('generated/', config.srcDir);
  const target = fileURLToPath(new URL(name, dir));
  if ((await readFile(target, 'utf8').catch(() => null)) === text) return;
  await mkdir(dir, { recursive: true });
  await writeFile(`${target}.tmp`, text);
  await rename(`${target}.tmp`, target);
}

export function pagesLoader(): Loader {
  return {
    name: 'cms-pages',
    async load({ store, meta, logger, config }) {
      const result = await syncPages({ client: clientFor(logger), store, meta, schemaFingerprint });
      const note = result.schemaChanged ? ' (entry schema changed: refetched all)' : '';
      logger.info(
        `pages: ${result.fetched} fetched, ${result.unchanged} unchanged, ${result.deleted} deleted ` +
          `(${result.manifest.count} live)${note}`,
      );
      // From the whole store, which holds every live page after any sync, full or incremental.
      const registry = buildFormRegistry(store.values().map((entry) => entry.data as Entry));
      await writeGenerated(config, 'forms.json', serializeFormRegistry(registry));
      logger.info(`forms: ${Object.keys(registry).length} in the Worker's form registry`);
      // Last: the build wrapper reads the facts as "this loader's sync completed".
      await writeSyncFacts(config, 'pages', { entries: result.manifest.entries });
    },
  };
}

export function globalsLoader(): Loader {
  return {
    name: 'cms-globals',
    async load({ store, logger, config }) {
      const globals = await clientFor(logger).globals();
      storeSingle(store, GLOBALS_ID, globals);
      const { site, tracking } = globals;
      logger.info(`globals: ${site.status} site ${site.production_url} (hash ${globals.hash.slice(0, 12)})`);
      if (site.status === 'live' && tracking.ga4 && tracking.gtm) {
        logger.warn(
          'Both GA4 and GTM are set. If the GTM container also loads GA4, page views are counted twice; ' +
            'keep only one of them unless that is intended.',
        );
      }
      await writeGenerated(config, 'site.json', `${JSON.stringify({ indexable_host: indexableHost(globals) })}\n`);
      await writeSyncFacts(config, 'globals', {
        status: site.status,
        production_url: site.production_url,
        // check:seo fails a staging page that contains any of these.
        tracking: { ga4: tracking.ga4, gtm: tracking.gtm, meta_pixel: tracking.meta_pixel },
        // check:seo fails a staging build with a key, and finds its key file by name.
        indexnow_key: globals.seo.indexnow_key,
      });
    },
  };
}

export function redirectsLoader(): Loader {
  return {
    name: 'cms-redirects',
    async load({ store, logger, config }) {
      const redirects = await clientFor(logger).redirects();
      storeSingle(store, REDIRECTS_ID, redirects);
      logger.info(`redirects: ${redirects.items.length} (hash ${redirects.hash.slice(0, 12)})`);
      await writeSyncFacts(config, 'redirects', { items: redirects.items.length });
    },
  };
}
