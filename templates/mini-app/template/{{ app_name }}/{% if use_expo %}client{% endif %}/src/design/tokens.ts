/**
 * Design tokens: the one source for this app's visual language.
 *
 * Change a value here to change it on the web, iOS, and Android.
 * - `src/design/theme.ts` turns each color into a CSS variable
 *   (`--color-<kebab-case name>`) for the web and into NativeWind `vars()`
 *   for iOS and Android.
 * - `tailwind.config.ts` turns the keys into classes: `bg-canvas`,
 *   `text-ink`, `text-on-accent`, `p-md`, `rounded-lg`, `shadow-sm`.
 *
 * Components use the classes. They never hold a hex color, a pixel size, a
 * radius, a shadow, or a duration. A theme recipe replaces this file or
 * re-exports a theme from `src/themes/<theme>/tokens.ts`. Keep the key names:
 * the component kit and the theme recipes read them. See DESIGN.md.
 */

/** Colors that change between light mode and dark mode (hex values). */
export type ColorTokens = {
  canvas: string; // page background
  surface: string; // cards, panels, inputs
  sunken: string; // hover and selected rows, wells
  border: string;
  ink: string; // body text
  ink2: string; // secondary text
  muted: string; // hints; keep at least 4.5:1 contrast with canvas
  accent: string;
  onAccent: string; // text on an accent background
  success: string;
  warning: string;
  danger: string;
  info: string;
  focus: string; // keyboard focus ring
  // The Google sign-in button follows Google's brand rules in both modes.
  signinBg: string;
  signinInk: string;
  signinBorder: string;
  // Theme recipes may add more color keys.
  [extra: string]: string;
};

export const tokens = {
  light: {
    canvas: "#fafafa",
    surface: "#ffffff",
    sunken: "#f4f4f5",
    border: "#e4e4e7",
    ink: "#18181b",
    ink2: "#52525b",
    muted: "#6b6b76",
    accent: "#4f46e5",
    onAccent: "#ffffff",
    success: "#15803d",
    warning: "#b45309",
    danger: "#dc2626",
    info: "#2563eb",
    focus: "#4f46e5",
    signinBg: "#ffffff",
    signinInk: "#1f1f1f",
    signinBorder: "#747775",
  } satisfies ColorTokens,
  dark: {
    canvas: "#0a0a0f",
    surface: "#12121a",
    sunken: "#1a1a25",
    border: "#2a2a3e",
    ink: "#f0f0f5",
    ink2: "#b4b4c6",
    muted: "#8a8aa0",
    // White text on the accent keeps at least 4.5:1 contrast.
    accent: "#5b5bf0",
    onAccent: "#ffffff",
    success: "#22c55e",
    warning: "#f59e0b",
    danger: "#f87171",
    info: "#60a5fa",
    focus: "#a5b4fc",
    signinBg: "#ffffff",
    signinInk: "#1f1f1f",
    signinBorder: "#747775",
  } satisfies ColorTokens,
  /** Corner radii in px. */
  radius: { sm: 6, md: 12, lg: 16 },
  /** Spacing steps in px. Tailwind's numeric steps (`p-4`) still work. */
  space: { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 },
  /** Font family names. `null` uses the system font. Self-host any font you add. */
  font: { head: null, body: null, mono: null } as Record<"head" | "body" | "mono", string | null>,
  /** Durations in ms. Reduced motion turns animation off. */
  motion: { fast: 120, base: 200, slow: 320 },
  /** Minimum widths in px: phone below `md`, tablet from `md`, desktop from `lg`. */
  breakpoints: { md: 768, lg: 1024 },
  /** CSS box-shadow values. React Native 0.88 accepts them as `boxShadow`. */
  shadow: {
    sm: "0 1px 2px rgba(0, 0, 0, 0.08)",
    md: "0 4px 12px rgba(0, 0, 0, 0.12)",
  },
};

export type Tokens = typeof tokens;
export type ColorName = keyof typeof tokens.light;
