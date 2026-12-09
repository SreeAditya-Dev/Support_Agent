"use client";

import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  getCostAnalytics,
  type CostAnalytics,
  type CostBreakdownRow,
} from "@/lib/api";
import { buttonSubtle, card } from "@/lib/classes";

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

const PURPOSE_COPY: Record<string, string> = {
  routing: "Routing decisions",
  embedding: "Embeddings",
  generation: "Answer drafts",
  groundedness: "Groundedness checks",
  dedupe: "Duplicate checks",
};

function Breakdown({
  title,
  rows,
  labelFor,
}: {
  title: string;
  rows: CostBreakdownRow[];
  labelFor?: (key: string) => string;
}) {
  if (rows.length === 0) {
    return (
      <div>
        <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-soft uppercase">
          {title}
        </h3>
        <p className="text-xs text-ink-soft">No calls recorded in this window.</p>
      </div>
    );
  }

  const total = rows.reduce((sum, row) => sum + row.cost_usd, 0);

  return (
    <div>
      <h3 className="mb-2 text-xs font-semibold tracking-wide text-ink-soft uppercase">
        {title}
      </h3>
      <table className="w-full text-left text-xs">
        <thead>
          <tr className="text-ink-soft">
            <th scope="col" className="pb-1 font-medium">
              {title === "By purpose" ? "Purpose" : "Model"}
            </th>
            <th scope="col" className="pb-1 text-right font-medium">
              Calls
            </th>
            <th scope="col" className="pb-1 text-right font-medium">
              Tokens
            </th>
            <th scope="col" className="pb-1 text-right font-medium">
              Cost
            </th>
            <th scope="col" className="pb-1 text-right font-medium">
              Share
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label} className="border-t border-line">
              <td className="py-1 text-ink">
                {labelFor ? labelFor(row.label) : row.label}
              </td>
              <td className="py-1 text-right tabular-nums text-ink-soft">
                {row.calls}
              </td>
              <td className="py-1 text-right tabular-nums text-ink-soft">
                {tokens(row.input_tokens + row.output_tokens)}
              </td>
              <td className="py-1 text-right tabular-nums text-ink">
                {usd(row.cost_usd)}
              </td>
              <td className="py-1 text-right tabular-nums text-ink-soft">
                {total > 0 ? `${((row.cost_usd / total) * 100).toFixed(0)}%` : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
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
    <section aria-labelledby="cost-heading" className={`${card} p-4`}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="cost-heading"
          className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          Model spend
        </h2>
        <button
          type="button"
          className={buttonSubtle}
          onClick={() => void load()}
          disabled={state === "loading"}
        >
          {state === "loading" ? "Loading…" : "Refresh"}
        </button>
      </div>

      {state === "error" && (
        <p role="alert" className="text-xs text-red-400">
          {error}
        </p>
      )}

      {state === "ready" && data && data.total_calls === 0 && (
        <p className="text-xs text-ink-soft">
          No model calls in this window. Routing ran, but nothing recorded a
          call — check that the ledger is wired for the providers you use.
        </p>
      )}

      {state === "ready" && data && data.total_calls > 0 && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div>
              <p className="text-[11px] tracking-wide text-ink-soft uppercase">
                Total spend
              </p>
              <p className="text-lg font-semibold tabular-nums">
                {usd(data.total_cost_usd)}
              </p>
            </div>
            <div>
              <p className="text-[11px] tracking-wide text-ink-soft uppercase">
                Per ticket
              </p>
              <p className="text-lg font-semibold tabular-nums">
                {data.cost_per_ticket === null ? "—" : usd(data.cost_per_ticket)}
              </p>
            </div>
            <div>
              <p className="text-[11px] tracking-wide text-ink-soft uppercase">
                Calls
              </p>
              <p className="text-lg font-semibold tabular-nums">
                {data.total_calls}
              </p>
            </div>
            <div>
              <p className="text-[11px] tracking-wide text-ink-soft uppercase">
                Tickets billed
              </p>
              <p className="text-lg font-semibold tabular-nums">
                {data.tickets_with_calls}
              </p>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Breakdown
              title="By purpose"
              rows={data.by_purpose}
              labelFor={(key) => PURPOSE_COPY[key] ?? key}
            />
            <Breakdown title="By model" rows={data.by_model} />
          </div>
        </div>
      )}
    </section>
  );
}
