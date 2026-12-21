import * as Slot from "@rn-primitives/slot";
import { cva, type VariantProps } from "class-variance-authority";
import { Platform, Pressable, type PressableProps } from "react-native";

import { TextClassContext } from "@/components/text";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  cn(
    "min-h-11 flex-row items-center justify-center gap-sm rounded-md px-lg",
    Platform.select({
      web: "outline-none transition-colors duration-fast focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 focus-visible:ring-offset-canvas disabled:cursor-not-allowed",
    }),
  ),
  {
    variants: {
      variant: {
        primary: cn("bg-accent shadow-sm active:opacity-90", Platform.select({ web: "hover:opacity-90" })),
        secondary: cn("border border-border bg-surface active:bg-sunken", Platform.select({ web: "hover:bg-sunken" })),
        ghost: cn("active:bg-sunken", Platform.select({ web: "hover:bg-sunken" })),
      },
    },
    defaultVariants: { variant: "primary" },
  },
);

const buttonTextVariants = cva("font-body text-base font-medium", {
  variants: {
    variant: {
      primary: "text-on-accent",
      secondary: "text-ink",
      ghost: "text-ink",
    },
  },
  defaultVariants: { variant: "primary" },
});

type ButtonProps = PressableProps &
  VariantProps<typeof buttonVariants> & {
    className?: string;
    /** Render the child (for example an Expo Router `Link`) as the button. */
    asChild?: boolean;
  };

/**
 * A button with a 44 px minimum target, a visible keyboard focus ring on the
 * web, and the `button` role. Put a `Text` inside it.
 */
export function Button({ className, variant, asChild, disabled, ...props }: ButtonProps) {
  const Component = asChild ? Slot.Pressable : Pressable;
  return (
    <TextClassContext.Provider value={buttonTextVariants({ variant })}>
      <Component
        role="button"
        aria-disabled={disabled ?? undefined}
        disabled={disabled}
        className={cn(disabled && "opacity-50", buttonVariants({ variant }), className)}
        {...props}
      />
    </TextClassContext.Provider>
  );
}
