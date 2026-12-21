/**
 * Web: the appearance choice lives in `localStorage` under `appearance`.
 * This is the only key the web client writes. The inline script in
 * `src/app/+html.tsx` reads the same key before the first paint.
 */

import type { Preference } from "./appearance";

export const APPEARANCE_KEY = "appearance";

export async function readPreference(): Promise<Preference | null> {
  try {
    const value = window.localStorage.getItem(APPEARANCE_KEY);
    return value === "light" || value === "dark" || value === "system" ? value : null;
  } catch {
    return null;
  }
}

export async function writePreference(value: Preference): Promise<void> {
  try {
    window.localStorage.setItem(APPEARANCE_KEY, value);
  } catch {
    // Private mode or blocked storage: the choice still applies for this visit.
  }
}
