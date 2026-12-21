import * as ToggleGroup from "@rn-primitives/toggle-group";

import { Text } from "@/components/text";
import { isPreference, PREFERENCES, useAppearance, type Preference } from "@/design/appearance";
import { cn } from "@/lib/utils";

const LABELS: Record<Preference, string> = { system: "System", light: "Light", dark: "Dark" };

/**
 * iOS and Android: System, light, or dark as a radio group (the primitive
 * gives each item the `radio` role and its checked state). The web uses
 * appearance-toggle.web.tsx.
 */
export function AppearanceToggle() {
  const { preference, setPreference } = useAppearance();
  return (
    <ToggleGroup.Root
      type="single"
      value={preference}
      onValueChange={(value) => {
        // A single-choice group sends undefined when the active item is pressed again.
        if (isPreference(value)) setPreference(value);
      }}
      aria-label="Appearance"
      className="flex-row rounded-md border border-border bg-surface p-xs"
    >
      {PREFERENCES.map((option) => (
        <ToggleGroup.Item
          key={option}
          value={option}
          aria-label={`${LABELS[option]} appearance`}
          className={cn("min-h-11 justify-center rounded-sm px-md", preference === option && "bg-sunken")}
        >
          <Text variant="small" className={cn(preference === option && "font-semibold text-ink")}>
            {LABELS[option]}
          </Text>
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}
