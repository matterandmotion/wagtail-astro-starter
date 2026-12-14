import type { APIRoute } from 'astro';
import { llmsTxt } from '../lib/outputs';
import { getGlobals, getPages } from '../lib/site';

export const GET: APIRoute = async () => {
  const [globals, pages] = await Promise.all([getGlobals(), getPages()]);
  return new Response(llmsTxt(globals.data, pages.map((page) => page.data)));
};
