// Responsive image URLs built on Cloudflare image transformations
// (https://developers.cloudflare.com/images/optimization/features/). The build
// never downloads an image: it only writes URLs, and Cloudflare transforms
// /media/... (served by the site's Worker from R2) on first request.
import type { Image } from './cms/schemas.ts';

export const MAX_WIDTH = 2560;
export const WIDTH_LADDER = [320, 480, 640, 768, 960, 1200, 1440, 1680, 1920, 2240, 2560] as const;
export const DEFAULT_CRISPNESS = 1.25;
const DENSITIES = [1, 2, 3] as const;
const OG_WIDTH = 1200;
const OG_HEIGHT = 630;

export interface ImageUrlSettings {
  /** globals.images.quality (50-100). */
  quality: number;
  /** False in local development: plain /media/... URLs (IMAGE_TRANSFORMS=off). */
  transforms: boolean;
}

export interface Transform {
  width: number;
  /** With a height the image is cropped (fit=cover) around the focal point. */
  height?: number;
  focalPoint?: Image['focal_point'];
  format?: 'auto' | 'jpeg';
}

export interface ImgAttributes {
  src: string;
  srcset?: string;
  sizes?: string;
  width: number;
  height: number;
}

/** `/cdn-cgi/image/width=W,quality=Q,format=auto[,fit=cover,height=H,gravity=(x=X,y=Y)]/media/...` */
export function imageUrl(src: string, transform: Transform, settings: ImageUrlSettings): string {
  if (!settings.transforms) return src;
  const options = [`width=${transform.width}`, `quality=${settings.quality}`, `format=${transform.format ?? 'auto'}`];
  if (transform.height !== undefined) {
    options.push('fit=cover', `height=${transform.height}`);
    // Without gravity Cloudflare crops around the centre, which is the right default.
    if (transform.focalPoint) {
      options.push(`gravity=(x=${round(transform.focalPoint.x, 3)},y=${round(transform.focalPoint.y, 3)})`);
    }
  }
  return `/cdn-cgi/image/${options.join(',')}${src}`;
}

/**
 * The srcset widths for an image whose largest usable width is `maxWidth`:
 * the ladder up to MAX_WIDTH, without widths larger than the original, and the
 * original width itself as the top candidate when it is below MAX_WIDTH.
 */
export function candidateWidths(maxWidth: number): number[] {
  const cap = Math.min(Math.floor(maxWidth), MAX_WIDTH);
  const widths: number[] = WIDTH_LADDER.filter((width) => width <= cap);
  if (widths.at(-1) !== cap) widths.push(cap);
  return widths;
}

/** Parses an aspect ratio given as a number (1.5) or a "w/h" string ("16/9"). */
export function parseAspectRatio(value: number | string): number {
  const [w, h = 1] = typeof value === 'number' ? [value] : value.split('/').map((part) => Number(part.trim()));
  const ratio = (w ?? Number.NaN) / h;
  if (!Number.isFinite(ratio) || ratio <= 0) throw new Error(`Invalid aspect ratio ${JSON.stringify(value)}`);
  return ratio;
}

interface Geometry {
  ratio: number;
  maxWidth: number;
  transform: (width: number) => Transform;
}

/** Crops never upscale: the widest crop is limited by the original's width and height. */
function geometry(image: Image, aspectRatio: number | undefined): Geometry {
  if (aspectRatio === undefined) {
    return { ratio: image.width / image.height, maxWidth: image.width, transform: (width) => ({ width }) };
  }
  return {
    ratio: aspectRatio,
    maxWidth: Math.max(1, Math.min(image.width, Math.floor(image.height * aspectRatio))),
    transform: (width) => ({ width, height: Math.round(width / aspectRatio), focalPoint: image.focal_point }),
  };
}

/** A fluid image: width descriptors and a `sizes` scaled by `crispness`. */
export function fluidImage(
  image: Image,
  options: { sizes: string; aspectRatio?: number; crispness?: number },
  settings: ImageUrlSettings,
): ImgAttributes {
  const { ratio, maxWidth, transform } = geometry(image, options.aspectRatio);
  const widths = candidateWidths(maxWidth);
  const largest = widths.at(-1)!;
  const dimensions = { width: largest, height: Math.round(largest / ratio) };
  if (!settings.transforms) return { src: image.src, ...dimensions };
  const fallback = widths.find((width) => width >= 960) ?? largest;
  return {
    src: imageUrl(image.src, transform(fallback), settings),
    srcset: widths.map((width) => `${imageUrl(image.src, transform(width), settings)} ${width}w`).join(', '),
    sizes: scaleSizes(options.sizes, options.crispness ?? DEFAULT_CRISPNESS),
    ...dimensions,
  };
}

