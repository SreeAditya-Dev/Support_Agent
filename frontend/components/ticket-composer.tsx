"use client";

import { useState } from "react";

import { ApiError, createTicket, type TicketChannel } from "@/lib/api";
import { buttonPrimary, card, input, label, select } from "@/lib/classes";

const CHANNELS: TicketChannel[] = ["web", "email", "api"];

/** Requester/agent "open a ticket" form. Channel defaults to web. */
export function TicketComposer({
  onCreated,
}: {
  onCreated: (ticketId: string) => void;
}) {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [channel, setChannel] = useState<TicketChannel>("web");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    setPending(true);
    setError(null);
    try {
      const ticket = await createTicket({
        subject: subject.trim(),
        body: body.trim(),
        channel,
      });
      setSubject("");
      setBody("");
      setChannel("web");
      onCreated(ticket.id);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not create the ticket. Try again.",
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <section aria-labelledby="new-ticket-heading" className={`${card} p-4`}>
      <h2
        id="new-ticket-heading"
        className="mb-4 text-sm font-semibold tracking-wide text-ink-soft uppercase"
      >
        New ticket
      </h2>

      <form onSubmit={onSubmit} className="space-y-3">
        <div>
          <label className={label} htmlFor="ticket-subject">
            Subject
          </label>
          <input
            id="ticket-subject"
            className={input}
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
            required
            maxLength={300}
            placeholder="Charged twice for the same order"
          />
        </div>

        <div>
          <label className={label} htmlFor="ticket-body">
            Message
          </label>
          <textarea
            id="ticket-body"
            className={`${input} resize-y`}
            value={body}
            onChange={(event) => setBody(event.target.value)}
            required
            rows={4}
            maxLength={20000}
            placeholder="I see two charges on my invoice…"
          />
        </div>

        <div>
          <label className={label} htmlFor="ticket-channel">
            Channel
          </label>
          <select
            id="ticket-channel"
            className={select}
            value={channel}
            onChange={(event) => setChannel(event.target.value as TicketChannel)}
          >
            {CHANNELS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>

        <button type="submit" className={`${buttonPrimary} w-full`} disabled={pending}>
          {pending ? "Creating…" : "Create ticket"}
        </button>

        {error && (
          <p role="alert" className="text-xs text-red-400">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}
