"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { RefreshCwIcon, RouteIcon } from "lucide-react";

import {
  ApiError,
  getRoutingAnalytics,
  type RoutingAnalytics,
  type RoutingBand,
} from "@/lib/api";
import { CostAnalyticsPanel } from "@/components/cost-analytics";
import { FeedbackAnalyticsPanel } from "@/components/feedback-analytics";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField } from "@/components/form-fields";
import { StatsSkeleton, TableSkeleton } from "@/components/skeletons";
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

/** `all` sends no bounds; the rest resolve to an ISO lower bound at request time. */
type WindowPreset = "24h" | "7d" | "30d" | "all";

const WINDOW_OPTIONS: Array<{ value: WindowPreset; label: string }> = [
  { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "all", label: "All time" },
];

const WINDOW_MS: Record<Exclude<WindowPreset, "all">, number> = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
  "30d": 30 * 24 * 60 * 60 * 1000,
};

/** Chart tokens rather than raw palette classes so both themes stay in sync. */
const BAND_META: Record<
  RoutingBand,
  { label: string; hint: string; bar: string }
> = {
  auto: {
    label: "Auto-routed",
    hint: "confidence ≥ 0.70 and a clear margin",
    bar: "bg-chart-1",
  },
  review: {
    label: "Needs review",
    hint: "confidence between 0.50 and 0.70",
    bar: "bg-chart-3",
  },
  human: {
    label: "Human triage",
    hint: "low confidence, narrow margin, or out of scope",
    bar: "bg-destructive",
  },
};

const BAND_ORDER: RoutingBand[] = ["auto", "review", "human"];

