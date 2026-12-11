"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { RefreshCwIcon, UserRoundCheckIcon } from "lucide-react";

import {
  ApiError,
  listTeams,
  listTickets,
  type Team,
  type Ticket,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { TicketDetailSkeleton, TicketListSkeleton } from "@/components/skeletons";
import { TicketDetailPanel } from "@/components/ticket-detail-panel";
import { TicketStatusBadge } from "@/components/ticket-status-badge";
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
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

type QueueState = "loading" | "ready" | "error";

/**
 * Human-resolution queue: every ticket currently handed off (`status=escalated`)
 * with the full conversation on the right. Resolving or replying here writes
 * through the same ticket endpoints the inbox uses.
 */
export function EscalationQueue() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [state, setState] = useState<QueueState>("loading");
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [teams, setTeams] = useState<Team[]>([]);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    listTeams()
      .then((rows) => {
        if (active) setTeams(rows);
      })
      .catch(() => {
        // Non-fatal: the team picker just stays empty.
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    setState("loading");
    setError(null);

    listTickets({ status: "escalated", limit: 50 })
      .then((rows) => {
        if (!active) return;
        setTickets(rows);
        setState("ready");
        setSelectedId((previous) =>
          previous && rows.some((row) => row.id === previous)
            ? previous
            : (rows[0]?.id ?? null),
        );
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
            : "Could not load escalations. Try refreshing.",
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
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,24rem)_minmax(0,1fr)]">
      <Card>
        <CardHeader>
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 flex-col gap-1">
              <CardTitle>Queue</CardTitle>
              <CardDescription>
                {state === "ready"
                  ? `${tickets.length} awaiting a human`
                  : "Tickets handed off for human review."}
              </CardDescription>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={reload}
              disabled={state === "loading"}
              aria-label="Refresh escalation queue"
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
          {state === "loading" && <TicketListSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={error ?? "Could not load escalations."}
              onRetry={reload}
            />
          )}

          {state === "ready" && tickets.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <UserRoundCheckIcon />
                </EmptyMedia>
                <EmptyTitle>No escalations</EmptyTitle>
                <EmptyDescription>
                  Nothing is waiting on a person. Escalated tickets will appear
                  here.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}

          {state === "ready" && tickets.length > 0 && (
            <ul className="flex flex-col gap-2">
              {tickets.map((ticket) => {
                const selected = ticket.id === selectedId;
                return (
                  <li key={ticket.id}>
                    <Button
                      type="button"
                      variant={selected ? "secondary" : "ghost"}
                      onClick={() => setSelectedId(ticket.id)}
                      aria-current={selected ? "true" : undefined}
                      className={cn(
                        "h-auto w-full flex-col items-stretch gap-1.5 px-3 py-3 text-left whitespace-normal",
                        !selected && "hover:bg-accent",
                      )}
                    >
                      <span className="flex w-full items-start justify-between gap-2">
                        <span className="line-clamp-2 min-w-0 text-sm font-medium text-foreground">
                          {ticket.subject}
                        </span>
                        <TicketStatusBadge status={ticket.status} />
                      </span>
                      <span className="flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                        <span className="tabular-nums">{formatDate(ticket.created_at)}</span>
                        {ticket.team && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span>{ticket.team}</span>
                          </>
                        )}
                        <span aria-hidden="true">·</span>
                        <span className="capitalize">{ticket.channel}</span>
                        {ticket.confidence !== null && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span className="tabular-nums">
                              confidence {ticket.confidence.toFixed(2)}
                            </span>
                          </>
                        )}
                      </span>
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>

      {state === "loading" ? (
        <Card aria-hidden="true">
          <CardContent>
            <TicketDetailSkeleton />
          </CardContent>
        </Card>
      ) : (
        <TicketDetailPanel
          key={selectedId ?? "empty"}
          ticketId={selectedId}
          teams={teams}
          isInternal
          showResolutionAction
          onChanged={reload}
          onOpenTicket={setSelectedId}
        />
      )}
    </div>
  );
}
