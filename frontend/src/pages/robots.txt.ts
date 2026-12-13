// Served verbatim: the backend writes the whole file for the site's status.
import type { APIRoute } from 'astro';
import { getGlobals } from '../lib/site';

export const GET: APIRoute = async () => new Response((await getGlobals()).data.seo.robots_txt);
