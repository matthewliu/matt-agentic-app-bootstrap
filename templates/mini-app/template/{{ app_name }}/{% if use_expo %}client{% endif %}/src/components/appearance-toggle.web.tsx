import { isPreference, PREFERENCES, useAppearance, type Preference } from "@/design/appearance";
import { cn } from "@/lib/utils";

const LABELS: Record<Preference, string> = { system: "System", light: "Light", dark: "Dark" };

/**
 * Web: System, light, or dark as native radio inputs in a fieldset.
 *
 * The browser gives the radio keyboard pattern: Tab enters the group, arrow
 * keys move and select, and Space selects. The toggle-group primitive does
 * not, because its key handling does not reach the elements React Native Web
 * renders. iOS and Android use appearance-toggle.tsx.
 */
export function AppearanceToggle() {
  const { preference, setPreference } = useAppearance();
  return (
    <fieldset className="m-0 flex flex-row rounded-md border border-border bg-surface p-xs">
      <legend className="sr-only">Appearance</legend>
      {PREFERENCES.map((option) => (
        <label
          key={option}
          className={cn(
            "flex min-h-11 cursor-pointer items-center rounded-sm px-md font-body text-sm text-ink2",
            "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus",
            preference === option && "bg-sunken font-semibold text-ink",
          )}
        >
          <input
            type="radio"
            name="appearance"
            value={option}
            checked={preference === option}
            onChange={(event) => {
              if (isPreference(event.target.value)) setPreference(event.target.value);
            }}
            className="sr-only"
          />
          {LABELS[option]}
        </label>
      ))}
    </fieldset>
  );
}
