// Per-render settings that components deep in the tree need (CmsImage in
// blocks, cards, rich text) without threading props through every template.
// The route sets them in Astro.locals before rendering: a page frontmatter
// runs before any component in it, while a layout's frontmatter does not
// (Astro renders slot contents eagerly, before the layout itself).
// Free of astro:content, so the Worker's preview route can use it.
import { IMAGE_TRANSFORMS } from 'astro:env/server';
import type { Globals } from './cms/schemas.ts';
import type { ImageUrlSettings } from './images.ts';

export interface PageContext {
  image: ImageUrlSettings;
  /** Rendering a CMS preview: forms are disabled, nothing is tracked. */
  preview: boolean;
}

export function imageSettings(globals: Globals): ImageUrlSettings {
  return { quality: globals.images.quality, transforms: IMAGE_TRANSFORMS === 'on' };
}

export function setPageContext(locals: App.Locals, globals: Globals, options: { preview?: boolean } = {}): void {
  locals.pageContext = { image: imageSettings(globals), preview: options.preview ?? false };
}

export function getPageContext(locals: App.Locals): PageContext {
  if (!locals.pageContext) {
    throw new Error('Astro.locals.pageContext is not set: call setPageContext() in the route before rendering CMS content.');
  }
  return locals.pageContext;
}
