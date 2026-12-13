// Loads GA4, GTM and the Meta Pixel after the page has loaded and the browser
// is idle. With consent enabled, Google Consent Mode v2 defaults to denied
// and the Pixel loads only once the visitor accepts; the choice is remembered.
import { readTrackingConfig, type TrackingConfig } from './tracking-config';

const CONSENT_KEY = 'tracking-consent';
type Choice = 'granted' | 'denied';

const GOOGLE_CONSENT_TYPES = ['ad_storage', 'ad_user_data', 'ad_personalization', 'analytics_storage'] as const;

function storedChoice(): Choice | null {
  try {
    const value = localStorage.getItem(CONSENT_KEY);
    return value === 'granted' || value === 'denied' ? value : null;
  } catch {
    return null;
  }
}

function storeChoice(choice: Choice): void {
  try {
    localStorage.setItem(CONSENT_KEY, choice);
  } catch {
    // Storage blocked: the choice applies to this page view only.
  }
}

function googleConsent(mode: 'default' | 'update', choice: Choice): void {
  window.gtag?.('consent', mode, Object.fromEntries(GOOGLE_CONSENT_TYPES.map((type) => [type, choice])));
}

function loadScript(src: string): void {
  const script = document.createElement('script');
  script.async = true;
  script.src = src;
  document.head.appendChild(script);
}

function whenIdle(task: () => void): void {
  const schedule = () => ('requestIdleCallback' in window ? requestIdleCallback(task, { timeout: 3000 }) : setTimeout(task, 1));
  if (document.readyState === 'complete') schedule();
  else window.addEventListener('load', schedule, { once: true });
}

/** Meta's base code: queue commands until fbevents.js takes over via callMethod. */
function loadMetaPixel(id: string): void {
  if (window.fbq) return;
  const fbq = function (...args: unknown[]) {
    if (fbq.callMethod) fbq.callMethod(...args);
    else fbq.queue.push(args);
  } as MetaPixel;
  Object.assign(fbq, { queue: [], push: fbq, loaded: true, version: '2.0' });
  window.fbq = window._fbq = fbq;
  loadScript('https://connect.facebook.net/en_US/fbevents.js');
  fbq('init', id);
  fbq('track', 'PageView');
}

function setupBanner(config: TrackingConfig): void {
  const banner = document.getElementById('consent-banner');
  if (!banner || storedChoice()) return;
  banner.hidden = false;
  banner.addEventListener('click', (event) => {
    const choice = (event.target as HTMLElement).closest<HTMLElement>('[data-consent]')?.dataset.consent;
    if (choice !== 'granted' && choice !== 'denied') return;
    storeChoice(choice);
    banner.hidden = true;
    if (choice === 'granted') {
      googleConsent('update', 'granted');
      if (config.metaPixel) whenIdle(() => loadMetaPixel(config.metaPixel!));
    }
  });
}

export function initTracking(): void {
  const config = readTrackingConfig();
  if (!config) return;

  const dataLayer = (window.dataLayer ??= []);
  // gtag.js reads the `arguments` object itself, not an array copy.
  window.gtag = function gtag() {
    dataLayer.push(arguments);
  };

  const granted = !config.consent || storedChoice() === 'granted';
  if (config.consent) {
    googleConsent('default', 'denied');
    if (granted) googleConsent('update', 'granted');
  }
  if (config.ga4) {
    window.gtag('js', new Date());
    window.gtag('config', config.ga4);
  }
  if (config.gtm) dataLayer.push({ 'gtm.start': Date.now(), event: 'gtm.js' });

  whenIdle(() => {
    if (config.ga4) loadScript(`https://www.googletagmanager.com/gtag/js?id=${config.ga4}`);
    if (config.gtm) loadScript(`https://www.googletagmanager.com/gtm.js?id=${config.gtm}`);
    if (config.metaPixel && granted) loadMetaPixel(config.metaPixel);
  });

  if (config.consent) setupBanner(config);
}
