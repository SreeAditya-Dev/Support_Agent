import type { KbDocumentStatus } from "@/lib/api";
import { badge } from "@/lib/classes";
import { cn } from "@/lib/utils";

const STATUS_STYLES: Record<KbDocumentStatus, string> = {
  ready: "border-primary/40 bg-primary/10 text-primary",
  pending: "border-line bg-surface text-ink-soft",
  failed: "border-red-400/40 bg-red-400/10 text-red-400",
};

export function KbStatusBadge({
  status,
  className,
}: {
  status: KbDocumentStatus;
  className?: string;
}) {
  return (
    <span className={cn(badge, STATUS_STYLES[status], className)}>{status}</span>
  );
}
