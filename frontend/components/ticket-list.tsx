"use client";

import type { Ticket, TicketStatus } from "@/lib/api";
import { buttonSubtle, card, label, select } from "@/lib/classes";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

import { TicketStatusBadge } from "@/components/ticket-status-badge";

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

const LIMIT_OPTIONS = [10, 25, 50, 100];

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
    <section aria-labelledby="ticket-list-heading" className={`${card} p-4`}>
      <div className="mb-4 flex items-center justify-between gap-2">
        <h2
          id="ticket-list-heading"
          className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          Tickets
        </h2>
        <button
          type="button"
          className={buttonSubtle}
          onClick={onRefresh}
          aria-label="Refresh ticket list"
        >
          Refresh
        </button>
      </div>

      <div className="mb-4 grid grid-cols-2 gap-3">
        <div>
          <label className={label} htmlFor="status-filter">
            Status
          </label>
          <select
            id="status-filter"
            className={select}
            value={statusFilter}
            onChange={(event) =>
              onStatusFilterChange(event.target.value as TicketStatus | "all")
            }
          >
            {STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className={label} htmlFor="ticket-limit">
            Show
          </label>
          <select
            id="ticket-limit"
            className={select}
            value={limit}
            onChange={(event) => onLimitChange(Number(event.target.value))}
          >
            {LIMIT_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {value} tickets
              </option>
            ))}
          </select>
        </div>
      </div>

      <div aria-live="polite" aria-busy={state === "loading"}>
        {state === "loading" && (
          <p className="text-sm text-ink-soft">Loading tickets…</p>
        )}

        {state === "error" && (
          <p role="alert" className="text-sm text-red-400">
            {error}
          </p>
        )}

        {state === "ready" && tickets.length === 0 && (
          <p className="text-sm text-ink-soft">
            {statusFilter === "all"
              ? "No tickets yet. Create one above."
              : `No ${statusFilter} tickets. Try another status filter.`}
          </p>
        )}

        {state === "ready" && tickets.length > 0 && (
          <ul className="divide-y divide-line">
            {tickets.map((ticket) => {
              const selected = ticket.id === selectedId;
              return (
                <li key={ticket.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(ticket.id)}
                    aria-current={selected ? "true" : undefined}
                    className={cn(
                      "flex w-full flex-col gap-1 rounded-lg px-2 py-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
                      selected
                        ? "bg-surface text-ink"
                        : "text-ink-soft hover:bg-surface/60 hover:text-ink",
                    )}
                  >
                    <span className="flex items-start justify-between gap-2">
                      <span className="line-clamp-2 text-sm font-medium">
                        {ticket.subject}
                      </span>
                      <TicketStatusBadge status={ticket.status} />
                    </span>
                    <span className="flex flex-wrap items-center gap-x-2 text-xs text-ink-soft">
                      <span>{formatDate(ticket.created_at)}</span>
                      {ticket.team && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span>{ticket.team}</span>
                        </>
                      )}
                      <span aria-hidden="true">·</span>
                      <span>{ticket.channel}</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {state === "ready" && tickets.length > 0 && (
        <p className="mt-3 text-xs text-ink-soft">
          {tickets.length} shown
          {statusFilter === "all" ? "" : ` · ${statusFilter}`}
        </p>
      )}
    </section>
  );
}
