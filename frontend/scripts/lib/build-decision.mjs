// @ts-check
// Decides between a full and an incremental build. Astro's incremental cache
// tracks page code and cacheKeys, but not everything that shapes the output
// (see fingerprint.mjs), so the wrapper forces a full build when any of
// those inputs change, when the CMS asks for one, or when the last full build
// is too old (so drift from anything untracked is bounded).

/** Bump when the state file's shape or meaning changes. */
export const STATE_VERSION = 1;
export const MAX_FULL_BUILD_AGE_MS = 7 * 24 * 60 * 60 * 1000;

/**
 * @typedef {Record<string, string>} Fingerprint  input name → hash
 * @typedef {{
 *   version: number,
 *   fingerprint: Fingerprint,
 *   fullRebuildToken: string,
 *   lastFullBuildAt: string,
 *   lastBuildAt: string,
 *   mode: 'full' | 'incremental',
 * }} BuildState
 * @typedef {{ mode: 'full' | 'incremental', reasons: string[] }} BuildDecision
 */

/** Names of inputs that were added, removed or changed. */
export function changedInputs(/** @type {Fingerprint} */ before, /** @type {Fingerprint} */ after) {
  const names = new Set([...Object.keys(before), ...Object.keys(after)]);
  return [...names].filter((name) => before[name] !== after[name]).sort();
}

export function formatAge(/** @type {number} */ ms) {
  const hours = ms / 3_600_000;
  return hours < 48 ? `${Math.max(0, Math.round(hours))} h` : `${Math.round(hours / 24)} days`;
}

/**
 * @param {{
 *   state: BuildState | null,
 *   hasAstroCache: boolean,
 *   fingerprint: Fingerprint,
 *   fullRebuildToken: string,
 *   now: Date,
 *   incrementalDisabled: boolean,
 * }} input
 * @returns {BuildDecision}
 */
export function decideBuild({ state, hasAstroCache, fingerprint, fullRebuildToken, now, incrementalDisabled }) {
  const reasons = [];
  if (incrementalDisabled) reasons.push('ASTRO_INCREMENTAL=0');
  if (!hasAstroCache) reasons.push('no Astro incremental build cache');
  if (!state) {
    reasons.push('no record of a previous successful build');
    return { mode: 'full', reasons };
  }
  if (state.version !== STATE_VERSION) {
    reasons.push(`build state is from wrapper version ${state.version}, this is ${STATE_VERSION}`);
    return { mode: 'full', reasons };
  }

  const changed = changedInputs(state.fingerprint, fingerprint);
  if (changed.length > 0) reasons.push(`inputs Astro does not track changed: ${changed.join(', ')}`);
  if (state.fullRebuildToken !== fullRebuildToken) {
    reasons.push(`the CMS asked for a full rebuild (full_rebuild_token ${state.fullRebuildToken} → ${fullRebuildToken})`);
  }
  const age = now.getTime() - Date.parse(state.lastFullBuildAt);
  // NaN (an unreadable date) fails the comparison and forces a full build.
  if (!(age < MAX_FULL_BUILD_AGE_MS)) {
    reasons.push(Number.isNaN(age) ? 'last full build date is unreadable' : `last full build was ${formatAge(age)} ago (limit 7 days)`);
  }

  if (reasons.length > 0) return { mode: 'full', reasons };
  return { mode: 'incremental', reasons: [`nothing forces a full build; last full build ${formatAge(age)} ago`] };
}

/**
 * State to record after a successful build.
 * @param {{ previous: BuildState | null, decision: BuildDecision, fingerprint: Fingerprint, fullRebuildToken: string, now: Date }} input
 * @returns {BuildState}
 */
export function nextState({ previous, decision, fingerprint, fullRebuildToken, now }) {
  const at = now.toISOString();
  return {
    version: STATE_VERSION,
    fingerprint,
    fullRebuildToken,
    lastFullBuildAt: decision.mode === 'full' || !previous ? at : previous.lastFullBuildAt,
    lastBuildAt: at,
    mode: decision.mode,
  };
}