function percent(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function confidence(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return value.toFixed(2);
}

function money(value: number): string {
  if (!Number.isFinite(value)) return "—";
  // Routing is priced in fractions of a cent per ticket, so keep four places.
  return `$${value.toFixed(4)}`;
}

function Stat({
  label: statLabel,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border bg-muted/30 p-4">
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
        {statLabel}
      </p>
      <p className="text-2xl font-semibold tracking-tight tabular-nums">
        {value}
      </p>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

/**
 * Routing health for the current org: how often the Decision call auto-routes,
 * how much falls to human triage, what it costs, and the per-team spread.
 *
 * Owner/agent only — the route guard lives in `app/analytics`.
 */
export function RoutingAnalyticsPanel() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [preset, setPreset] = useState<WindowPreset>("7d");
  const [data, setData] = useState<RoutingAnalytics | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  // Resolve the preset once per render pass so `from` is stable across the
  // fetch and the caption; recomputing inside the effect would thrash it.
  const from = useMemo(() => {
    if (preset === "all") return undefined;
    return new Date(Date.now() - WINDOW_MS[preset]).toISOString();
  }, [preset]);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setError(null);

    getRoutingAnalytics({ from })
      .then((result) => {
        if (!active) return;
        setData(result);
        setState("ready");
      })
      .catch(async (cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.isUnauthenticated) {
          await handleSessionLost();
          return;
        }
        setError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load routing analytics.",
        );
        setState("error");
      });

    return () => {
      active = false;
    };
  }, [from, reloadToken, handleSessionLost]);

  const reload = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  const total = data?.total ?? 0;
  const bands = data?.bands;
  const byTeam = data?.by_team ?? [];
  const teamTotal = byTeam.reduce((sum, row) => sum + row.count, 0);

  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="flex min-w-0 flex-col gap-1">
              <CardTitle>Routing health</CardTitle>
              <CardDescription>
                Threshold bands from PLAN §5.3. Cost is the Decision call only.
              </CardDescription>
            </div>
            <div className="flex items-end gap-2">
              <SelectField
                id="routing-window"
                label="Window"
                options={WINDOW_OPTIONS}
                value={preset}
                onValueChange={(value) => setPreset(value as WindowPreset)}
                className="w-full sm:w-44"
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={reload}
                disabled={state === "loading"}
                aria-label="Refresh routing analytics"
              >
                {state === "loading" ? (
                  <Spinner data-icon="inline-start" />
                ) : (
                  <RefreshCwIcon data-icon="inline-start" />
                )}
                Refresh
              </Button>
            </div>
          </div>
        </CardHeader>

        <CardContent aria-live="polite" aria-busy={state === "loading"}>
          {state === "loading" && (
            <div className="flex flex-col gap-4">
              <StatsSkeleton />
              <TableSkeleton rows={3} />
            </div>
          )}

          {state === "error" && (
            <ErrorAlert
              description={error ?? "Could not load routing analytics."}
              onRetry={reload}
            />
          )}

          {state === "ready" && data && total === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <RouteIcon />
                </EmptyMedia>
                <EmptyTitle>No routing decisions</EmptyTitle>
                <EmptyDescription>
                  Nothing was routed in this window. Route a ticket from the
                  inbox and it will show up here.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}

          {state === "ready" && data && total > 0 && (
            <div className="flex flex-col gap-4">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Stat
                  label="Decisions"
                  value={total.toLocaleString("en")}
                  hint={`${byTeam.length} team${byTeam.length === 1 ? "" : "s"} seen`}
                />
                <Stat
                  label="Not auto-routed"
                  value={percent(data.low_confidence_rate)}
                  hint={`${total - (bands?.auto ?? 0)} need a human`}
                />
                <Stat
                  label="p95 latency"
                  value={
                    data.p95_latency_ms === null
                      ? "—"
                      : `${Math.round(data.p95_latency_ms)} ms`
                  }
                  hint={`avg confidence ${confidence(data.avg_confidence)}`}
                />
                <Stat
                  label="Cost / 1k tickets"
                  value={money(data.cost_per_1k)}
                  hint={`${money(data.total_cost_usd)} total`}
                />
              </div>

              <div className="grid gap-4 lg:grid-cols-2 lg:items-start">
                <div className="flex flex-col gap-4 rounded-xl border p-4">
                  <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                    Threshold bands
                  </h3>
                  <ul className="flex flex-col gap-4">
                    {BAND_ORDER.map((band) => {
                      const count = bands?.[band] ?? 0;
                      const share = total === 0 ? 0 : count / total;
                      const meta = BAND_META[band];
                      return (
                        <li key={band} className="flex flex-col gap-1.5">
                          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                            <p className="flex min-w-0 items-center gap-2 text-sm">
                              <span
                                aria-hidden="true"
                                className={`size-2 shrink-0 rounded-full ${meta.bar}`}
                              />
                              <span className="font-medium">{meta.label}</span>
                              <span className="text-xs text-muted-foreground">
                                {meta.hint}
                              </span>
                            </p>
                            <p className="text-sm text-muted-foreground tabular-nums">
                              {count.toLocaleString("en")} · {percent(share)}
                            </p>
                          </div>
                          <div
                            className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
                            role="presentation"
                          >
                            <div
                              className={`h-full rounded-full ${meta.bar}`}
                              style={{
                                width: `${Math.max(share * 100, count > 0 ? 1 : 0)}%`,
                              }}
                            />
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>

                <div className="rounded-xl border">
                  <h3 className="px-4 pt-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                    By predicted team
                  </h3>
                  {byTeam.length === 0 ? (
                    <p className="px-4 pt-2 pb-4 text-sm text-muted-foreground">
                      No team was predicted in this window.
                    </p>
                  ) : (
                    <Table className="mt-2">
                      <TableCaption className="sr-only">
                        Routing decisions grouped by the team the classifier
                        predicted, with counts, average confidence and share of
                        the window.
                      </TableCaption>
                      <TableHeader>
                        <TableRow>
                          <TableHead className="pl-4">Team</TableHead>
                          <TableHead className="text-right">Tickets</TableHead>
                          <TableHead className="text-right">
                            Avg conf.
                          </TableHead>
                          <TableHead className="pr-4 text-right">Share</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {byTeam.map((row) => (
                          <TableRow key={row.team}>
                            <TableHead scope="row" className="pl-4 font-medium">
                              {row.team}
                            </TableHead>
                            <TableCell className="text-right tabular-nums">
                              {row.count.toLocaleString("en")}
                            </TableCell>
                            <TableCell className="text-right tabular-nums text-muted-foreground">
                              {confidence(row.avg_confidence)}
                            </TableCell>
                            <TableCell className="pr-4 text-right tabular-nums text-muted-foreground">
                              {percent(teamTotal === 0 ? null : row.count / teamTotal)}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>
              </div>

              <p className="text-xs text-muted-foreground">
                {data.window.from
                  ? `Since ${new Date(data.window.from).toLocaleString("en")}`
                  : "All time"}
                {data.window.to
                  ? ` · until ${new Date(data.window.to).toLocaleString("en")}`
                  : ""}
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      <CostAnalyticsPanel windowFrom={from} />
      <FeedbackAnalyticsPanel windowFrom={from} />
    </div>
  );
}
