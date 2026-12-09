"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

import {
  ApiError,
  getRoutingAnalytics,
  type RoutingAnalytics,
  type RoutingBand,
} from "@/lib/api";
import { CostAnalyticsPanel } from "@/components/cost-analytics";
import { useAuth } from "@/lib/auth-context";
import { buttonSubtle, card, label, select } from "@/lib/classes";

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

const BAND_META: Record<
  RoutingBand,
  { label: string; hint: string; bar: string; text: string }
> = {
  auto: {
    label: "Auto-routed",
    hint: "confidence ≥ 0.70 and a clear margin",
    bar: "bg-emerald-400",
    text: "text-emerald-400",
  },
  review: {
    label: "Needs review",
    hint: "confidence between 0.50 and 0.70",
    bar: "bg-amber-400",
    text: "text-amber-400",
  },
  human: {
    label: "Human triage",
    hint: "low confidence, narrow margin, or out of scope",
    bar: "bg-red-400",
    text: "text-red-400",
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

  const total = data?.total ?? 0;
  const bands = data?.bands;
  const byTeam = data?.by_team ?? [];
  const teamTotal = byTeam.reduce((sum, row) => sum + row.count, 0);

  return (
    <section aria-labelledby="routing-analytics-heading">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2
            id="routing-analytics-heading"
            className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
          >
            Routing health
          </h2>
          <p className="mt-1 text-xs text-ink-soft">
            Threshold bands from PLAN §5.3. Cost is the Decision call only.
          </p>
        </div>

        <div className="flex items-end gap-2">
          <div>
            <label className={label} htmlFor="routing-window">
              Window
            </label>
            <select
              id="routing-window"
              className={select}
              value={preset}
              onChange={(event) => setPreset(event.target.value as WindowPreset)}
            >
              {WINDOW_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            className={buttonSubtle}
            onClick={() => setReloadToken((token) => token + 1)}
            aria-label="Refresh routing analytics"
          >
            Refresh
          </button>
        </div>
      </div>

      <div aria-live="polite" aria-busy={state === "loading"}>
        {state === "loading" && (
          <p className="text-sm text-ink-soft">Loading routing analytics…</p>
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
        <>
          {total === 0 ? (
            <div className={`${card} p-6 text-sm text-ink-soft`}>
              <p>
                No routing decisions in this window. Route a ticket from the
                inbox and it will show up here.
              </p>
            </div>
          ) : (
            <>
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

              <div className="mt-4 grid gap-4 lg:grid-cols-2 lg:items-start">
                <div className={`${card} p-4`}>
                  <h3 className="mb-3 text-xs font-semibold tracking-wide text-ink-soft uppercase">
                    Threshold bands
                  </h3>
                  <ul className="space-y-3">
                    {BAND_ORDER.map((band) => {
                      const count = bands?.[band] ?? 0;
                      const share = total === 0 ? 0 : count / total;
                      const meta = BAND_META[band];
                      return (
                        <li key={band}>
                          <div className="flex flex-wrap items-baseline justify-between gap-x-2">
                            <p className="text-sm text-ink">
                              <span className={`font-medium ${meta.text}`}>
                                {meta.label}
                              </span>
                              <span className="ml-2 text-xs text-ink-soft">
                                {meta.hint}
                              </span>
                            </p>
                            <p className="text-sm text-ink-soft tabular-nums">
                              {count.toLocaleString("en")} · {percent(share)}
                            </p>
                          </div>
                          <div
                            className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-surface"
                            role="presentation"
                          >
                            <div
                              className={`h-full rounded-full ${meta.bar}`}
                              style={{ width: `${Math.max(share * 100, count > 0 ? 1 : 0)}%` }}
                            />
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>

                <div className={`${card} overflow-hidden`}>
                  <h3 className="px-4 pt-4 pb-3 text-xs font-semibold tracking-wide text-ink-soft uppercase">
                    By predicted team
                  </h3>
                  <table className="w-full text-sm">
                    <caption className="sr-only">
                      Routing decisions grouped by the team the classifier
                      predicted, with counts, average confidence and share of the
                      window.
                    </caption>
                    <thead>
                      <tr className="border-y border-line text-xs text-ink-soft">
                        <th scope="col" className="px-4 py-2 text-left font-medium">
                          Team
                        </th>
                        <th scope="col" className="px-4 py-2 text-right font-medium">
                          Tickets
                        </th>
                        <th scope="col" className="px-4 py-2 text-right font-medium">
                          Avg conf.
                        </th>
                        <th scope="col" className="px-4 py-2 text-right font-medium">
                          Share
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {byTeam.map((row) => (
                        <tr key={row.team}>
                          <th
                            scope="row"
                            className="px-4 py-2 text-left font-medium text-ink"
                          >
                            {row.team}
                          </th>
                          <td className="px-4 py-2 text-right text-ink-soft tabular-nums">
                            {row.count.toLocaleString("en")}
                          </td>
                          <td className="px-4 py-2 text-right text-ink-soft tabular-nums">
                            {confidence(row.avg_confidence)}
                          </td>
                          <td className="px-4 py-2 text-right text-ink-soft tabular-nums">
                            {percent(teamTotal === 0 ? null : row.count / teamTotal)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          )}

          <p className="mt-4 text-xs text-ink-soft">
            {data.window.from
              ? `Since ${new Date(data.window.from).toLocaleString("en")}`
              : "All time"}
            {data.window.to
              ? ` · until ${new Date(data.window.to).toLocaleString("en")}`
              : ""}
          </p>
        </>
      )}

      <div className="mt-8">
        <CostAnalyticsPanel windowFrom={from} />
      </div>
    </section>
  );
}
