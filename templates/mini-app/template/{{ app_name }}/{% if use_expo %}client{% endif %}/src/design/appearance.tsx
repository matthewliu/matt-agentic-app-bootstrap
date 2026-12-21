/**
 * Light, dark, or system appearance.
 *
 * `useAppearance()` returns `{ preference, resolved, setPreference }`.
 * The choice is saved on the device (AsyncStorage) or in the browser
 * (`localStorage` key `appearance`). It is a display setting, not auth state.
 * On the web, an inline script in `src/app/+html.tsx` applies the saved
 * choice before the first paint.
 */

import { useColorScheme } from "nativewind";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { useColorScheme as useSystemColorScheme } from "react-native";

import { readPreference, writePreference } from "./appearance-store";
import type { Mode } from "./theme";

export type Preference = "light" | "dark" | "system";

export const PREFERENCES: readonly Preference[] = ["system", "light", "dark"];

export function isPreference(value: unknown): value is Preference {
  return value === "light" || value === "dark" || value === "system";
}

type AppearanceValue = {
  preference: Preference;
  resolved: Mode;
  setPreference: (next: Preference) => void;
};

const AppearanceContext = createContext<AppearanceValue | null>(null);

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const { setColorScheme } = useColorScheme();
  const [preference, setStored] = useState<Preference>("system");

  useEffect(() => {
    let active = true;
    void readPreference().then((saved) => {
      if (!active || !saved) return;
      setStored(saved);
      setColorScheme(saved);
    });
    return () => {
      active = false;
    };
  }, [setColorScheme]);

  const setPreference = useCallback(
    (next: Preference) => {
      setStored(next);
      setColorScheme(next);
      void writePreference(next);
    },
    [setColorScheme],
  );

  // NativeWind's scheme can lag the browser on the web, so "system" reads
  // the platform setting (`prefers-color-scheme` on the web) directly.
  const system = useSystemColorScheme();
  const resolved: Mode =
    preference === "system" ? (system === "dark" ? "dark" : "light") : preference;

  const value = useMemo(
    () => ({ preference, resolved, setPreference }),
    [preference, resolved, setPreference],
  );

  return <AppearanceContext.Provider value={value}>{children}</AppearanceContext.Provider>;
}

export function useAppearance(): AppearanceValue {
  const value = useContext(AppearanceContext);
  if (!value) throw new Error("useAppearance must be used inside AppearanceProvider");
  return value;
}
