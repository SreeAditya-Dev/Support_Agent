import {
  CheckIcon,
  CircleDashedIcon,
  FlagIcon,
  InboxIcon,
  FolderClosedIcon,
  HourglassIcon,
  type LucideIcon,
} from "lucide-react";

import type { TicketStatus } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const STATUS_META: Record<
  TicketStatus,
  { label: string; icon: LucideIcon; className: string }
> = {
  new: {
    label: "New",
    icon: InboxIcon,
    className: "border-primary/30 bg-accent text-accent-foreground",
  },
  open: {
    label: "Open",
    icon: CircleDashedIcon,
    className: "border-chart-4/30 bg-chart-4/10 text-chart-4",
  },
  pending: {
    label: "Pending",
    icon: HourglassIcon,
    className: "bg-secondary text-secondary-foreground",
  },
  resolved: {
    label: "Resolved",
    icon: CheckIcon,
    className: "bg-secondary text-secondary-foreground",
  },
  escalated: {
    label: "Escalated",
    icon: FlagIcon,
    className: "",
  },
  closed: {
    label: "Closed",
    icon: FolderClosedIcon,
    className: "bg-muted text-muted-foreground",
  },
};

export function TicketStatusBadge({
  status,
  className,
}: {
  status: TicketStatus;
  className?: string;
}) {
  const meta = STATUS_META[status];
  const Icon = meta.icon;

  return (
    <Badge
      variant={status === "escalated" ? "destructive" : "outline"}
      className={cn(meta.className, className)}
    >
      <Icon data-icon="inline-start" />
      {meta.label}
    </Badge>
  );
}
