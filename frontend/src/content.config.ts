// Content comes only from the CMS. Collections are filled by the loaders in
// src/lib/cms/loader.ts; a loader that cannot fetch or validate fails the build.
import { defineCollection } from 'astro:content';
import { globalsLoader, pagesLoader, redirectsLoader } from './lib/cms/loader.ts';
import { entrySchema, globalsSchema, redirectsSchema } from './lib/cms/schemas.ts';

export const collections = {
  pages: defineCollection({ loader: pagesLoader(), schema: entrySchema }),
  globals: defineCollection({ loader: globalsLoader(), schema: globalsSchema }),
  redirects: defineCollection({ loader: redirectsLoader(), schema: redirectsSchema }),
};
