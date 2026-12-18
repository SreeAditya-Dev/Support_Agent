import { Badge } from "@/components/ui/badge";
import type { ModelBinding } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Pricing and calibration warnings from the API's boolean flags — the UI never
 * keeps its own price table or calibration rule (plan §8.6, §8.7).
 */
export function BindingBadges({
  binding,
  className,
}: {
  binding: Pick<ModelBinding, "priced" | "calibrated">;
  className?: string;
}) {
  if (binding.priced && binding.calibrated) return null;
  return (
    <span className={cn("inline-flex flex-wrap items-center gap-1", className)}>
      {!binding.calibrated && (
        <Badge
          variant="outline"
          title="Auto-routing is capped at review until a calibrated Decision model is bound."
          className="border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300"
        >
          Uncalibrated
        </Badge>
      )}
      {!binding.priced && (
        <Badge
          variant="secondary"
          title="No price override or built-in price applies; spend reads $0.00."
          className="text-muted-foreground"
        >
          Unpriced
        </Badge>
      )}
    </span>
  );
}
