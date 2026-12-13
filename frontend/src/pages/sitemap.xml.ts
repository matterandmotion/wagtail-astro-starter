import type { APIRoute } from 'astro';
import { sitemapChunkCount, sitemapIndex } from '../lib/outputs';
import { getGlobals, getPages } from '../lib/site';

export const GET: APIRoute = async () => {
  const [globals, pages] = await Promise.all([getGlobals(), getPages()]);
  const count = sitemapChunkCount(pages.map((page) => page.data));
  return new Response(sitemapIndex(globals.data, count));
};
