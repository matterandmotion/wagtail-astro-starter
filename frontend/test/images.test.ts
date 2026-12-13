import { describe, expect, it } from 'vitest';
import type { Image } from '../src/lib/cms/schemas.ts';
import {
  candidateWidths,
  fixedImage,
  fluidImage,
  imageUrl,
  ogImage,
  parseAspectRatio,
  scaleSizes,
} from '../src/lib/images.ts';

const on = { quality: 80, transforms: true };
const off = { quality: 80, transforms: false };
const image = (width: number, height: number, focal_point: Image['focal_point'] = null): Image => ({
  id: 1,
  src: '/media/original_images/photo.jpg',
  width,
  height,
  alt: 'A photo',
  focal_point,
});

describe('imageUrl', () => {
  it('builds Cloudflare transformation URLs on the site itself', () => {
    expect(imageUrl('/media/a.jpg', { width: 640 }, on)).toBe('/cdn-cgi/image/width=640,quality=80,format=auto/media/a.jpg');
  });

  it('crops with fit=cover around the focal point', () => {
    expect(imageUrl('/media/a.jpg', { width: 400, height: 300, focalPoint: { x: 0.25, y: 0.123456 } }, on)).toBe(
      '/cdn-cgi/image/width=400,quality=80,format=auto,fit=cover,height=300,gravity=(x=0.25,y=0.123)/media/a.jpg',
    );
    expect(imageUrl('/media/a.jpg', { width: 400, height: 300, focalPoint: null }, on)).toBe(
      '/cdn-cgi/image/width=400,quality=80,format=auto,fit=cover,height=300/media/a.jpg',
    );
  });

  it('returns the plain /media path when transformations are off', () => {
    expect(imageUrl('/media/a.jpg', { width: 640 }, off)).toBe('/media/a.jpg');
  });
});

describe('candidateWidths', () => {
  it('stops at the original width and adds it as the top candidate', () => {
    expect(candidateWidths(1000)).toEqual([320, 480, 640, 768, 960, 1000]);
    expect(candidateWidths(960)).toEqual([320, 480, 640, 768, 960]);
    expect(candidateWidths(200)).toEqual([200]);
  });

  it('never exceeds 2560', () => {
    expect(candidateWidths(6000).at(-1)).toBe(2560);
    expect(candidateWidths(6000)).not.toContain(6000);
  });
});

describe('fluidImage', () => {
  it('uses width descriptors, a crisper sizes value and the intrinsic size of the top candidate', () => {
    const attrs = fluidImage(image(1600, 1000), { sizes: '(min-width: 64rem) 50vw, 100vw' }, on);
    expect(attrs.srcset?.split(', ').map((candidate) => candidate.split(' ')[1])).toEqual([
      '320w', '480w', '640w', '768w', '960w', '1200w', '1440w', '1600w',
    ]);
    expect(attrs.sizes).toBe('(min-width: 64rem) 62.5vw, 125vw');
    expect(attrs.src).toContain('width=960,');
    expect([attrs.width, attrs.height]).toEqual([1600, 1000]);
  });

  it('crops to an aspect ratio without upscaling', () => {
    // 3000×1000 cropped to 1:1 can be at most 1000 wide.
    const attrs = fluidImage(image(3000, 1000, { x: 0.8, y: 0.5 }), { sizes: '100vw', aspectRatio: 1 }, on);
    expect(attrs.srcset).toContain('width=1000,quality=80,format=auto,fit=cover,height=1000,gravity=(x=0.8,y=0.5)');
    expect(attrs.srcset).not.toContain('width=1200');
    expect([attrs.width, attrs.height]).toEqual([1000, 1000]);
  });

  it('honours a custom crispness', () => {
    expect(fluidImage(image(800, 600), { sizes: '50vw', crispness: 1 }, on).sizes).toBe('50vw');
  });

  it('falls back to the original file when transformations are off', () => {
    expect(fluidImage(image(800, 600), { sizes: '100vw' }, off)).toEqual({
      src: '/media/original_images/photo.jpg',
      width: 800,
      height: 600,
    });
  });
});

describe('fixedImage', () => {
  it('uses 1x/2x/3x densities, capped at the original', () => {
    const attrs = fixedImage(image(100, 100), { width: 48, aspectRatio: 1 }, on);
    expect(attrs.srcset?.split(', ').map((candidate) => candidate.split(' ')[1])).toEqual(['1x', '2x']);
    expect(attrs.srcset).toContain('width=96,');
    expect([attrs.width, attrs.height]).toEqual([48, 48]);
  });
});

describe('ogImage', () => {
  it('is a 1200×630 JPEG focal crop on the production host', () => {
    expect(ogImage(image(4000, 3000, { x: 0.3, y: 0.6 }), 'https://www.example.com', on)).toEqual({
      url: 'https://www.example.com/cdn-cgi/image/width=1200,quality=80,format=jpeg,fit=cover,height=630,gravity=(x=0.3,y=0.6)/media/original_images/photo.jpg',
      width: 1200,
      height: 630,
    });
  });
});

describe('scaleSizes', () => {
  it.each([
    ['100vw', '125vw'],
    ['(min-width: 48rem) 44rem, calc(100vw - 2rem)', '(min-width: 48rem) 55rem, calc((100vw - 2rem) * 1.25)'],
    ['(min-width: 64rem) min(50vw, 40rem), 100vw', '(min-width: 64rem) calc(min(50vw, 40rem) * 1.25), 125vw'],
    ['auto, 100vw', 'auto, 125vw'],
  ])('%s → %s', (input, expected) => {
    expect(scaleSizes(input, 1.25)).toBe(expected);
  });

  it('rejects malformed values', () => {
    expect(() => scaleSizes('100vw,', 1.25)).toThrow(/Invalid sizes/);
    expect(() => scaleSizes('(min-width: 40rem)', 1.25)).toThrow(/needs a length/);
  });
});

describe('parseAspectRatio', () => {
  it('accepts numbers and w/h strings', () => {
    expect(parseAspectRatio('16/9')).toBeCloseTo(16 / 9);
    expect(parseAspectRatio(1.5)).toBe(1.5);
    expect(() => parseAspectRatio('wide')).toThrow(/Invalid aspect ratio/);
  });
});
