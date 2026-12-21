/**
 * The native credential lives only in the device secure store (Keychain on
 * iOS, Keystore-backed storage on Android), readable only while the device is
 * unlocked and never synced to another device. The web build never imports
 * this file.
 */

import * as SecureStore from "expo-secure-store";

import { isMobileToken } from "./native-flow";

const KEY = "session";
const OPTIONS = { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY };

export type StoredSession = { accessToken: string; origin: string };

export async function readStoredSession(origin: string): Promise<StoredSession | null> {
  const raw = await SecureStore.getItemAsync(KEY, OPTIONS);
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<StoredSession>;
    if (isMobileToken(value.accessToken) && value.origin === origin) {
      return { accessToken: value.accessToken, origin };
    }
  } catch {
    // Fall through: a damaged value is removed.
  }
  await clearStoredSession();
  return null;
}

export async function writeStoredSession(session: StoredSession): Promise<void> {
  await SecureStore.setItemAsync(KEY, JSON.stringify(session), OPTIONS);
}

export async function clearStoredSession(): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(KEY, OPTIONS);
  } catch {
    // Overwrite when delete fails, so no credential stays readable.
    await SecureStore.setItemAsync(KEY, "", OPTIONS);
  }
}
