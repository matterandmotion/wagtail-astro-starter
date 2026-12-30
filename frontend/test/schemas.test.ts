import { describe, expect, it } from 'vitest';
import { z } from 'astro/zod';
import {
  blockSchema,
  entriesResponseSchema,
  entrySchema,
  globalsSchema,
  manifestSchema,
  PAGE_TYPES,
  redirectsSchema,
  type BlockOf,
  type EntryOf,
} from '../src/lib/cms/schemas.ts';
import { fixtureEntries, fixtureEntry, fixtureGlobals, fixtureRedirects, manifestFor } from './helpers.ts';

const errorOf = (schema: z.ZodType, value: unknown) => {
  const result = schema.safeParse(value);
  if (result.success) throw new Error('expected a validation error');
  return z.prettifyError(result.error);
};

describe('fixtures', () => {
  it('cover every page type and parse', () => {
    const entries = fixtureEntries();
    expect(new Set(entries.map((entry) => entry.type))).toEqual(new Set(PAGE_TYPES));
    for (const entry of entries) expect(entrySchema.parse(entry)).toBeTruthy();
    expect(entriesResponseSchema.parse({ schema_version: 1, items: entries, missing: [] }).items).toHaveLength(entries.length);
    expect(manifestSchema.parse(manifestFor(entries)).count).toBe(entries.length);
    expect(globalsSchema.parse(fixtureGlobals()).site.status).toBe('staging');
    expect(redirectsSchema.parse(fixtureRedirects()).items).toHaveLength(2);
  });

  it('ignore unknown extra fields, so the backend can ship first', () => {
    const entry = { ...fixtureEntry('page:4'), added_later: true };
    expect(entrySchema.parse(entry)).not.toHaveProperty('added_later');
  });
});

describe('entrySchema', () => {
  it('names an unknown page type', () => {
    expect(errorOf(entrySchema, { ...fixtureEntry('page:4'), type: 'pages.NotARealPage' })).toMatch(
      /unknown page type "pages\.NotARealPage"; this frontend knows pages\.HomePage/,
    );
  });

  it('names an unknown block type', () => {
    expect(errorOf(blockSchema, { type: 'carousel', id: 'x', value: {} })).toMatch(
      /unknown block type "carousel"; this frontend knows heading, paragraph/,
    );
  });

  it('rejects paths that are not site paths', () => {
    for (const path of ['about/', '/about', 'https://example.com/', '/a b/', '//evil.example/']) {
      expect(entrySchema.safeParse({ ...fixtureEntry('page:4'), path }).success, path).toBe(false);
    }
  });

  it('rejects link targets that are not paths or safe URLs', () => {
    const entry = fixtureEntry('page:4') as EntryOf<'pages.StandardPage'>;
    const block = entry.data.body[1] as BlockOf<'call_to_action'>;
    for (const href of ['javascript:alert(1)', 'ftp://files.example/', '//cdn.example/x', 'tel:+44 20 7946 0958']) {
      block.value.link = { label: 'x', href, external: true };
      expect(entrySchema.safeParse(entry).success, href).toBe(false);
    }
  });

  it('accepts the links the backend normalises, http included (as the backend does)', () => {
    const entry = fixtureEntry('page:4') as EntryOf<'pages.StandardPage'>;
    const block = entry.data.body[1] as BlockOf<'call_to_action'>;
    for (const href of ['http://partner.example/', 'tel:+442079460958', 'mailto:a@b.example?subject=Hi%20there', 'https://xn--bcher-kva.example/']) {
      block.value.link = { label: 'x', href, external: true };
      expect(entrySchema.safeParse(entry).success, href).toBe(true);
    }
  });

  it('requires notification addresses the mailer can send to, as the backend checks them', () => {
    const entry = fixtureEntry('page:7') as EntryOf<'pages.FormPage'>;
    const accepts = (address: string) => {
      entry.data.form.notification.to = [address];
      return entrySchema.safeParse(entry).success;
    };
    expect(accepts('info@xn--bcher-kva.example')).toBe(true);
    expect(accepts('a!b@example.com')).toBe(true);
    expect(accepts('not-an-address')).toBe(false);
    expect(accepts('info@bücher.example')).toBe(false);
    expect(accepts('ops@[192.0.2.1]')).toBe(false);
  });

  it('accepts a form page published before forms needed a field', () => {
    const entry = fixtureEntry('page:7') as EntryOf<'pages.FormPage'>;
    entry.data.form.fields = [];
    expect(entrySchema.safeParse(entry).success).toBe(true);
  });
});

describe('globalsSchema tracking ids', () => {
  const withTracking = (tracking: Record<string, string | null>) =>
    fixtureGlobals((globals) => Object.assign(globals.tracking, tracking));

  it.each([
    [{ ga4: 'G-ABC123XYZ' }, true],
    [{ ga4: 'UA-12345-1' }, false],
    [{ ga4: 'g-abc' }, false],
    [{ gtm: 'GTM-5XKQ8P' }, true],
    [{ gtm: 'GTM-' }, false],
    [{ gtm: 'G-ABC123' }, false],
    [{ meta_pixel: '123456789012345' }, true],
    [{ meta_pixel: '12345' }, false],
    [{ meta_pixel: '1234567890abc' }, false],
  ])('%o valid: %s', (tracking, valid) => {
    expect(globalsSchema.safeParse(withTracking(tracking)).success).toBe(valid);
  });

  it('only accepts IndexNow keys that are safe file names', () => {
    const withKey = (key: string) => fixtureGlobals((globals) => (globals.seo.indexnow_key = key));
    expect(globalsSchema.safeParse(withKey('a1b2c3d4e5f6')).success).toBe(true);
    expect(globalsSchema.safeParse(withKey('../../etc')).success).toBe(false);
    expect(globalsSchema.safeParse(withKey('short')).success).toBe(false);
  });
});

describe('redirectsSchema', () => {
  it('only allows the statuses Cloudflare supports and no whitespace', () => {
    const parse = (item: Record<string, unknown>) =>
      redirectsSchema.safeParse({ ...fixtureRedirects(), items: [{ from: '/a/', to: '/b/', status: 301, ...item }] }).success;
    expect(parse({})).toBe(true);
    expect(parse({ status: 410 })).toBe(false);
    expect(parse({ from: '/a b/' })).toBe(false);
    expect(parse({ to: 'http://legacy.example/' })).toBe(true);
    expect(parse({ to: 'ftp://files.example/' })).toBe(false);
  });
});
