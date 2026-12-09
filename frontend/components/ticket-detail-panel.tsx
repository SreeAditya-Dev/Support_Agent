"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import {
  addMessage,
  ApiError,
  getTicket,
  patchTicket,
  type Team,
  type TicketDetail,
  type TicketPatch,
  type TicketPriority,
  type TicketStatus,
} from "@/lib/api";
import {
  buttonDanger,
  buttonGhost,
  buttonPrimary,
  card,
  input,
  label,
  select,
} from "@/lib/classes";
import { useAuth } from "@/lib/auth-context";
import { formatDate, shortId } from "@/lib/format";
import { cn } from "@/lib/utils";

import { TicketStatusBadge } from "@/components/ticket-status-badge";
import { SuggestionPanel } from "@/components/suggestion-panel";
import { RelatedTickets } from "@/components/related-tickets";
import { EscalatePanel } from "@/components/escalate-panel";

const STATUSES: TicketStatus[] = [
  "new",
  "open",
  "pending",
  "resolved",
  "escalated",
  "closed",
];

const PRIORITIES: TicketPriority[] = ["low", "normal", "high", "urgent"];

type DetailState = "loading" | "ready" | "error";

export function TicketDetailPanel({
  ticketId,
  teams,
  isInternal,
  onChanged,
  onOpenTicket,
}: {
  ticketId: string | null;
  teams: Team[];
  isInternal: boolean;
  /** Called after any write so the list can refresh (status/team changes). */
  onChanged: () => void;
  /** Jump to another ticket from the related list. */
  onOpenTicket?: (ticketId: string) => void;
}) {
  const router = useRouter();
  const { refresh } = useAuth();
  const [ticket, setTicket] = useState<TicketDetail | null>(null);
  const [state, setState] = useState<DetailState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reply, setReply] = useState("");
  const [internalNote, setInternalNote] = useState(false);

  const handleSessionLost = useCallback(async () => {
    // Clear the provider state first, otherwise /login redirects straight back.
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  const load = useCallback(
    async (options?: { quiet?: boolean }) => {
      if (!ticketId) {
        setTicket(null);
        setState("ready");
        return;
      }
      if (!options?.quiet) {
        setState((previous) => (previous === "ready" ? "ready" : "loading"));
      }
      try {
        const detail = await getTicket(ticketId);
        setTicket(detail);
        setLoadError(null);
        setState("ready");
      } catch (cause) {
        if (cause instanceof ApiError && cause.isUnauthenticated) {
          await handleSessionLost();
          return;
        }
        setLoadError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load this ticket.",
        );
        setState("error");
      }
    },
    [ticketId, handleSessionLost],
  );

  useEffect(() => {
    void load();
  }, [load]);

  async function applyPatch(patch: TicketPatch) {
    if (!ticket) return;
    setBusy(true);
    setActionError(null);
    try {
      const updated = await patchTicket(ticket.id, patch);
      setTicket(updated);
      onChanged();
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setActionError(
        cause instanceof ApiError ? cause.message : "Could not update the ticket.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function onSubmitReply(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ticket || busy || reply.trim().length === 0) return;

    setBusy(true);
    setActionError(null);
    try {
      await addMessage(ticket.id, {
        body: reply.trim(),
        is_internal: isInternal && internalNote,
      });
      setReply("");
      setInternalNote(false);
      await load({ quiet: true });
      onChanged();
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setActionError(
        cause instanceof ApiError ? cause.message : "Could not send the reply.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (!ticketId) {
    return (
      <section
        aria-labelledby="ticket-detail-heading"
        className={`${card} p-5`}
      >
        <h2
          id="ticket-detail-heading"
          className="mb-3 text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          Conversation
        </h2>
        <p className="text-sm text-ink-soft">
          Select a ticket to read its messages and reply.
        </p>
      </section>
    );
  }

  return (
    <section
      aria-labelledby="ticket-detail-heading"
      aria-busy={busy}
      className={`${card} p-5`}
    >
      <h2 id="ticket-detail-heading" className="sr-only">
        Conversation
      </h2>

      {state === "loading" && (
        <p className="text-sm text-ink-soft" role="status">
          Loading ticket…
        </p>
      )}

      {state === "error" && (
        <div role="alert" className="text-sm text-red-400">
          <p>{loadError}</p>
          <button
            type="button"
            className={`${buttonGhost} mt-3`}
            onClick={() => void load()}
          >
            Try again
          </button>
        </div>
      )}

      {state === "ready" && ticket && (
        <div className="space-y-5">
          <header className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h3 className="text-lg font-semibold tracking-tight break-words">
                {ticket.subject}
              </h3>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-soft">
                <span>#{shortId(ticket.id)}</span>
                <span aria-hidden="true">·</span>
                <span>{formatDate(ticket.created_at)}</span>
                <span aria-hidden="true">·</span>
                <span>{ticket.channel}</span>
                <span aria-hidden="true">·</span>
                <span>{ticket.team ?? "unassigned"}</span>
                {ticket.confidence !== null && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>confidence {ticket.confidence.toFixed(2)}</span>
                  </>
                )}
              </p>
            </div>
            <TicketStatusBadge status={ticket.status} />
          </header>

          {isInternal && (
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <label className={label} htmlFor="detail-status">
                  Status
                </label>
                <select
                  id="detail-status"
                  className={select}
                  value={ticket.status}
                  disabled={busy}
                  onChange={(event) =>
                    void applyPatch({
                      status: event.target.value as TicketStatus,
                    })
                  }
                >
                  {STATUSES.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className={label} htmlFor="detail-priority">
                  Priority
                </label>
                <select
                  id="detail-priority"
                  className={select}
                  value={ticket.priority ?? ""}
                  disabled={busy}
                  onChange={(event) =>
                    void applyPatch({
                      priority: event.target.value
                        ? (event.target.value as TicketPriority)
                        : null,
                    })
                  }
                >
                  <option value="">Unset</option>
                  {PRIORITIES.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className={label} htmlFor="detail-team">
                  Team
                </label>
                <select
                  id="detail-team"
                  className={select}
                  value={ticket.team_id ?? ""}
                  disabled={busy}
                  onChange={(event) =>
                    void applyPatch({ team_id: event.target.value || null })
                  }
                >
                  <option value="">Unassigned</option>
                  {teams.map((team) => (
                    <option key={team.id} value={team.id}>
                      {team.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          {isInternal && (
            <RelatedTickets ticketId={ticket.id} onOpenTicket={onOpenTicket} />
          )}

          {isInternal && (
            <SuggestionPanel
              ticketId={ticket.id}
              suggestions={ticket.suggestions ?? []}
              onChanged={() => void load({ quiet: true })}
            />
          )}

          {isInternal && (
            <EscalatePanel
              ticketId={ticket.id}
              alreadyEscalated={ticket.status === "escalated"}
              onDone={() => void load({ quiet: true })}
            />
          )}

          <div>
            <h4 className="mb-2 text-xs font-semibold tracking-wide text-ink-soft uppercase">
              Original message
            </h4>
            <p className="rounded-lg border border-line bg-surface p-3 text-sm whitespace-pre-wrap text-ink-soft">
              {ticket.body}
            </p>
          </div>

          <div>
            <h4 className="mb-2 text-xs font-semibold tracking-wide text-ink-soft uppercase">
              Messages
            </h4>
            {ticket.messages.length === 0 ? (
              <p className="text-sm text-ink-soft">
                No replies yet. Start the conversation below.
              </p>
            ) : (
              <ol className="space-y-3">
                {ticket.messages.map((message) => (
                  <li
                    key={message.id}
                    className={cn(
                      "rounded-lg border p-3",
                      message.is_internal
                        ? "border-primary/40 bg-primary/5"
                        : "border-line bg-surface",
                    )}
                  >
                    <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-ink-soft">
                      <span className="font-medium text-ink capitalize">
                        {message.role}
                      </span>
                      <span>{formatDate(message.created_at)}</span>
                      {message.is_internal && (
                        <span className="rounded border border-primary/40 px-1.5 py-0.5 text-[10px] tracking-wide text-primary uppercase">
                          Internal note
                        </span>
                      )}
                    </div>
                    <p className="text-sm whitespace-pre-wrap text-ink-soft">
                      {message.body}
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </div>

          {actionError && (
            <p role="alert" className="text-xs text-red-400">
              {actionError}
            </p>
          )}

          <form
            onSubmit={onSubmitReply}
            className="space-y-3 border-t border-line pt-4"
          >
            <div>
              <label className={label} htmlFor="reply-body">
                {isInternal ? "Reply or internal note" : "Reply"}
              </label>
              <textarea
                id="reply-body"
                className={`${input} resize-y`}
                rows={3}
                maxLength={20000}
                required
                value={reply}
                disabled={busy}
                onChange={(event) => setReply(event.target.value)}
                placeholder={
                  isInternal
                    ? "Share what you found, or add a note for the team…"
                    : "Add more detail for the support team…"
                }
              />
            </div>

            {isInternal && (
              <label className="flex items-center gap-2 text-xs text-ink-soft">
                <input
                  type="checkbox"
                  className="size-4 accent-primary"
                  checked={internalNote}
                  disabled={busy}
                  onChange={(event) => setInternalNote(event.target.checked)}
                />
                Internal note (hidden from requesters)
              </label>
            )}

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="submit"
                className={buttonPrimary}
                disabled={busy || reply.trim().length === 0}
              >
                {busy ? "Sending…" : "Send reply"}
              </button>

              {!isInternal && ticket.status !== "closed" && (
                <button
                  type="button"
                  className={buttonDanger}
                  disabled={busy}
                  onClick={() => void applyPatch({ status: "closed" })}
                >
                  Close ticket
                </button>
              )}
            </div>
          </form>
        </div>
      )}
    </section>
  );
}
