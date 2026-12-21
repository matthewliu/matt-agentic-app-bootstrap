/** iOS and Android: the appearance choice lives in AsyncStorage. */

import AsyncStorage from "@react-native-async-storage/async-storage";

import type { Preference } from "./appearance";

export const APPEARANCE_KEY = "appearance";

export async function readPreference(): Promise<Preference | null> {
  try {
    const value = await AsyncStorage.getItem(APPEARANCE_KEY);
    return value === "light" || value === "dark" || value === "system" ? value : null;
  } catch {
    return null;
  }
}

export async function writePreference(value: Preference): Promise<void> {
  try {
    await AsyncStorage.setItem(APPEARANCE_KEY, value);
  } catch {
    // The choice still applies for this session.
  }
}