/** A fixed-size image (avatar, logo): density descriptors 1x/2x/3x up to the original's size. */
export function fixedImage(
  image: Image,
  options: { width: number; aspectRatio?: number },
  settings: ImageUrlSettings,
): ImgAttributes {
  const { ratio, maxWidth, transform } = geometry(image, options.aspectRatio);
  const dimensions = { width: options.width, height: Math.round(options.width / ratio) };
  if (!settings.transforms) return { src: image.src, ...dimensions };
  const candidates = DENSITIES.map((density) => ({ density, width: Math.round(options.width * density) }))
    .filter(({ width, density }) => density === 1 || width <= maxWidth)
    .map(({ density, width }) => ({ density, url: imageUrl(image.src, transform(Math.min(width, maxWidth)), settings) }));
  return {
    src: candidates[0]!.url,
    srcset: candidates.map(({ density, url }) => `${url} ${density}x`).join(', '),
    ...dimensions,
  };
}

/** The Open Graph image: a 1200×630 JPEG crop around the focal point, as an absolute URL. */
export function ogImage(
  image: Image,
  productionUrl: string,
  settings: ImageUrlSettings,
): { url: string; width: number; height: number } {
  if (!settings.transforms) {
    return { url: new URL(image.src, productionUrl).href, width: image.width, height: image.height };
  }
  const path = imageUrl(
    image.src,
    { width: OG_WIDTH, height: OG_HEIGHT, focalPoint: image.focal_point, format: 'jpeg' },
    settings,
  );
  return { url: new URL(path, productionUrl).href, width: OG_WIDTH, height: OG_HEIGHT };
}

/**
 * Multiplies every length in a `sizes` attribute so browsers pick a slightly
 * larger candidate than the layout strictly needs (sharper on most screens).
 * "(min-width: 64rem) 50vw, 100vw" × 1.25 → "(min-width: 64rem) 62.5vw, 125vw".
 */
export function scaleSizes(sizes: string, factor: number): string {
  if (factor === 1) return sizes.trim();
  return splitTopLevel(sizes)
    .map((entry) => {
      const { media, length } = splitSourceSize(entry);
      if (length === 'auto') return entry;
      const scaled = scaleLength(length, factor);
      return media ? `${media} ${scaled}` : scaled;
    })
    .join(', ');
}

function scaleLength(length: string, factor: number): string {
  const simple = /^(\d*\.?\d+)(px|vw|vh|vmin|vmax|svw|lvw|dvw|em|rem|ch)$/.exec(length);
  if (simple) return `${round(Number(simple[1]) * factor, 3)}${simple[2]}`;
  const calc = /^calc\((.*)\)$/s.exec(length);
  return `calc(${calc ? `(${calc[1]})` : length} * ${factor})`;
}

/** Splits on commas that are not inside parentheses. */
function splitTopLevel(value: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < value.length; i++) {
    const char = value[i];
    if (char === '(') depth++;
    else if (char === ')') depth--;
    else if (char === ',' && depth === 0) {
      parts.push(value.slice(start, i).trim());
      start = i + 1;
    }
  }
  parts.push(value.slice(start).trim());
  if (parts.some((part) => part === '')) throw new Error(`Invalid sizes attribute ${JSON.stringify(value)}`);
  return parts;
}

/** Separates "[media-condition] length", where the length may be a CSS function such as calc(). */
function splitSourceSize(entry: string): { media: string; length: string } {
  let start: number;
  if (entry.endsWith(')')) {
    let depth = 0;
    let open = entry.length - 1;
    for (; open >= 0; open--) {
      if (entry[open] === ')') depth++;
      else if (entry[open] === '(' && --depth === 0) break;
    }
    start = open;
    while (start > 0 && /[a-z-]/i.test(entry[start - 1]!)) start--;
    if (start === open) throw new Error(`Invalid sizes entry ${JSON.stringify(entry)}: a media condition needs a length`);
  } else {
    start = entry.search(/\S+$/);
  }
  return { media: entry.slice(0, start).trim(), length: entry.slice(start) };
}

function round(value: number, digits: number): number {
  const scale = 10 ** digits;
  return Math.round(value * scale) / scale;
}
