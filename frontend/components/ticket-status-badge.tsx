import { cn } from "@/lib/utils";

import type { TicketStatus } from "@/lib/api";

import { badge } from "@/lib/classes";

const STATUS_STYLES: Record<TicketStatus, string> = {
  new: "border-primary/40 bg-primary/10 text-primary",
  open: "border-primary/40 bg-primary/10 text-primary",
  pending: "border-line bg-surface text-ink-soft",
  resolved: "border-line bg-surface text-ink-soft",
  closed: "border-line bg-surface text-ink-soft",
  escalated: "border-red-400/40 bg-red-400/10 text-red-400",
};

export function TicketStatusBadge({
  status,
  className,
}: {
  status: TicketStatus;
  className?: string;
}) {
  return (
    <span className={cn(badge, STATUS_STYLES[status], className)}>{status}</span>
  );
}
