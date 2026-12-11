"use client";

import { useState } from "react";
import Link from "next/link";
import { CheckIcon, UserRoundCheckIcon } from "lucide-react";

import {
  ApiError,
  escalateTicket,
  type Escalation,
  type EscalationReason,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextareaField } from "@/components/form-fields";
import {
  Alert,
  AlertDescription,
  AlertTitle,
} from "@/components/ui/alert";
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
import { formatDate } from "@/lib/format";

export const ESCALATION_REASONS: Array<{
  value: EscalationReason;
  label: string;
}> = [
  { value: "insufficient_context", label: "Nothing in the knowledge base covers this" },
  { value: "low_confidence", label: "Routing confidence was too low" },
  { value: "policy_risk", label: "Answering carries policy or legal risk" },
  { value: "customer_request", label: "Customer asked for a person" },
  { value: "complex_case", label: "Needs investigation beyond a first reply" },
  { value: "other", label: "Other" },
];

export const ESCALATION_REASON_LABELS: Record<EscalationReason, string> =
  Object.fromEntries(
    ESCALATION_REASONS.map((reason) => [reason.value, reason.label]),
  ) as Record<EscalationReason, string>;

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
      <Card>
        <CardHeader>
          <CardTitle>Escalation</CardTitle>
          <CardDescription>
            This ticket is with a human. The handoff summary is in the internal
            notes in the conversation below.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Alert>
            <UserRoundCheckIcon />
            <AlertTitle>Human review</AlertTitle>
            <AlertDescription>
              <p>
                Open the escalation queue to work every handed-off ticket in one
                place.
              </p>
              <Button asChild variant="outline" size="sm" className="w-fit">
                <Link href="/escalations">Open escalation queue</Link>
              </Button>
            </AlertDescription>
          </Alert>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Escalation</CardTitle>
        <CardDescription>
          Hand this ticket to a person with a summary of what was tried.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {created ? (
          <div className="flex flex-col gap-3">
            <Alert>
              <CheckIcon />
              <AlertTitle>Escalated</AlertTitle>
              <AlertDescription>
                <p>
                  A handoff summary was added as an internal note
                  {created.sla_due_at
                    ? ` — due ${formatDate(created.sla_due_at)}`
                    : ""}
                  .
                </p>
              </AlertDescription>
            </Alert>
            <div className="flex flex-col gap-1.5 rounded-xl border bg-muted/40 p-3">
              <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                Handoff summary
              </p>
              <p className="text-sm leading-relaxed whitespace-pre-wrap">
                {created.summary}
              </p>
            </div>
          </div>
        ) : !open ? (
          <div>
            <Button type="button" onClick={() => setOpen(true)}>
              <UserRoundCheckIcon data-icon="inline-start" />
              Escalate to a person
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            <FieldGroup className="gap-4">
              <SelectField
                id={`escalate-reason-${ticketId}`}
                label="Reason"
                options={ESCALATION_REASONS}
                value={reason}
                disabled={busy}
                onValueChange={(value) =>
                  setReason(value as EscalationReason)
                }
              />
              <TextareaField
                id={`escalate-note-${ticketId}`}
                label="Anything the next person should know"
                optional
                rows={3}
                value={note}
                disabled={busy}
                onChange={(event) => setNote(event.target.value)}
              />
            </FieldGroup>

            {error && <ErrorAlert description={error} />}

            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="destructive"
                onClick={() => void submit()}
                disabled={busy}
              >
                {busy && <Spinner data-icon="inline-start" />}
                {busy ? "Escalating…" : "Escalate ticket"}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setOpen(false)}
                disabled={busy}
              >
                Cancel
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
