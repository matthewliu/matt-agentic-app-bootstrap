/**
 * Builds the web and native themes from `tokens.ts`. Holds no design values.
 *
 * - Web: `webThemeCss()` returns the CSS variables for `:root` (light) and
 *   `:root.dark`. `src/app/+html.tsx` puts it in the static HTML head, so the
 *   first paint already has the right colors.
 * - iOS and Android: `nativeThemeVars[mode]` is a NativeWind `vars()` style.
 *   The root layout applies it, and every `bg-*` and `text-*` class reads it.
 */

import { DarkTheme, DefaultTheme, type Theme } from "expo-router/react-navigation";
import { vars } from "nativewind";

import { colorVariable, rgbChannels } from "./names";
import { tokens } from "./tokens";

export type Mode = "light" | "dark";

export function colorVariables(mode: Mode): Record<string, string> {
  return Object.fromEntries(
    Object.entries(tokens[mode]).map(([name, hex]) => [colorVariable(name), rgbChannels(hex)]),
  );
}

function declarations(mode: Mode): string {
  return Object.entries(colorVariables(mode))
    .map(([name, value]) => `${name}:${value};`)
    .join("");
}

export function webThemeCss(): string {
  return `:root{color-scheme:light;${declarations("light")}}:root.dark{color-scheme:dark;${declarations("dark")}}`;
}

export const nativeThemeVars = {
  light: vars(colorVariables("light")),
  dark: vars(colorVariables("dark")),
};

export const navigationTheme: Record<Mode, Theme> = {
  light: {
    ...DefaultTheme,
    colors: {
      ...DefaultTheme.colors,
      background: tokens.light.canvas,
      card: tokens.light.surface,
      border: tokens.light.border,
      primary: tokens.light.accent,
      text: tokens.light.ink,
      notification: tokens.light.danger,
    },
  },
  dark: {
    ...DarkTheme,
    colors: {
      ...DarkTheme.colors,
      background: tokens.dark.canvas,
      card: tokens.dark.surface,
      border: tokens.dark.border,
      primary: tokens.dark.accent,
      text: tokens.dark.ink,
      notification: tokens.dark.danger,
    },
  },
};
