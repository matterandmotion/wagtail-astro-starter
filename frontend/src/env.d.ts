// Globals created by the tracking snippets (src/scripts/tracking.ts) and Turnstile.
interface Window {
  dataLayer?: unknown[];
  gtag?: (...args: unknown[]) => void;
  fbq?: MetaPixel;
  _fbq?: MetaPixel;
  turnstile?: { reset(widget?: string | HTMLElement): void };
}

/** The Meta Pixel command queue; fbevents.js sets callMethod once it has loaded. */
interface MetaPixel {
  (...args: unknown[]): void;
  callMethod?: (...args: unknown[]) => void;
  queue: unknown[];
  push: MetaPixel;
  loaded: boolean;
  version: string;
}

declare namespace App {
  interface Locals {
    /** Set by the route before rendering CMS content (src/lib/page-context.ts). */
    pageContext?: import('./lib/page-context').PageContext;
  }
}
