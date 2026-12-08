/**
 * Shared utility-class strings so every surface keeps the same dark theme.
 * Palette comes exclusively from `app/globals.css`:
 * surface, surface-2, ink, ink-soft, line, primary.
 */
import { cn } from "@/lib/utils";

export const card = "rounded-xl border border-line bg-surface-2";

export const input =
  "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-soft/60 outline-none transition-colors focus:border-primary focus-visible:ring-2 focus-visible:ring-primary/40";

export const select = cn(input, "pr-8");

export const label = "mb-1 block text-xs font-medium tracking-wide text-ink-soft";

const buttonBase =
  "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60 disabled:cursor-not-allowed disabled:opacity-50";

export const buttonPrimary = cn(
  buttonBase,
  "bg-primary text-surface hover:bg-primary/90",
);

export const buttonGhost = cn(
  buttonBase,
  "border border-line bg-surface text-ink-soft hover:border-primary/40 hover:text-ink",
);

export const buttonDanger = cn(
  buttonBase,
  "border border-red-400/40 bg-transparent text-red-400 hover:bg-red-400/10",
);

export const buttonSubtle = cn(
  buttonBase,
  "px-2 py-1 text-xs text-primary hover:text-ink",
);

export const badge =
  "inline-flex shrink-0 items-center rounded-md border px-2 py-0.5 text-[11px] font-medium tracking-wide capitalize";

export const muted = "text-sm text-ink-soft";
