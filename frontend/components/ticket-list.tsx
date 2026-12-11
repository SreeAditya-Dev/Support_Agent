"use client";

import { InboxIcon, RefreshCwIcon } from "lucide-react";

import type { Ticket, TicketStatus } from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField } from "@/components/form-fields";
import { TicketListSkeleton } from "@/components/skeletons";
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

export type ListState = "loading" | "ready" | "error";

const STATUS_OPTIONS: Array<{ value: TicketStatus | "all"; label: string }> = [
  { value: "all", label: "All statuses" },
  { value: "new", label: "New" },
  { value: "open", label: "Open" },
  { value: "pending", label: "Pending" },
  { value: "resolved", label: "Resolved" },
  { value: "escalated", label: "Escalated" },
  { value: "closed", label: "Closed" },
];

const LIMIT_OPTIONS = [10, 25, 50, 100].map((value) => ({
  value: String(value),
  label: `${value} tickets`,
}));

export function TicketList({
  tickets,
  state,
  error,
  statusFilter,
  limit,
  selectedId,
  onStatusFilterChange,
  onLimitChange,
  onSelect,
  onRefresh,
}: {
  tickets: Ticket[];
  state: ListState;
  error: string | null;
  statusFilter: TicketStatus | "all";
  limit: number;
  selectedId: string | null;
  onStatusFilterChange: (value: TicketStatus | "all") => void;
  onLimitChange: (value: number) => void;
  onSelect: (ticketId: string) => void;
  onRefresh: () => void;
}) {
  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>Tickets</CardTitle>
            <CardDescription>
              {state === "ready"
                ? `${tickets.length} shown${statusFilter === "all" ? "" : ` · ${statusFilter}`}`
                : "Filter and open a ticket to read it."}
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onRefresh}
            disabled={state === "loading"}
            aria-label="Refresh ticket list"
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

      <CardContent className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectField
            id="status-filter"
            label="Status"
            options={STATUS_OPTIONS}
            value={statusFilter}
            onValueChange={(value) =>
              onStatusFilterChange(value as TicketStatus | "all")
            }
            disabled={state === "loading"}
          />
          <SelectField
            id="ticket-limit"
            label="Show"
            options={LIMIT_OPTIONS}
            value={String(limit)}
            onValueChange={(value) => onLimitChange(Number(value))}
            disabled={state === "loading"}
          />
        </div>

        <div aria-live="polite" aria-busy={state === "loading"}>
          {state === "loading" && <TicketListSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={error ?? "Could not load tickets."}
              onRetry={onRefresh}
            />
          )}

          {state === "ready" && tickets.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <InboxIcon />
                </EmptyMedia>
                <EmptyTitle>No tickets here</EmptyTitle>
                <EmptyDescription>
                  {statusFilter === "all"
                    ? "Create one above and it will appear in this list."
                    : `No ${statusFilter} tickets. Try another status filter.`}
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
                      onClick={() => onSelect(ticket.id)}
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
                      </span>
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
