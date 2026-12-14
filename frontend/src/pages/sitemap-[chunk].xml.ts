import type { APIRoute, GetStaticPaths } from 'astro';
import { sitemapChunk, sitemapChunkCount } from '../lib/outputs';
import { getGlobals, getPages } from '../lib/site';

export const getStaticPaths = (async () => {
  const count = sitemapChunkCount((await getPages()).map((page) => page.data));
  return Array.from({ length: count }, (_, i) => ({ params: { chunk: String(i + 1) } }));
}) satisfies GetStaticPaths;

export const GET: APIRoute = async ({ params }) => {
  const [globals, pages] = await Promise.all([getGlobals(), getPages()]);
  const body = sitemapChunk(globals.data, pages.map((page) => page.data), Number(params.chunk));
  return new Response(body);
};
