"use client";

import { useState } from "react";

import {
  ApiError,
  escalateTicket,
  type Escalation,
  type EscalationReason,
} from "@/lib/api";
import {
  buttonDanger,
  buttonSubtle,
  card,
  input,
  label,
  select,
} from "@/lib/classes";
import { formatDate } from "@/lib/format";

const REASONS: Array<{ value: EscalationReason; label: string }> = [
  { value: "insufficient_context", label: "Nothing in the knowledge base covers this" },
  { value: "low_confidence", label: "Routing confidence was too low" },
  { value: "policy_risk", label: "Answering carries policy or legal risk" },
  { value: "customer_request", label: "Customer asked for a person" },
  { value: "complex_case", label: "Needs investigation beyond a first reply" },
  { value: "other", label: "Other" },
];

/**
 * Escalation with a handoff summary (PLAN §6.2).
 *
 * The summary is generated from the ticket and persisted as an *internal*
 * message, so the next agent inherits the context and the requester never sees
 * it. Escalating also moves the ticket to `escalated` and sets an SLA.
 */
export function EscalatePanel({
  ticketId,
  alreadyEscalated,
  onDone,
}: {
  ticketId: string;
  /** Hides the form once the ticket is escalated. */
  alreadyEscalated: boolean;
  /** Called after a successful escalation so the parent can refetch. */
  onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<EscalationReason>("insufficient_context");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Escalation | null>(null);

  async function submit() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const escalation = await escalateTicket(ticketId, {
        reason,
        note: note.trim() || undefined,
      });
      setCreated(escalation);
      setOpen(false);
      setNote("");
      onDone();
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        setError("Your session expired. Sign in again.");
      } else if (cause instanceof ApiError && cause.status === 403) {
        setError("Only owners and agents can escalate.");
      } else if (cause instanceof ApiError) {
        setError(cause.message);
      } else {
        setError("Could not escalate this ticket.");
      }
    } finally {
      setBusy(false);
    }
  }

  if (alreadyEscalated && !created) {
    return (
      <section className={`${card} p-4`}>
        <h2 className="text-sm font-semibold tracking-wide text-ink-soft uppercase">
          Escalation
        </h2>
        <p className="mt-1 text-xs text-ink-soft">
          This ticket is already escalated — the handoff summary is in the
          internal notes above.
        </p>
      </section>
    );
  }

  return (
    <section aria-labelledby="escalate-heading" className={`${card} p-4`}>
      <h2
        id="escalate-heading"
        className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
      >
        Escalation
      </h2>

      {created ? (
        <div className="mt-2 space-y-2">
          <p role="status" className="text-xs text-amber-400">
            Escalated. A handoff summary was added as an internal note
            {created.sla_due_at
              ? ` — due ${formatDate(created.sla_due_at)}`
              : ""}
            .
          </p>
          <div className="rounded-md border border-line bg-surface-2 p-2">
            <p className="mb-1 text-[11px] font-medium tracking-wide text-ink-soft uppercase">
              Handoff summary
            </p>
            <p className="text-xs whitespace-pre-wrap text-ink-soft">
              {created.summary}
            </p>
          </div>
        </div>
      ) : !open ? (
        <div className="mt-2">
          <p className="mb-2 text-xs text-ink-soft">
            Hand this ticket to a human with a summary of what was tried.
          </p>
          <button
            type="button"
            className={buttonDanger}
            onClick={() => setOpen(true)}
          >
            Escalate to a person
          </button>
        </div>
      ) : (
        <div className="mt-2 space-y-2">
          <div>
            <label className={label} htmlFor={`escalate-reason-${ticketId}`}>
              Reason
            </label>
            <select
              id={`escalate-reason-${ticketId}`}
              className={select}
              value={reason}
              disabled={busy}
              onChange={(event) =>
                setReason(event.target.value as EscalationReason)
              }
            >
              {REASONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className={label} htmlFor={`escalate-note-${ticketId}`}>
              Anything the next person should know (optional)
            </label>
            <textarea
              id={`escalate-note-${ticketId}`}
              className={`${input} resize-y`}
              rows={3}
              value={note}
              disabled={busy}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>

          {error && (
            <p role="alert" className="text-xs text-red-400">
              {error}
            </p>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={buttonDanger}
              onClick={() => void submit()}
              disabled={busy}
            >
              {busy ? "Escalating…" : "Escalate"}
            </button>
            <button
              type="button"
              className={buttonSubtle}
              onClick={() => setOpen(false)}
              disabled={busy}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
