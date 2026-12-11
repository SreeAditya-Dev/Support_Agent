"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCwIcon, ReceiptTextIcon } from "lucide-react";

import {
  ApiError,
  getCostAnalytics,
  type CostAnalytics,
  type CostBreakdownRow,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { TableSkeleton } from "@/components/skeletons";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Spinner } from "@/components/ui/spinner";
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";

type LoadState = "loading" | "ready" | "error";

/** Sub-cent spends are normal here, so plain dollars round to nothing useful. */
function usd(value: number): string {
  if (!Number.isFinite(value) || value === 0) return "$0.00";
  if (Math.abs(value) < 0.01) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(2)}`;
}

function tokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(value);
}

const PURPOSE_META: Record<string, { label: string; badge: string }> = {
  routing: {
    label: "Routing",
    badge:
      "border-blue-500/30 bg-blue-500/10 font-semibold text-blue-800 dark:text-blue-300",
  },
  embedding: {
    label: "Embedding",
    badge:
      "border-violet-500/30 bg-violet-500/10 font-semibold text-violet-800 dark:text-violet-300",
  },
  generation: {
    label: "Generation",
    badge: "border-primary/30 bg-primary/10 font-semibold text-[#cb3706] dark:text-primary",
  },
  groundedness: {
    label: "Groundedness",
    badge:
      "border-emerald-500/30 bg-emerald-500/10 font-semibold text-emerald-800 dark:text-emerald-300",
  },
  dedupe: {
    label: "Dedupe",
    badge:
      "border-amber-500/30 bg-amber-500/10 font-semibold text-amber-800 dark:text-amber-300",
  },
};

function Breakdown({
  title,
  rows,
  variant,
}: {
  title: string;
  rows: CostBreakdownRow[];
  variant: "purpose" | "model";
}) {
  if (rows.length === 0) {
    return (
      <div className="flex flex-col gap-2 rounded-xl border p-4">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          {title}
        </h3>
        <p className="text-sm text-muted-foreground">
          No calls recorded in this window.
        </p>
      </div>
    );
  }

  const total = rows.reduce((sum, row) => sum + row.cost_usd, 0);

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-xl border pt-4">
      <h3 className="px-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
      </h3>
      <Table>
        <TableCaption className="sr-only">
          {title} — calls, tokens, spend and share of the window.
        </TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">
              {variant === "purpose" ? "Purpose" : "Model"}
            </TableHead>
            <TableHead className="text-right">Calls</TableHead>
            <TableHead className="hidden text-right sm:table-cell">Tokens</TableHead>
            <TableHead className="text-right">Cost</TableHead>
            <TableHead className="hidden pr-4 text-right sm:table-cell">Share</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.label}>
              <TableCell className="max-w-36 pl-4 sm:max-w-48">
                {variant === "purpose" ? (
                  <Badge
                    variant="outline"
                    className={cn(
                      "font-normal",
                      PURPOSE_META[row.label]?.badge ??
                        "border-border bg-muted text-muted-foreground",
                    )}
                  >
                    {PURPOSE_META[row.label]?.label ?? row.label}
                  </Badge>
                ) : (
                  <span className="block truncate font-mono text-xs">
                    {row.label}
                  </span>
                )}
              </TableCell>
              <TableCell className="text-right tabular-nums text-muted-foreground">
                {row.calls}
              </TableCell>
              <TableCell className="hidden text-right tabular-nums text-muted-foreground sm:table-cell">
                {tokens(row.input_tokens + row.output_tokens)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {usd(row.cost_usd)}
              </TableCell>
              <TableCell className="hidden pr-4 text-right tabular-nums text-muted-foreground sm:table-cell">
                {total > 0 ? `${((row.cost_usd / total) * 100).toFixed(0)}%` : "—"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * Cost ledger summary (PLAN §8 `/analytics/costs`).
 *
 * Reads the `model_calls` table, so it only reflects purposes that are wired to
 * the ledger. Routing, embeddings, drafts and groundedness checks all record
 * now; anything new that calls a model must record too or it will not appear
 * here.
 */
export function CostAnalyticsPanel({ windowFrom }: { windowFrom?: string }) {
  const [data, setData] = useState<CostAnalytics | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setState("loading");
    setError(null);
    try {
      const result = await getCostAnalytics({ from: windowFrom });
      setData(result);
      setState("ready");
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        setError("Your session expired. Sign in again.");
      } else if (cause instanceof ApiError && cause.status === 403) {
        setError("Only owners and agents can see cost analytics.");
      } else if (cause instanceof ApiError) {
        setError(cause.message);
      } else {
        setError("Could not load cost analytics.");
      }
      setState("error");
    }
  }, [windowFrom]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>Model spend</CardTitle>
            <CardDescription>
              Every recorded model call in the selected window.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void load()}
            disabled={state === "loading"}
            aria-label="Refresh cost analytics"
          >
            {state === "loading" ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <RefreshCwIcon data-icon="inline-start" />
            )}
            Refresh
          </Button>
        </div>
      </CardHeader>

      <CardContent aria-live="polite" aria-busy={state === "loading"}>
        {state === "loading" && <TableSkeleton rows={3} />}

        {state === "error" && (
          <ErrorAlert
            description={error ?? "Could not load cost analytics."}
            onRetry={() => void load()}
          />
        )}

        {state === "ready" && data && data.total_calls === 0 && (
          <Empty className="p-6 md:p-8">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <ReceiptTextIcon />
              </EmptyMedia>
              <EmptyTitle>No model calls</EmptyTitle>
              <EmptyDescription>
                Routing ran, but nothing recorded a call — check that the ledger
                is wired for the providers you use.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        )}

        {state === "ready" && data && data.total_calls > 0 && (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Total spend
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {usd(data.total_cost_usd)}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Per ticket
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {data.cost_per_ticket === null
                    ? "—"
                    : usd(data.cost_per_ticket)}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Calls
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {data.total_calls.toLocaleString("en")}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Tickets billed
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {data.tickets_with_calls.toLocaleString("en")}
                </p>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <Breakdown title="By purpose" rows={data.by_purpose} variant="purpose" />
              <Breakdown title="By model" rows={data.by_model} variant="model" />
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
