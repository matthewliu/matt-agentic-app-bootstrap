/**
 * Pure helpers shared by `tailwind.config.ts` and `theme.ts`. This file
 * imports nothing, because Tailwind loads it outside the app bundle.
 */

/** `onAccent` becomes `on-accent`. Digits stay attached: `ink2` stays `ink2`. */
export function kebab(name: string): string {
  return name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
}

/** The CSS variable for a color token: `--color-on-accent`. */
export function colorVariable(name: string): string {
  return `--color-${kebab(name)}`;
}

/** A six-digit hex color becomes `R G B` channels, the form `rgb(var(...) / <alpha-value>)` needs. */
export function rgbChannels(hex: string): string {
  const digits = /^#([0-9a-f]{6})$/i.exec(hex)?.[1];
  if (!digits) throw new Error(`Use a six-digit hex color in tokens.ts, got ${hex}`);
  const value = parseInt(digits, 16);
  return [value >> 16, (value >> 8) & 255, value & 255].join(" ");
}
