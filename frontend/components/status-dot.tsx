import { cn } from "@/lib/utils";

export type StatusTone = "success" | "muted" | "warning" | "danger";

const TONE_CLASSES: Record<StatusTone, string> = {
  success: "bg-emerald-500",
  muted: "bg-muted-foreground/40",
  warning: "bg-amber-500",
  danger: "bg-destructive",
};

/** Status is always dot + text — never color alone (plan §10.3). */
export function StatusDot({ tone, label }: { tone: StatusTone; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-sm">
      <span
        aria-hidden="true"
        className={cn("size-2 shrink-0 rounded-full", TONE_CLASSES[tone])}
      />
      <span>{label}</span>
    </span>
  );
}
