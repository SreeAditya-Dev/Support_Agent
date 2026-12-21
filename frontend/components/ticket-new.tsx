"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeftIcon, SendIcon } from "lucide-react";
import { toast } from "sonner";

import { ApiError, createTicket } from "@/lib/api";

import { AppShell } from "@/components/app-shell";
import { ErrorAlert } from "@/components/error-alert";
import { TextField, TextareaField } from "@/components/form-fields";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter } from "@/components/ui/card";
import { FieldGroup } from "@/components/ui/field";
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";

const SUBJECT_MAX = 300;
const BODY_MAX = 20000;

const STEPS = [
  {
    title: "We receive it",
    body: "Your ticket is created and sent to the right team automatically.",
  },
  {
    title: "Someone reviews it",
    body: "Suggested answers come from our knowledge base and a person approves them before you see a reply.",
  },
  {
    title: "You reply here",
    body: "Follow the conversation under My tickets. You can answer or close the ticket at any time.",
  },
] as const;

const COUNTER_VISIBLE_AT = 0.8;
const COUNTER_ANNOUNCED_AT = 0.9;

/**
 * Hint under a field, wired to it through `aria-describedby` (the `id`). The counter is
 * noise at the start of typing, so it appears only near the limit; assistive tech hears
 * the remaining count once, politely, at 90%.
 */
function Hint({
  id,
  text,
  length,
  max,
}: {
  id: string;
  text: string;
  length: number;
  max: number;
}) {
  return (
    <span className="flex items-baseline justify-between gap-4">
      <span id={id}>{text}</span>
      {length >= max * COUNTER_VISIBLE_AT && (
        <span className="shrink-0 tabular-nums" aria-hidden="true">
          {length}/{max}
        </span>
      )}
      <span className="sr-only" aria-live="polite">
        {length >= max * COUNTER_ANNOUNCED_AT ? `${max - length} characters left` : ""}
      </span>
    </span>
  );
}

function Required({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children} <span className="font-normal text-muted-foreground">(required)</span>
    </>
  );
}

/** Dedicated "open a ticket" page for requesters; lands on the new ticket in My tickets. */
export function TicketNew() {
  const router = useRouter();
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const ready = subject.trim().length > 0 && body.trim().length > 0;

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || !ready) return;

    setPending(true);
    setError(null);
    try {
      // Requesters have no reason to pick a channel; this page is the web channel.
      const ticket = await createTicket({
        subject: subject.trim(),
        body: body.trim(),
        channel: "web",
      });
      toast.success("Ticket submitted");
      // Stay disabled while navigating so a second click cannot file a duplicate.
      router.push(`/?ticket=${ticket.id}`);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not submit the ticket. Check your connection and try again.",
      );
      setPending(false);
    }
  }

  return (
    <AppShell
      title="New ticket"
      description="Tell us what is going wrong and we will get it to the right team."
      actions={
        <Button asChild variant="outline">
          <Link href="/">
            <ArrowLeftIcon data-icon="inline-start" />
            My tickets
          </Link>
        </Button>
      }
    >
      <div className="grid items-start gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Card>
          <form onSubmit={onSubmit}>
            <CardContent className="flex flex-col gap-6">
              <FieldGroup className="gap-6">
                <TextField
                  id="ticket-subject"
                  label={<Required>Subject</Required>}
                  aria-describedby="ticket-subject-hint"
                  value={subject}
                  onChange={(event) => setSubject(event.target.value)}
                  required
                  autoFocus
                  maxLength={SUBJECT_MAX}
                  placeholder="Charged twice for the same order"
                  description={
                    <Hint
                      id="ticket-subject-hint"
                      text="A short summary of the problem."
                      length={subject.length}
                      max={SUBJECT_MAX}
                    />
                  }
                />
                <TextareaField
                  id="ticket-body"
                  label={<Required>What happened?</Required>}
                  aria-describedby="ticket-body-hint"
                  value={body}
                  onChange={(event) => setBody(event.target.value)}
                  required
                  className="min-h-48"
                  maxLength={BODY_MAX}
                  placeholder="I see two charges on my invoice for order 1042…"
                  description={
                    <Hint
                      id="ticket-body-hint"
                      text="Include order or invoice numbers, what you expected, and what happened instead."
                      length={body.length}
                      max={BODY_MAX}
                    />
                  }
                />
              </FieldGroup>

              {error && <ErrorAlert description={error} />}
            </CardContent>

            <CardFooter className="justify-end gap-2 pt-6">
              <Button asChild variant="ghost" disabled={pending}>
                <Link href="/">Cancel</Link>
              </Button>
              <Button type="submit" disabled={pending || !ready}>
                {pending ? (
                  <Spinner data-icon="inline-start" />
                ) : (
                  <SendIcon data-icon="inline-start" />
                )}
                {pending ? "Submitting…" : "Submit ticket"}
              </Button>
            </CardFooter>
          </form>
        </Card>

        <aside aria-labelledby="next-steps" className="flex flex-col gap-4 lg:pt-2">
          <h2 id="next-steps" className="text-sm font-semibold">
            What happens next
          </h2>
          <ol className="flex flex-col gap-4">
            {STEPS.map((step, index) => (
              <li key={step.title} className="flex gap-3">
                <span
                  aria-hidden="true"
                  className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-foreground tabular-nums"
                >
                  {index + 1}
                </span>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <p className="text-sm font-medium">{step.title}</p>
                  <p className="text-sm text-pretty text-muted-foreground">{step.body}</p>
                </div>
              </li>
            ))}
          </ol>
          <Separator />
          <p className="text-sm text-muted-foreground">
            Never include passwords or full card numbers. We will never ask for them.
          </p>
        </aside>
      </div>
    </AppShell>
  );
}
