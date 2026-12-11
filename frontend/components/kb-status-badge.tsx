import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleXIcon,
  type LucideIcon,
} from "lucide-react";

import type { KbDocumentStatus } from "@/lib/api";
import { Badge } from "@/components/ui/badge";

const STATUS_META: Record<
  KbDocumentStatus,
  { label: string; icon: LucideIcon; variant: "default" | "secondary" | "destructive" }
> = {
  ready: { label: "Ready", icon: CircleCheckIcon, variant: "default" },
  pending: { label: "Pending", icon: CircleDashedIcon, variant: "secondary" },
  failed: { label: "Failed", icon: CircleXIcon, variant: "destructive" },
};

export function KbStatusBadge({
  status,
  className,
}: {
  status: KbDocumentStatus;
  className?: string;
}) {
  const meta = STATUS_META[status];
  const Icon = meta.icon;

  return (
    <Badge variant={meta.variant} className={className}>
      <Icon data-icon="inline-start" />
      {meta.label}
    </Badge>
  );
}
