import type { BudgetState } from "@/lib/api";

import { StatusDot } from "@/components/status-dot";
import { Progress } from "@/components/ui/progress";
import { cn } from "@/lib/utils";

const usdFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatUsd(value: number): string {
  return usdFormatter.format(value);
}

function modeLabel(mode: string): string {
  if (mode === "block") return "Block at limit";
  if (mode === "warn") return "Warn at limit";
  return "Enforcement off";
}

/**
 * Month-to-date spend against the org budget (plan §10.2). Costs use
 * tabular-nums and state is always dot + text.
 */
export function BudgetMeter({
  budget,
  className,
}: {
  budget: BudgetState;
  className?: string;
}) {
  const percent = Math.min(100, Math.max(0, budget.percent_used));
  const rounded = Math.round(budget.percent_used);

  return (
    <div className={cn("flex flex-col gap-3", className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm font-medium">Monthly budget</p>
        <p className="text-sm tabular-nums text-muted-foreground">
          <span className="font-medium text-foreground">
            {formatUsd(budget.spent_usd)}
          </span>{" "}
          of {formatUsd(budget.limit_usd)}
        </p>
      </div>
      <Progress
        value={percent}
        aria-label="Monthly budget used"
        className={cn(
          budget.exceeded && "bg-destructive/20 [&>div]:bg-destructive",
          !budget.exceeded &&
            budget.warning &&
            "bg-amber-500/20 [&>div]:bg-amber-500",
        )}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        {budget.exceeded ? (
          <StatusDot
            tone="danger"
            label={`Budget exceeded · ${formatUsd(budget.spent_usd)} spent`}
          />
        ) : budget.warning ? (
          <StatusDot tone="warning" label={`${rounded}% used`} />
        ) : (
          <StatusDot tone="success" label={`${rounded}% used`} />
        )}
        <span className="text-xs tabular-nums text-muted-foreground">
          {budget.remaining_usd >= 0
            ? `${formatUsd(budget.remaining_usd)} remaining`
            : `${formatUsd(Math.abs(budget.remaining_usd))} over`}{" "}
          · {modeLabel(budget.mode)}
        </span>
      </div>
    </div>
  );
}
