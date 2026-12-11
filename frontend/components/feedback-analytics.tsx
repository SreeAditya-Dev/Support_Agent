"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCwIcon, ReceiptTextIcon } from "lucide-react";

import {
  ApiError,
  getFeedbackAnalytics,
  type FeedbackAnalytics,
  type FeedbackBreakdownRow,
  type FeedbackWeekRow,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { TableSkeleton } from "@/components/skeletons";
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

type LoadState = "loading" | "ready" | "error";

function percent(rate: number | null): string {
  if (rate === null) return "—";
  return `${Math.round(rate * 100)}%`;
}

function reasonLabel(label: string): string {
  const spaced = label.replaceAll("_", " ");
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : spaced;
}

function RejectReasonBreakdown({
  rows,
  rejectTotal,
}: {
  rows: FeedbackBreakdownRow[];
  rejectTotal: number;
}) {
  const title = "By reject reason";

  if (rows.length === 0) {
    return (
      <div className="flex min-w-0 flex-col gap-2 rounded-xl border p-4">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          {title}
        </h3>
        <p className="text-sm text-muted-foreground">
          No rejections recorded in this window.
        </p>
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-xl border pt-4">
      <h3 className="px-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
      </h3>
      <Table>
        <TableCaption className="sr-only">
          {title} — reject counts and share of rejections in the window.
        </TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Reason</TableHead>
            <TableHead className="text-right">Count</TableHead>
            <TableHead className="hidden pr-4 text-right sm:table-cell">
              Share
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.label}>
              <TableCell className="pl-4">{reasonLabel(row.label)}</TableCell>
              <TableCell className="text-right tabular-nums text-muted-foreground">
                {row.count}
              </TableCell>
              <TableCell className="hidden pr-4 text-right tabular-nums text-muted-foreground sm:table-cell">
                {rejectTotal > 0
                  ? `${((row.count / rejectTotal) * 100).toFixed(0)}%`
                  : "—"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function WeeklyTrend({ rows }: { rows: FeedbackWeekRow[] }) {
  const title = "Weekly trend";

  if (rows.length === 0) {
    return (
      <div className="flex min-w-0 flex-col gap-2 rounded-xl border p-4">
        <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
          {title}
        </h3>
        <p className="text-sm text-muted-foreground">
          No feedback recorded in this window.
        </p>
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-xl border pt-4">
      <h3 className="px-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
      </h3>
      <Table>
        <TableCaption className="sr-only">
          {title} — accepts, edits, and rejects per week.
        </TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-4">Week</TableHead>
            <TableHead className="text-right">Accept</TableHead>
            <TableHead className="text-right">Edit</TableHead>
            <TableHead className="pr-4 text-right">Reject</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.week}>
              <TableCell className="pl-4 font-mono text-xs">{row.week}</TableCell>
              <TableCell className="text-right tabular-nums text-muted-foreground">
                {row.accept}
              </TableCell>
              <TableCell className="text-right tabular-nums text-muted-foreground">
                {row.edit}
              </TableCell>
              <TableCell className="pr-4 text-right tabular-nums text-muted-foreground">
                {row.reject}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * Suggestion feedback summary (PLAN §6.7 `/analytics/feedback`).
 */
export function FeedbackAnalyticsPanel({ windowFrom }: { windowFrom?: string }) {
  const [data, setData] = useState<FeedbackAnalytics | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setState("loading");
    setError(null);
    try {
      const result = await getFeedbackAnalytics({ from: windowFrom });
      setData(result);
      setState("ready");
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        setError("Your session expired. Sign in again.");
      } else if (cause instanceof ApiError && cause.status === 403) {
        setError("Only owners and agents can see feedback analytics.");
      } else if (cause instanceof ApiError) {
        setError(cause.message);
      } else {
        setError("Could not load feedback analytics.");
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
            <CardTitle>Suggestion feedback</CardTitle>
            <CardDescription>
              Every accept, edit, and reject recorded in the selected window.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void load()}
            disabled={state === "loading"}
            aria-label="Refresh feedback analytics"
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
            description={error ?? "Could not load feedback analytics."}
            onRetry={() => void load()}
          />
        )}

        {state === "ready" && data && data.total === 0 && (
          <Empty className="p-6 md:p-8">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <ReceiptTextIcon />
              </EmptyMedia>
              <EmptyTitle>No feedback yet</EmptyTitle>
              <EmptyDescription>
                Agents have not accepted, edited, or rejected any AI suggestions
                in this window.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        )}

        {state === "ready" && data && data.total > 0 && (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Total feedback
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {data.total.toLocaleString("en")}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Accept rate
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {percent(data.accept_rate)}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Edit rate
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {percent(data.edit_rate)}
                </p>
              </div>
              <div className="flex flex-col gap-0.5">
                <p className="text-[11px] tracking-wide text-muted-foreground uppercase">
                  Reject rate
                </p>
                <p className="text-lg font-semibold tabular-nums">
                  {percent(data.reject_rate)}
                </p>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <RejectReasonBreakdown
                rows={data.by_reason_code}
                rejectTotal={data.reject}
              />
              <WeeklyTrend rows={data.weekly} />
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
