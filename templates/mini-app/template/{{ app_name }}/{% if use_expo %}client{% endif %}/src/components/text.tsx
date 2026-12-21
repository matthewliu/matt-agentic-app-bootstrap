import { createContext, useContext } from "react";
import { Text as NativeText, type TextProps as NativeTextProps } from "react-native";

import { cn } from "@/lib/utils";

/** Lets a parent (a button) set the classes of the text inside it. */
export const TextClassContext = createContext<string | undefined>(undefined);

const VARIANTS = {
  h1: "font-head text-3xl font-bold text-ink md:text-4xl",
  h2: "font-head text-xl font-semibold text-ink",
  body: "font-body text-base text-ink",
  muted: "font-body text-base text-muted",
  small: "font-body text-sm text-ink2",
} as const;

type Variant = keyof typeof VARIANTS;

type TextProps = NativeTextProps & { variant?: Variant; className?: string };

/**
 * Text with a type style from the tokens. `h1` and `h2` render real `h1`
 * and `h2` elements on the web (role and level), so headings are in the
 * static HTML for search engines and screen readers.
 */
export function Text({ variant = "body", className, ...props }: TextProps) {
  const inherited = useContext(TextClassContext);
  const heading = variant === "h1" ? 1 : variant === "h2" ? 2 : undefined;
  return (
    <NativeText
      role={heading ? "heading" : undefined}
      aria-level={heading}
      className={cn(VARIANTS[variant], inherited, className)}
      {...props}
    />
  );
}
