"use client";

import { useCallback, useEffect, useState } from "react";

import {
  ApiError,
  acceptSuggestion,
  rejectSuggestion,
  streamSuggestion,
  type RejectReason,
  type Suggestion,
  type SuggestionStage,
} from "@/lib/api";
import { buttonGhost, buttonPrimary, buttonSubtle, card, input, label, select } from "@/lib/classes";
import { formatDate, shortId } from "@/lib/format";

const STAGE_COPY: Record<SuggestionStage, string> = {
  retrieving: "Searching the knowledge base…",
  generating: "Drafting an answer…",
  validating: "Checking every claim against the sources…",
};

const REJECT_REASONS: Array<{ value: RejectReason; label: string }> = [
  { value: "inaccurate", label: "Factually wrong" },
  { value: "unsupported", label: "Not supported by the sources" },
  { value: "too_vague", label: "Too vague to send" },
  { value: "wrong_tone", label: "Wrong tone" },
  { value: "other", label: "Other" },
];

const STATUS_COPY: Record<
  Suggestion["status"],
  { label: string; tone: string }
> = {
  pending: { label: "Draft", tone: "border-primary/40 text-primary" },
  accepted: { label: "Sent", tone: "border-emerald-400/40 text-emerald-400" },
  rejected: { label: "Rejected", tone: "border-line text-ink-soft" },
  escalated: { label: "Needs a human", tone: "border-amber-400/40 text-amber-400" },
};

function confidence(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(0)}%`;
}

function StatusPill({ status }: { status: Suggestion["status"] }) {
  const meta = STATUS_COPY[status];
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${meta.tone}`}
    >
      {meta.label}
    </span>
  );
}

/**
 * AI drafts for one ticket. The agent is always the one who sends: accepting a
 * draft posts it as their message, so the requester never receives unreviewed
 * model output (PLAN §6.3).
 */
