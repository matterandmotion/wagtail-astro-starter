// Zod schemas for the headless content contract (contract/README.md).
// These are the frontend's source of truth for validation: every response is
// parsed here before it reaches the content store, and `pnpm contract:check`
// validates the backend's fixtures against the same schemas. Unknown extra
// fields are stripped (z.object's default) so the backend can ship first.
// Only erasable TypeScript here: Node scripts import this file directly.
import { z } from 'astro/zod';

export const SCHEMA_VERSION = 1;

export const PAGE_TYPES = [
  'pages.HomePage',
  'pages.StandardPage',
  'pages.FormPage',
  'pages.ArticleIndexPage',
  'pages.ArticlePage',
] as const;

export const BLOCK_TYPES = ['heading', 'paragraph', 'image', 'quote', 'call_to_action', 'gallery'] as const;

const schemaVersion = z.literal(SCHEMA_VERSION);
const sha256 = z.string().regex(/^[0-9a-f]{64}$/, 'must be a lowercase hex SHA-256');
const dateTime = z.iso.datetime();
const date = z.iso.date();

/** Site-relative page path: starts and ends with "/", no host, query or fragment. */
export const sitePath = z
  .string()
  .regex(/^\/(?:[^\s?#/][^\s?#]*\/)?$/, 'must be a site path that starts and ends with "/"');
const mediaPath = z.string().regex(/^\/media\/\S+$/, 'must be a /media/ path');
/**
 * A site path (page or document) or an absolute http(s):, mailto: or tel: URL.
 * The backend normalises what editors type (no spaces, ASCII domains) and
 * accepts the same schemes (backend/core/validators.py).
 */
const href = z
  .string()
  .regex(
    /^(?:\/(?!\/)\S*|https?:\/\/\S+|mailto:\S+|tel:\S+)$/,
    'must be a site path or an http(s):, mailto: or tel: URL',
  );
/** An address the Worker can send to: the form browsers accept, as the backend checks it. */
const emailAddress = z.email({ pattern: z.regexes.html5Email });
const absoluteUrl = z.url({ protocol: /^https?$/ });

/** Error text for an unknown discriminator, so a build fails with a readable reason. */
function unknownKind(label: string, key: string, known: readonly string[]) {
  return (issue: { code: string; input?: unknown }) => {
    if (issue.code !== 'invalid_union') return undefined;
    const value = (issue.input as Record<string, unknown> | undefined)?.[key];
    return `unknown ${label} ${JSON.stringify(value)}; this frontend knows ${known.join(', ')}`;
  };
}

export const imageSchema = z.object({
  id: z.number().int(),
  src: mediaPath,
  width: z.number().int().positive(),
  height: z.number().int().positive(),
  alt: z.string(),
  focal_point: z
    .object({ x: z.number().min(0).max(1), y: z.number().min(0).max(1) })
    .nullable(),
});

export const documentSchema = z.object({
  id: z.number().int(),
  title: z.string(),
  href: mediaPath,
  size: z.number().int().nonnegative(),
  extension: z.string(),
});

export const linkSchema = z.object({
  label: z.string(),
  href,
  external: z.boolean(),
});

const richTextSegment = z.discriminatedUnion(
  'kind',
  [
    z.object({ kind: z.literal('html'), html: z.string() }),
    z.object({
      kind: z.literal('image'),
      image: imageSchema,
      format: z.enum(['fullwidth', 'left', 'right']),
    }),
  ],
  { error: unknownKind('rich text segment kind', 'kind', ['html', 'image']) },
);
export const richTextSchema = z.array(richTextSegment);

export const personSchema = z.object({
  id: z.number().int(),
  name: z.string(),
  role: z.string(),
  image: imageSchema.nullable(),
  url: absoluteUrl.nullable(),
});

const block = <T extends (typeof BLOCK_TYPES)[number], V extends z.ZodType>(type: T, value: V) =>
  z.object({ type: z.literal(type), id: z.string(), value });

const captionedImage = z.object({ image: imageSchema, caption: z.string() });

export const blockSchema = z.discriminatedUnion(
  'type',
  [
    block('heading', z.object({ text: z.string(), level: z.literal([2, 3]) })),
    block('paragraph', z.object({ content: richTextSchema })),
    block('image', captionedImage),
    block('quote', z.object({ text: z.string(), attribution: z.string() })),
    block(
      'call_to_action',
      z.object({ heading: z.string(), text: z.string(), link: linkSchema.nullable() }),
    ),
    block('gallery', z.object({ images: z.array(captionedImage) })),
  ],
  { error: unknownKind('block type', 'type', BLOCK_TYPES) },
);
const streamField = z.array(blockSchema);

/** A JSON-LD node: kept whole (looseObject), since every key is meaningful. */
const jsonLdNode = z.looseObject({ '@type': z.union([z.string(), z.array(z.string())]) });

export const pageSeoSchema = z.object({
  title: z.string().min(1),
  description: z.string(),
  canonical: absoluteUrl,
  robots: z.object({ index: z.boolean(), follow: z.boolean() }),
  og: z.object({
    type: z.string().min(1),
    title: z.string(),
    description: z.string(),
    image: imageSchema.nullable(),
  }),
  jsonld: z.array(jsonLdNode),
  sitemap: z.object({
    include: z.boolean(),
    lastmod: dateTime.nullable(),
    images: z.array(mediaPath),
  }),
  llms: z.object({ include: z.boolean() }),
});

export const FORM_FIELD_TYPES = [
  'singleline',
  'multiline',
  'email',
  'number',
  'url',
  'checkbox',
  'checkboxes',
  'dropdown',
  'multiselect',
  'radio',
  'date',
  'datetime',
  'hidden',
] as const;

export const formFieldSchema = z.object({
  name: z.string().min(1),
  label: z.string(),
  type: z.enum(FORM_FIELD_TYPES),
  required: z.boolean(),
  help_text: z.string(),
  choices: z.array(z.string()),
  default: z.string(),
});

export const formSchema = z.object({
  // The page pk; 0 only in the preview of a page that was never saved.
  id: z.number().int().nonnegative(),
  submit_label: z.string().min(1),
  // The admin requires a field before publishing; a page published before
  // that rule shows no form rather than failing the build.
  fields: z.array(formFieldSchema),
  // Used only by the Worker at runtime; never rendered into HTML.
  notification: z.object({ to: z.array(emailAddress), subject: z.string() }),
});

export const articleSummarySchema = z.object({
  id: z.string().min(1),
  title: z.string(),
  path: sitePath,
  date,
  excerpt: z.string(),
  image: imageSchema.nullable(),
  author: personSchema.nullable(),
});

const entryBase = {
  id: z.string().min(1),
  // Empty only for previews; the loader requires it to match the manifest.
  hash: z.string(),
  path: sitePath,
  locale: z.string().min(1),
  title: z.string(),
  slug: z.string(),
  // Null only for drafts that were never published (previews).
  first_published_at: dateTime.nullable(),
  last_published_at: dateTime.nullable(),
  breadcrumbs: z.array(z.object({ title: z.string(), path: sitePath })).min(1),
  seo: pageSeoSchema,
};

export const entrySchema = z.discriminatedUnion(
  'type',
  [
    z.object({
      ...entryBase,
      type: z.literal('pages.HomePage'),
      data: z.object({
        hero: z.object({ heading: z.string(), text: z.string(), image: imageSchema.nullable() }),
        body: streamField,
      }),
    }),
    z.object({
      ...entryBase,
      type: z.literal('pages.StandardPage'),
      data: z.object({ intro: z.string(), body: streamField }),
    }),
    z.object({
      ...entryBase,
      type: z.literal('pages.FormPage'),
      data: z.object({
        intro: richTextSchema,
        thank_you: richTextSchema,
        form: formSchema,
      }),
    }),
    z.object({
      ...entryBase,
      type: z.literal('pages.ArticleIndexPage'),
      data: z.object({ intro: richTextSchema, articles: z.array(articleSummarySchema) }),
    }),
    z.object({
      ...entryBase,
      type: z.literal('pages.ArticlePage'),
      data: z.object({
        date,
        excerpt: z.string(),
        image: imageSchema.nullable(),
        author: personSchema.nullable(),
        body: streamField,
      }),
    }),
  ],
  { error: unknownKind('page type', 'type', PAGE_TYPES) },
);

export const manifestSchema = z.object({
  schema_version: schemaVersion,
  generated_at: dateTime,
  full_rebuild_token: z.string().min(1),
  globals_hash: sha256,
  redirects_hash: sha256,
  count: z.number().int().nonnegative(),
  entries: z.array(
    z.object({
      id: z.string().min(1),
      hash: sha256,
      path: sitePath,
      type: z.enum(PAGE_TYPES, {
        error: (issue) =>
          `unknown page type ${JSON.stringify(issue.input)}; this frontend knows ${PAGE_TYPES.join(', ')}`,
      }),
    }),
  ),
});

export const entriesResponseSchema = z.object({
  schema_version: schemaVersion,
  items: z.array(entrySchema),
  missing: z.array(z.string()),
});

export interface NavItem {
  label: string;
  href: string;
  external: boolean;
  children: NavItem[];
}

const navItemSchema: z.ZodType<NavItem> = z.object({
  label: z.string(),
  href,
  external: z.boolean(),
  get children() {
    return z.array(navItemSchema);
  },
});

export const globalsSchema = z.object({
  schema_version: schemaVersion,
  hash: sha256,
  site: z.object({
    name: z.string().min(1),
    status: z.enum(['staging', 'live']),
    production_url: absoluteUrl,
    language: z.string().min(1),
  }),
  seo: z.object({
    site_name: z.string().min(1),
    default_og_image: imageSchema.nullable(),
    twitter_site: z.string().nullable(),
    verification: z.object({
      google: z.string().nullable(),
      bing: z.string().nullable(),
      facebook: z.string().nullable(),
    }),
    jsonld: z.array(jsonLdNode),
    robots_txt: z.string().min(1),
    llms: z.object({ summary: z.string(), details: z.string() }),
    // Served as /{key}.txt, so the format is enforced (IndexNow: 8-128 of [a-zA-Z0-9-]).
    indexnow_key: z
      .string()
      .regex(/^[A-Za-z0-9-]{8,128}$/, 'must be 8-128 letters, digits or dashes')
      .nullable(),
  }),
  tracking: z.object({
    ga4: z.string().regex(/^G-[A-Z0-9]+$/, 'must look like G-XXXXXXX').nullable(),
    gtm: z.string().regex(/^GTM-[A-Z0-9]+$/, 'must look like GTM-XXXXXX').nullable(),
    meta_pixel: z.string().regex(/^[0-9]{6,20}$/, 'must be 6-20 digits').nullable(),
    consent: z.object({
      enabled: z.boolean(),
      message: z.string(),
      accept_label: z.string().min(1),
      reject_label: z.string().min(1),
      policy: linkSchema.nullable(),
    }),
  }),
  images: z.object({ quality: z.number().int().min(50).max(100) }),
  navigation: z.object({ primary: z.array(navItemSchema), footer: z.array(navItemSchema) }),
  footer: z.object({
    text: richTextSchema,
    social: z.array(z.object({ platform: z.string().min(1), url: absoluteUrl })),
  }),
});

export const redirectsSchema = z.object({
  schema_version: schemaVersion,
  hash: sha256,
  items: z.array(
    z.object({
      // No whitespace: each item becomes one `from to status` line in _redirects.
      from: z.string().regex(/^\/\S*$/, 'must be a site path without spaces'),
      to: z.string().regex(/^(?:\/(?!\/)\S*|https?:\/\/\S+)$/, 'must be a site path or an http(s) URL'),
      status: z.literal([301, 302, 303, 307, 308]),
    }),
  ),
});

export const previewResponseSchema = z.object({
  schema_version: schemaVersion,
  entry: entrySchema,
});

export type Manifest = z.infer<typeof manifestSchema>;
export type ManifestEntry = Manifest['entries'][number];
export type EntriesResponse = z.infer<typeof entriesResponseSchema>;
export type Entry = z.infer<typeof entrySchema>;
export type PageType = Entry['type'];
export type EntryOf<T extends PageType> = Extract<Entry, { type: T }>;
export type PageSeo = z.infer<typeof pageSeoSchema>;
export type Block = z.infer<typeof blockSchema>;
export type BlockType = Block['type'];
export type BlockOf<T extends BlockType> = Extract<Block, { type: T }>;
export type RichText = z.infer<typeof richTextSchema>;
export type Image = z.infer<typeof imageSchema>;
export type Link = z.infer<typeof linkSchema>;
export type Person = z.infer<typeof personSchema>;
export type ArticleSummary = z.infer<typeof articleSummarySchema>;
export type FormField = z.infer<typeof formFieldSchema>;
export type Globals = z.infer<typeof globalsSchema>;
export type Redirects = z.infer<typeof redirectsSchema>;
export type PreviewResponse = z.infer<typeof previewResponseSchema>;
export type Form = z.infer<typeof formSchema>;
