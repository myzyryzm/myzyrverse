import type { RunState } from "./types";

/**
 * Gate edits not yet sent with Resume (proposal decisions and notes, edited text, ledger rows…), kept in
 * the browser per run so they survive switching runs and reloading the page.
 *
 * They are tied to the checkpoint they were made against. Once the run's state changes (Resume, Regenerate,
 * a command that edits the run), the saved edits no longer match it and are dropped instead of restored.
 */
const PREFIX = "unsent-edits:";

const paused = (s: RunState | null): s is RunState => !!s && !s.running && s.next.length > 0 && !!s.checkpoint;

export function loadUnsent<T extends object>(s: RunState | null): Partial<T> {
  if (!paused(s)) return {};
  try {
    const saved = JSON.parse(localStorage.getItem(PREFIX + s.meta.id) ?? "null");
    if (saved?.checkpoint === s.checkpoint && saved.edits) return saved.edits;
  } catch { /* unreadable: treat as nothing saved */ }
  return {};
}

/** Save the run's unsent edits, or forget them when there are none or the run is no longer paused. */
export function saveUnsent(s: RunState, edits: object | null): void {
  try {
    if (edits && paused(s)) localStorage.setItem(PREFIX + s.meta.id, JSON.stringify({ checkpoint: s.checkpoint, edits }));
    else localStorage.removeItem(PREFIX + s.meta.id);
  } catch { /* storage full or unavailable: the edits stay in memory only */ }
}

/** Forget edits saved for runs that no longer exist. */
export function pruneUnsent(runIds: string[]): void {
  try {
    const keep = new Set(runIds.map((id) => PREFIX + id));
    Object.keys(localStorage).filter((k) => k.startsWith(PREFIX) && !keep.has(k)).forEach((k) => localStorage.removeItem(k));
  } catch { /* storage unavailable */ }
}
