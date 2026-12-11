"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowUpRightIcon, CopyIcon, RefreshCwIcon, SearchXIcon } from "lucide-react";

import {
  ApiError,
  getRelatedTickets,
  type RelatedTicket,
  type TicketStatus,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { RelatedTicketsSkeleton } from "@/components/skeletons";
import { TicketStatusBadge } from "@/components/ticket-status-badge";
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
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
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
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>Related tickets</CardTitle>
            <CardDescription>
              Earlier tickets that may already answer this one.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void load()}
            disabled={state === "loading"}
          >
            {state === "loading" ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <RefreshCwIcon data-icon="inline-start" />
            )}
            Check again
          </Button>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        {state === "loading" && <RelatedTicketsSkeleton />}

        {state === "error" && (
          <ErrorAlert description={error ?? "Could not check related tickets."} onRetry={() => void load()} />
        )}

        {state === "ready" && items.length === 0 && (
          <Empty className="p-4">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <SearchXIcon />
              </EmptyMedia>
              <EmptyTitle>No related tickets</EmptyTitle>
              <EmptyDescription>
                No earlier ticket looks like this one.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        )}

        {state === "ready" && verified.length > 0 && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2">
              <Badge>
                <CopyIcon data-icon="inline-start" />
                Possible duplicate
              </Badge>
              <span className="text-xs text-muted-foreground">
                Previously raised
              </span>
            </div>
            <ul className="flex flex-col gap-2">
              {verified.map((item) => (
                <li
                  key={item.ticket_id}
                  className="flex flex-col gap-2 rounded-xl border border-primary/30 bg-accent/50 p-4"
                >
                  <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    <span className="font-mono">#{shortId(item.ticket_id)}</span>
                    <TicketStatusBadge status={item.status as TicketStatus} />
                    <Badge variant="secondary" className="tabular-nums">
                      {similarity(item.similarity)}
                    </Badge>
                    {item.resolved_at && (
                      <span className="tabular-nums">
                        resolved {formatDate(item.resolved_at)}
                      </span>
                    )}
                  </div>
                  <p className="text-sm font-medium text-balance">{item.subject}</p>

                  {item.prior_resolution ? (
                    <div className="flex flex-col gap-1.5 rounded-xl border bg-card p-3">
                      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                        How it was resolved
                      </p>
                      <p className="text-sm leading-relaxed whitespace-pre-wrap text-muted-foreground">
                        {item.prior_resolution}
                      </p>
                      {item.citations.length > 0 && (
                        <p className="text-xs text-muted-foreground">
                          {item.citations.length} source
                          {item.citations.length === 1 ? "" : "s"} cited
                        </p>
                      )}
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      No recorded resolution yet — this one is still open.
                    </p>
                  )}

                  {onOpenTicket && (
                    <div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => onOpenTicket(item.ticket_id)}
                      >
                        Open ticket
                        <ArrowUpRightIcon data-icon="inline-end" />
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}

        {state === "ready" && similarOnly.length > 0 && (
          <div className="flex flex-col gap-2">
            <p className="text-xs font-medium text-muted-foreground">
              Similar wording, not confirmed as the same problem
            </p>
            <ul className="flex flex-col gap-2">
              {similarOnly.map((item) => (
                <li
                  key={item.ticket_id}
                  className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-xl border p-3 text-sm"
                >
                  <span className="font-mono text-xs text-muted-foreground">
                    #{shortId(item.ticket_id)}
                  </span>
                  <span className="min-w-0 flex-1 font-medium">{item.subject}</span>
                  <span className="text-xs text-muted-foreground tabular-nums">
                    {similarity(item.similarity)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex flex-col gap-2">
          <Separator />
          <p className="text-xs text-muted-foreground">
            TriageDesk never merges or closes a ticket automatically — a related
            match is for your judgement only.
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
