/**
 * Tailwind classes for the web, iOS, and Android (NativeWind).
 *
 * Every value comes from `src/design/tokens.ts`. Do not add design values
 * here. A color class reads its CSS variable, so light and dark mode and a
 * theme recipe change it without a rebuild of this file.
 */

import type { Config } from "tailwindcss";

import { colorVariable, kebab } from "./src/design/names";
import { tokens } from "./src/design/tokens";

const px = (values: Record<string, number>) =>
  Object.fromEntries(Object.entries(values).map(([key, value]) => [key, `${value}px`]));

const ms = (values: Record<string, number>) =>
  Object.fromEntries(Object.entries(values).map(([key, value]) => [key, `${value}ms`]));

const SYSTEM_FONT = ["system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"];
const SYSTEM_MONO = ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"];

const family = (name: string | null, fallback: string[]) => (name ? [name, ...fallback] : fallback);

export default {
  darkMode: "class",
  content: ["./src/**/*.{ts,tsx}"],
  presets: [require("nativewind/preset")],
  theme: {
    extend: {
      colors: Object.fromEntries(
        Object.keys(tokens.light).map((name) => [
          kebab(name),
          `rgb(var(${colorVariable(name)}) / <alpha-value>)`,
        ]),
      ),
      spacing: px(tokens.space),
      borderRadius: px(tokens.radius),
      fontFamily: {
        head: family(tokens.font.head, SYSTEM_FONT),
        body: family(tokens.font.body, SYSTEM_FONT),
        mono: family(tokens.font.mono, SYSTEM_MONO),
      },
      transitionDuration: ms(tokens.motion),
      screens: px(tokens.breakpoints),
      boxShadow: tokens.shadow,
    },
  },
  future: {
    hoverOnlyWhenSupported: true,
  },
} satisfies Config;
