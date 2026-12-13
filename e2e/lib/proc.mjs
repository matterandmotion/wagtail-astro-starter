// @ts-check
// Memory of a process tree, read from /proc (Linux only; the benchmark is
// not meant for other systems).
import { readdirSync, readFileSync } from 'node:fs';

const PAGE_SIZE = 4096;

/** pid → parent pid for every process we may read. */
function parents() {
  const map = new Map();
  for (const name of readdirSync('/proc')) {
    if (!/^\d+$/.test(name)) continue;
    try {
      // The command name (2nd field) is in parentheses and may contain spaces.
      const stat = readFileSync(`/proc/${name}/stat`, 'utf8');
      const fields = stat.slice(stat.lastIndexOf(')') + 2).split(' ');
      map.set(Number(name), Number(fields[1]));
    } catch {
      // the process ended meanwhile
    }
  }
  return map;
}

/** `root` and all its descendants. */
export function processTree(/** @type {number} */ root) {
  const parentOf = parents();
  const tree = new Set([root]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const [pid, parent] of parentOf) {
      if (!tree.has(pid) && tree.has(parent)) {
        tree.add(pid);
        grew = true;
      }
    }
  }
  return [...tree];
}

function readStatus(/** @type {number} */ pid, /** @type {string} */ field) {
  try {
    const match = new RegExp(`^${field}:\\s+(\\d+) kB`, 'm').exec(readFileSync(`/proc/${pid}/status`, 'utf8'));
    return match ? Number(match[1]) * 1024 : 0;
  } catch {
    return 0;
  }
}

/** Resident memory of the whole tree and of its largest process right now, in bytes. */
export function treeRss(/** @type {number} */ root) {
  let total = 0;
  let largest = 0;
  for (const pid of processTree(root)) {
    try {
      const rss = Number(readFileSync(`/proc/${pid}/statm`, 'utf8').split(' ')[1]) * PAGE_SIZE;
      total += rss;
      largest = Math.max(largest, rss);
    } catch {
      // ended meanwhile
    }
  }
  return { total, largest };
}

/** The largest peak resident size (VmHWM) of any single process in the tree, in bytes. */
export function largestPeak(/** @type {number} */ root) {
  return Math.max(0, ...processTree(root).map((pid) => readStatus(pid, 'VmHWM')));
}

/**
 * Samples the tree's resident memory until stopped. The total counts memory
 * shared between processes more than once, so it is an upper bound.
 * @returns {{ stop: () => { total: number, largest: number } }} peaks in bytes
 */
export function sampleTree(/** @type {number} */ root, intervalMs = 100) {
  const peak = { total: 0, largest: 0 };
  const sample = () => {
    const now = treeRss(root);
    peak.total = Math.max(peak.total, now.total);
    peak.largest = Math.max(peak.largest, now.largest);
  };
  sample();
  const timer = setInterval(sample, intervalMs);
  return {
    stop() {
      clearInterval(timer);
      return peak;
    },
  };
}

export const mib = (/** @type {number} */ bytes) => `${Math.round(bytes / 1024 / 1024)} MiB`;
