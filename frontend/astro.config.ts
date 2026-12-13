import { existsSync } from 'node:fs';
import cloudflare from '@astrojs/cloudflare';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig, envField } from 'astro/config';
import { CACHE_DIR } from './scripts/lib/paths.mjs';

// Astro reads .env only for import.meta.env; the CMS loaders read
// process.env (so the build token is never inlined into a bundle).
// Variables already set in the environment win over the file.
const dotenv = new URL('./.env', import.meta.url);
if (existsSync(dotenv)) process.loadEnvFile(dotenv);

export default defineConfig({
  // Absolute URLs come from the CMS (globals.site.production_url); `site` only
  // feeds Astro.site, so it is optional.
  site: process.env.SITE_URL || undefined,
  cacheDir: CACHE_DIR,
  output: 'static',
  trailingSlash: 'always',
  build: { format: 'directory', inlineStylesheets: 'always' },
  // No sessions: the adapter would otherwise provision a KV namespace.
  session: false,
  // Images are transformed by Cloudflare from URLs we write (src/lib/images.ts);
  // Astro itself never fetches or processes an image.
  adapter: cloudflare({ imageService: 'passthrough' }),
  env: {
    schema: {
      IMAGE_TRANSFORMS: envField.enum({ context: 'server', access: 'public', values: ['on', 'off'], default: 'on' }),
      PUBLIC_TURNSTILE_SITE_KEY: envField.string({ context: 'client', access: 'public', optional: true }),
    },
  },
  vite: {
    plugins: [tailwindcss()],
    // `astro dev` only: media comes from the backend. In production the
    // Worker serves /media/* from R2.
    server: process.env.CMS_URL ? { proxy: { '/media/': { target: process.env.CMS_URL, changeOrigin: true } } } : {},
  },
  experimental: { incrementalBuild: true },
});
