"use client";

import { useState } from "react";
import { PlusIcon } from "lucide-react";
import { toast } from "sonner";

import { ApiError, createTicket, type TicketChannel } from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextField, TextareaField } from "@/components/form-fields";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { FieldGroup } from "@/components/ui/field";
import { Spinner } from "@/components/ui/spinner";

const CHANNELS: Array<{ value: TicketChannel; label: string }> = [
  { value: "web", label: "Web" },
  { value: "email", label: "Email" },
  { value: "api", label: "API" },
];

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
      toast.success("Ticket created");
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
    <Card>
      <CardHeader>
        <CardTitle>New ticket</CardTitle>
        <CardDescription>Opened tickets appear in the list below.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          <FieldGroup className="gap-4">
            <TextField
              id="ticket-subject"
              label="Subject"
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
              required
              maxLength={300}
              placeholder="Charged twice for the same order"
            />
            <TextareaField
              id="ticket-body"
              label="Message"
              value={body}
              onChange={(event) => setBody(event.target.value)}
              required
              rows={4}
              maxLength={20000}
              placeholder="I see two charges on my invoice…"
            />
            <SelectField
              id="ticket-channel"
              label="Channel"
              options={CHANNELS}
              value={channel}
              onValueChange={(value) => setChannel(value as TicketChannel)}
            />
          </FieldGroup>

          {error && <ErrorAlert description={error} />}

          <Button type="submit" className="w-full" disabled={pending}>
            {pending ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <PlusIcon data-icon="inline-start" />
            )}
            {pending ? "Creating…" : "Create ticket"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
