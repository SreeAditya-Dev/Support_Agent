"use client";

import { cn } from "@/lib/utils";
import type { CapabilityRead } from "@/lib/api";

export type OverrideChoice = "inherit" | "grant" | "deny";

const CHOICES: ReadonlyArray<{ value: OverrideChoice; label: string }> = [
  { value: "inherit", label: "Inherit" },
  { value: "grant", label: "Allow" },
  { value: "deny", label: "Deny" },
];

function stateNote(inherited: boolean, value: OverrideChoice): string | null {
  if (inherited && value === "grant") return "Already allowed by role";
  if (!inherited && value === "deny") return "Already denied by role";
  if (inherited && value === "deny") return "Removes a role permission for this person";
  if (!inherited && value === "grant") return "Adds a permission beyond the role";
  return null;
}

/**
 * One capability row in the profile sheet's Controls tab (plan §7): tri-state
 * Inherit / Allow / Deny with the inherited value visible beside it. Deny always
 * wins server-side; the UI only expresses the intent.
 */
export function CapabilityToggle({
  capability,
  inherited,
  value,
  onChange,
  disabled = false,
}: {
  capability: CapabilityRead;
  inherited: boolean;
  value: OverrideChoice;
  onChange: (next: OverrideChoice) => void;
  disabled?: boolean;
}) {
  const note = stateNote(inherited, value);

  return (
    <div className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className="text-sm font-medium">{capability.label}</span>
          <span className="font-mono text-xs text-muted-foreground">
            {capability.key}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
          <span className="text-muted-foreground">
            Inherited from role:{" "}
            <span className="font-medium text-foreground">
              {inherited ? "allowed" : "not granted"}
            </span>
          </span>
          {note && <span className="text-muted-foreground">· {note}</span>}
        </div>
      </div>

      <div
        role="group"
        aria-label={`Override for ${capability.label}`}
        className="inline-flex shrink-0 overflow-hidden self-start rounded-md border bg-background sm:self-auto"
      >
        {CHOICES.map((choice) => {
          const active = value === choice.value;
          return (
            <button
              key={choice.value}
              type="button"
              aria-pressed={active}
              disabled={disabled}
              onClick={() => {
                if (!active) onChange(choice.value);
              }}
              className={cn(
                "h-11 border-r px-3 text-xs font-medium transition-colors last:border-r-0 focus-visible:z-10 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50",
                active
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              {choice.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
