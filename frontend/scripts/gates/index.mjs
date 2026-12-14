// @ts-check
// All post-build gates, run by the wrapper after `astro build`.
import { checkAssets } from './check-assets.mjs';
import { checkBundle } from './check-bundle.mjs';
import { checkLinks } from './check-links.mjs';
import { checkRedirects } from './check-redirects.mjs';
import { checkSeo } from './check-seo.mjs';
import { formatResult } from './lib/html.mjs';

/** Runs every gate; returns false if any failed. */
export async function runGates() {
  let passed = true;
  for (const gate of [checkLinks, checkRedirects, checkAssets, checkSeo, checkBundle]) {
    try {
      const result = await gate();
      console.log(formatResult(result));
      if (result.errors.length > 0) passed = false;
    } catch (error) {
      console.error(`✗ ${gate.name}: ${error instanceof Error ? error.message : error}`);
      passed = false;
    }
  }
  return passed;
}
