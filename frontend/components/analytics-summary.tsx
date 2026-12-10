"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import {
  ApiError,
  getAnalyticsSummary,
  type AnalyticsSummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { buttonSubtle, card } from "@/lib/classes";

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
    <div className={`${card} p-4`}>
      <p className="text-xs font-medium tracking-wide text-ink-soft uppercase">
        {statLabel}
      </p>
      <p className="mt-2 text-2xl font-semibold tracking-tight text-ink tabular-nums">
        {value}
      </p>
      {hint && <p className="mt-1 text-xs text-ink-soft">{hint}</p>}
    </div>
  );
}

/**
 * Outcome summary for the current org (PLAN.md §2.1 / §8 `/analytics/summary`):
 * deflection, containment, CSAT, reopens, first response and human-touch rate.
 *
 * Owner/agent only — the route guard lives in `app/analytics`. The backend
 * endpoint is not implemented yet; until it lands the panel degrades to its
 * error state instead of crashing.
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

  return (
    <section aria-labelledby="analytics-summary-heading" className={`${card} p-4`}>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2
            id="analytics-summary-heading"
            className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
          >
            Feedback &amp; outcomes
          </h2>
          <p className="mt-1 text-xs text-ink-soft">
            Deflection, containment, CSAT, reopens and first response across the
            org.
          </p>
        </div>

        <div className="flex items-end gap-2">
          <button
            type="button"
            className={buttonSubtle}
            onClick={() => setReloadToken((token) => token + 1)}
            aria-label="Refresh summary analytics"
          >
            Refresh
          </button>
        </div>
      </div>

      <div aria-live="polite" aria-busy={state === "loading"}>
        {state === "loading" && (
          <p className="text-sm text-ink-soft">Loading summary analytics…</p>
        )}

        {state === "error" && (
          <div role="alert" className="text-sm text-red-400">
            <p>{error}</p>
            <button
              type="button"
              className={`${buttonSubtle} mt-2`}
              onClick={() => setReloadToken((token) => token + 1)}
            >
              Try again
            </button>
          </div>
        )}
      </div>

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
    </section>
  );
}