export function SuggestionPanel({
  ticketId,
  suggestions,
  onChanged,
}: {
  ticketId: string;
  suggestions: Suggestion[];
  /** Called after generate/accept/reject so the parent can refetch the ticket. */
  onChanged: () => void;
}) {
  const [stage, setStage] = useState<SuggestionStage | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Only the newest pending draft is editable; older ones are history.
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState<RejectReason>("inaccurate");

  const pending = suggestions.find((item) => item.status === "pending") ?? null;

  useEffect(() => {
    setDraft(pending?.answer ?? "");
    setEditing(false);
  }, [pending?.id, pending?.answer]);

  const describe = useCallback((cause: unknown): string => {
    if (!(cause instanceof ApiError)) {
      return "Something went wrong. Try again.";
    }
    if (cause.isUnauthenticated) return "Your session expired. Sign in again.";
    if (cause.status === 403) return "Only owners and agents can draft replies.";
    if (cause.status === 404) return "That ticket no longer exists.";
    return cause.message;
  }, []);

  async function handleGenerate() {
    if (stage !== null) return;
    setError(null);
    setNotice(null);
    setStage("retrieving");
    try {
      const created = await streamSuggestion(ticketId, { onStage: setStage });
      setNotice(
        created.status === "pending"
          ? "Draft ready — review it before sending."
          : created.answer === null && created.groundedness === null
            ? "The knowledge base does not cover this. Add a source or answer manually."
            : "The draft failed the groundedness check and was not shown.",
      );
      onChanged();
    } catch (cause) {
      setError(describe(cause));
    } finally {
      setStage(null);
    }
  }

  async function handleAccept(suggestion: Suggestion) {
    if (busyId !== null) return;
    setBusyId(suggestion.id);
    setError(null);
    try {
      const edited = editing ? draft.trim() : undefined;
      await acceptSuggestion(suggestion.id, { answer: edited || undefined });
      setNotice("Sent as your reply.");
      onChanged();
    } catch (cause) {
      setError(describe(cause));
    } finally {
      setBusyId(null);
    }
  }

  async function handleReject(suggestion: Suggestion) {
    if (busyId !== null) return;
    setBusyId(suggestion.id);
    setError(null);
    try {
      await rejectSuggestion(suggestion.id, { reasonCode: reason });
      setNotice("Draft rejected. Nothing was sent.");
      onChanged();
    } catch (cause) {
      setError(describe(cause));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section aria-labelledby="suggestion-heading" className={`${card} p-4`}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="suggestion-heading"
          className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          AI draft
        </h2>
        <button
          type="button"
          className={buttonPrimary}
          onClick={() => void handleGenerate()}
          disabled={stage !== null}
        >
          {stage !== null ? "Working…" : pending ? "Draft again" : "Draft a reply"}
        </button>
      </div>

      {stage !== null && (
        <p role="status" aria-live="polite" className="text-xs text-ink-soft">
          {STAGE_COPY[stage]}
        </p>
      )}

      {error && (
        <p role="alert" className="text-xs text-red-400">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" aria-live="polite" className="text-xs text-ink-soft">
          {notice}
        </p>
      )}

      {suggestions.length === 0 && stage === null && (
        <p className="text-xs text-ink-soft">
          No drafts yet. Generation answers only from this org&apos;s knowledge base
          and refuses when the sources do not support an answer.
        </p>
      )}

      <ul className="mt-3 space-y-3">
        {suggestions.map((item) => (
          <li key={item.id} className="rounded-lg border border-line bg-surface p-3">
            <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-ink-soft">
              <StatusPill status={item.status} />
              <span className="font-mono">#{shortId(item.id)}</span>
              <span aria-hidden="true">·</span>
              <span>{formatDate(item.created_at)}</span>
              {item.confidence !== null && (
                <>
                  <span aria-hidden="true">·</span>
                  <span>confidence {confidence(item.confidence)}</span>
                </>
              )}
              {item.groundedness !== null && (
                <>
                  <span aria-hidden="true">·</span>
                  <span>grounded {confidence(item.groundedness)}</span>
                </>
              )}
            </div>

            {item.answer ? (
              <p className="text-sm whitespace-pre-wrap text-ink">{item.answer}</p>
            ) : (
              <p className="text-sm text-ink-soft">
                No answer drafted.{" "}
                {item.groundedness === null
                  ? "The knowledge base has nothing on this topic."
                  : "The draft could not be traced back to the sources."}
              </p>
            )}

            {item.citations.length > 0 && (
              <p className="mt-2 text-xs text-ink-soft">
                {item.citations.length} source
                {item.citations.length === 1 ? "" : "s"} cited:{" "}
                <span className="font-mono">
                  {item.citations.map((id) => shortId(id)).join(", ")}
                </span>
                {item.model && <span> · {item.model}</span>}
              </p>
            )}

            {item.status === "pending" && (
              <div className="mt-3 space-y-2 border-t border-line pt-3">
                {editing ? (
                  <div>
                    <label className={label} htmlFor={`suggestion-edit-${item.id}`}>
                      Your reply
                    </label>
                    <textarea
                      id={`suggestion-edit-${item.id}`}
                      className={`${input} resize-y`}
                      rows={5}
                      value={draft}
                      disabled={busyId !== null}
                      onChange={(event) => setDraft(event.target.value)}
                    />
                  </div>
                ) : (
                  <button
                    type="button"
                    className={buttonSubtle}
                    onClick={() => setEditing(true)}
                    disabled={busyId !== null}
                  >
                    Edit before sending
                  </button>
                )}

                <div className="flex flex-wrap items-end gap-2">
                  <button
                    type="button"
                    className={buttonPrimary}
                    onClick={() => void handleAccept(item)}
                    disabled={busyId !== null || draft.trim().length === 0}
                  >
                    {busyId === item.id ? "Sending…" : "Accept and send"}
                  </button>

                  <div className="flex items-end gap-2">
                    <div>
                      <label className={label} htmlFor={`suggestion-reason-${item.id}`}>
                        Reason
                      </label>
                      <select
                        id={`suggestion-reason-${item.id}`}
                        className={select}
                        value={reason}
                        disabled={busyId !== null}
                        onChange={(event) => setReason(event.target.value as RejectReason)}
                      >
                        {REJECT_REASONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </div>
                    <button
                      type="button"
                      className={buttonGhost}
                      onClick={() => void handleReject(item)}
                      disabled={busyId !== null}
                    >
                      Reject
                    </button>
                  </div>
                </div>
              </div>
            )}

            {item.status === "accepted" && item.edited_answer && (
              <p className="mt-2 text-xs text-ink-soft">
                Sent with your edits.
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
