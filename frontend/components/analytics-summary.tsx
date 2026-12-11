"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { RefreshCwIcon } from "lucide-react";

import {
  ApiError,
  getAnalyticsSummary,
  type AnalyticsSummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { StatsSkeleton } from "@/components/skeletons";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";

type LoadState = "loading" | "ready" | "error";

function percent(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(1)}%`;
}

function score(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${value.toFixed(1)} / 5`;
}

function duration(seconds: number | null): string {
  if (seconds === null || Number.isNaN(seconds) || seconds < 0) return "—";
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.round(seconds % 60);
  if (minutes === 0) return `${remainder}s`;
  if (remainder === 0) return `${minutes}m`;
  return `${minutes}m ${remainder}s`;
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
 * Outcome summary for the current org (PLAN.md §2.1 / §8 `/analytics/summary`):
 * deflection, containment, CSAT, reopens, first response and human-touch rate.
 *
 * Owner/agent only — the route guard lives in `app/analytics`. CSAT and reopen
 * rate are null until the backend tracks them and render as "—".
 */
export function AnalyticsSummaryPanel() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [data, setData] = useState<AnalyticsSummary | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setError(null);

    getAnalyticsSummary()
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
            : "Could not load summary analytics.",
        );
        setState("error");
      });

    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const reload = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>Feedback &amp; outcomes</CardTitle>
            <CardDescription>
              Deflection, containment, CSAT, reopens and first response across
              the org.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={reload}
            disabled={state === "loading"}
            aria-label="Refresh summary analytics"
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
        {state === "loading" && (
          <StatsSkeleton count={6} className="lg:grid-cols-3" />
        )}

        {state === "error" && (
          <ErrorAlert
            description={error ?? "Could not load summary analytics."}
            onRetry={reload}
          />
        )}

        {state === "ready" && data && (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Stat
              label="Deflection rate"
              value={percent(data.deflection_rate)}
              hint="Resolved without agent involvement"
            />
            <Stat
              label="Containment rate"
              value={percent(data.containment_rate)}
              hint="Contained by automation"
            />
            <Stat
              label="CSAT"
              value={score(data.csat)}
              hint="Customer satisfaction (0–5)"
            />
            <Stat
              label="Reopen rate"
              value={percent(data.reopen_rate)}
              hint="Reopened after resolution"
            />
            <Stat
              label="Time to first response"
              value={duration(data.time_to_first_response)}
              hint="Median first reply"
            />
            <Stat
              label="Human touch rate"
              value={percent(data.human_touch_rate)}
              hint="Needed a human"
            />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
