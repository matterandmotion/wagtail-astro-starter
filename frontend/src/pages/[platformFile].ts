// Cloudflare's _headers and _redirects. Astro ignores page files whose names
// start with "_", so they are emitted through a route parameter instead. The
// adapter later appends Astro-config redirects (none here) to _redirects.
import type { APIRoute, GetStaticPaths } from 'astro';
import { headersFile, redirectsFile } from '../lib/outputs';
import { getGlobals, getRedirects } from '../lib/site';

export const getStaticPaths = (() => [
  { params: { platformFile: '_headers' } },
  { params: { platformFile: '_redirects' } },
]) satisfies GetStaticPaths;

export const GET: APIRoute = async ({ params }) => {
  const body =
    params.platformFile === '_headers'
      ? headersFile((await getGlobals()).data)
      : redirectsFile(await getRedirects());
  return new Response(body);
};
