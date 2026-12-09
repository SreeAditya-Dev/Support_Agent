"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, getRelatedTickets, type RelatedTicket } from "@/lib/api";
import { buttonSubtle, card } from "@/lib/classes";
import { formatDate, shortId } from "@/lib/format";

type LoadState = "loading" | "ready" | "error";

function similarity(value: number): string {
  if (Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(0)}% match`;
}

/**
 * Duplicate / related-ticket panel.
 *
 * PLAN §6.5 is deliberately conservative: the embedding finds candidates, then
 * the Decision model verifies each one, because "payment failed" and "payment
 * refunded" are lexically close and operationally different. Nothing here
 * merges, closes, or reassigns — it only tells the agent that a prior answer
 * exists.
 */
export function RelatedTickets({
  ticketId,
  onOpenTicket,
}: {
  ticketId: string;
  /** Select another ticket in the inbox list. */
  onOpenTicket?: (ticketId: string) => void;
}) {
  const [items, setItems] = useState<RelatedTicket[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setState("loading");
    setError(null);
    try {
      const found = await getRelatedTickets(ticketId, { limit: 5, status: "all" });
      setItems(found);
      setState("ready");
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        setError("Your session expired. Sign in again.");
      } else if (cause instanceof ApiError && cause.status === 403) {
        setError("Only owners and agents can see related tickets.");
      } else {
        setError("Could not check for related tickets.");
      }
      setState("error");
    }
  }, [ticketId]);

  useEffect(() => {
    void load();
  }, [load]);

  const verified = items.filter((item) => item.verified);
  const similarOnly = items.filter((item) => !item.verified);

  return (
    <section aria-labelledby="related-heading" className={`${card} p-4`}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="related-heading"
          className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          Related tickets
        </h2>
        <button
          type="button"
          className={buttonSubtle}
          onClick={() => void load()}
          disabled={state === "loading"}
        >
          {state === "loading" ? "Checking…" : "Check again"}
        </button>
      </div>

      {state === "loading" && (
        <p role="status" aria-live="polite" className="text-xs text-ink-soft">
          Searching this organization&apos;s tickets…
        </p>
      )}

      {state === "error" && (
        <p role="alert" className="text-xs text-red-400">
          {error}
        </p>
      )}

      {state === "ready" && items.length === 0 && (
        <p className="text-xs text-ink-soft">
          No earlier ticket looks like this one.
        </p>
      )}

      {state === "ready" && verified.length > 0 && (
        <div className="mb-3">
          <p className="mb-2 text-xs font-medium text-amber-400">
            Possible duplicate — previously raised
          </p>
          <ul className="space-y-2">
            {verified.map((item) => (
              <li
                key={item.ticket_id}
                className="rounded-lg border border-amber-400/30 bg-surface p-3"
              >
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs text-ink-soft">
                  <span className="font-mono">#{shortId(item.ticket_id)}</span>
                  <span aria-hidden="true">·</span>
                  <span>{item.status}</span>
                  <span aria-hidden="true">·</span>
                  <span>{similarity(item.similarity)}</span>
                  {item.resolved_at && (
                    <>
                      <span aria-hidden="true">·</span>
                      <span>resolved {formatDate(item.resolved_at)}</span>
                    </>
                  )}
                </div>
                <p className="mt-1 text-sm font-medium text-ink">{item.subject}</p>

                {item.prior_resolution ? (
                  <div className="mt-2 rounded-md border border-line bg-surface-2 p-2">
                    <p className="mb-1 text-[11px] font-medium tracking-wide text-ink-soft uppercase">
                      How it was resolved
                    </p>
                    <p className="text-xs whitespace-pre-wrap text-ink-soft">
                      {item.prior_resolution}
                    </p>
                    {item.citations.length > 0 && (
                      <p className="mt-1 text-[11px] text-ink-soft">
                        {item.citations.length} source
                        {item.citations.length === 1 ? "" : "s"} cited
                      </p>
                    )}
                  </div>
                ) : (
                  <p className="mt-1 text-xs text-ink-soft">
                    No recorded resolution yet — this one is still open.
                  </p>
                )}

                {onOpenTicket && (
                  <button
                    type="button"
                    className={`${buttonSubtle} mt-2`}
                    onClick={() => onOpenTicket(item.ticket_id)}
                  >
                    Open ticket
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {state === "ready" && similarOnly.length > 0 && (
        <div>
          <p className="mb-2 text-xs font-medium text-ink-soft">
            Similar wording, not confirmed as the same problem
          </p>
          <ul className="space-y-1">
            {similarOnly.map((item) => (
              <li key={item.ticket_id} className="text-xs text-ink-soft">
                <span className="font-mono">#{shortId(item.ticket_id)}</span>{" "}
                <span className="text-ink">{item.subject}</span>{" "}
                <span aria-hidden="true">·</span> {similarity(item.similarity)}
              </li>
            ))}
          </ul>
        </div>
      )}

      <p className="mt-3 border-t border-line pt-2 text-[11px] text-ink-soft">
        TriageDesk never merges or closes a ticket automatically — a related
        match is for your judgement only.
      </p>
    </section>
  );
}
