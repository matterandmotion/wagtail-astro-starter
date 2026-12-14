import { describe, expect, it } from 'vitest';
import {
  jsonLdGraph,
  robotsContent,
  serializeJsonLd,
  trackingSetup,
  verificationMetas,
} from '../src/lib/seo.ts';
import { fixtureGlobals } from './helpers.ts';

const staging = () => fixtureGlobals();
const live = (change: Parameters<typeof fixtureGlobals>[0] = () => {}) =>
  fixtureGlobals((globals) => {
    globals.site.status = 'live';
    change(globals);
  });

describe('JSON-LD', () => {
  it('merges site and page nodes into one @graph and drops nested @context', () => {
    const graph = jsonLdGraph(
      [{ '@type': 'Organization', name: 'Example Co' }],
      [{ '@context': 'https://schema.org', '@type': 'WebPage', name: 'About' }],
    );
    expect(graph).toEqual({
      '@context': 'https://schema.org',
      '@graph': [
        { '@type': 'Organization', name: 'Example Co' },
        { '@type': 'WebPage', name: 'About' },
      ],
    });
  });

  it('cannot close the script element, and still parses to the same value', () => {
    const value = { text: '</script><script>alert(1)</script> & \u2028' };
    const serialized = serializeJsonLd(value);
    expect(serialized).not.toMatch(/[<>&\u2028]/);
    expect(JSON.parse(serialized)).toEqual(value);
  });
});

describe('staging rules', () => {
  it('forces noindex in staging, whatever the page says', () => {
    expect(robotsContent(staging(), { index: true, follow: true })).toBe('noindex, nofollow');
    expect(robotsContent(live(), { index: true, follow: true })).toBe('index, follow');
    expect(robotsContent(live(), { index: false, follow: true })).toBe('noindex, follow');
  });

  it('renders verification metas only for live sites', () => {
    expect(verificationMetas(staging())).toEqual([]);
    expect(verificationMetas(live())).toEqual([{ name: 'google-site-verification', content: 'google-token' }]);
  });
});

describe('trackingSetup', () => {
  const withIds = (globals: ReturnType<typeof fixtureGlobals>) => {
    globals.tracking.ga4 = 'G-ABC123';
    globals.tracking.meta_pixel = '1234567890';
  };

  it('never loads trackers in staging or in previews', () => {
    expect(trackingSetup(fixtureGlobals(withIds))).toBeNull();
    expect(trackingSetup(live(withIds), { preview: true })).toBeNull();
  });

  it('is null when nothing is configured', () => {
    expect(trackingSetup(live())).toBeNull();
  });

  it('passes the configured ids and consent settings for live sites', () => {
    expect(trackingSetup(live(withIds))).toMatchObject({ ga4: 'G-ABC123', gtm: null, metaPixel: '1234567890' });
  });
});
