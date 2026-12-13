// The IndexNow key file, only for live sites with a key (the backend sends
// none in staging; the status is checked again here).
import type { APIRoute, GetStaticPaths } from 'astro';
import { isStaging } from '../lib/seo';
import { getGlobals } from '../lib/site';

export const getStaticPaths = (async () => {
  const { data: globals } = await getGlobals();
  const key = globals.seo.indexnow_key;
  return key && !isStaging(globals) ? [{ params: { indexNowKey: key } }] : [];
}) satisfies GetStaticPaths;

export const GET: APIRoute = ({ params }) => new Response(params.indexNowKey);
