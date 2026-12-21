"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  CheckIcon,
  CircleXIcon,
  LockIcon,
  MessageSquareIcon,
  SendIcon,
  UserRoundCheckIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  addMessage,
  ApiError,
  claimTicket,
  getEscalation,
  getTicket,
  patchTicket,
  type EscalationRecord,
  type Team,
  type TicketDetail,
  type TicketPatch,
  type TicketPriority,
  type TicketStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { formatDate, shortId } from "@/lib/format";

import { ErrorAlert } from "@/components/error-alert";
import {
  ESCALATION_REASON_LABELS,
  EscalatePanel,
} from "@/components/escalate-panel";
import { SelectField, TextareaField } from "@/components/form-fields";
import { Markdown } from "@/components/markdown";
import { RelatedTickets } from "@/components/related-tickets";
import { TicketDetailSkeleton } from "@/components/skeletons";
import { SuggestionPanel } from "@/components/suggestion-panel";
import { TicketStatusBadge } from "@/components/ticket-status-badge";
import {
  Alert,
  AlertDescription,
  AlertTitle,
} from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Field, FieldContent, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";

const STATUS_OPTIONS = [
  { value: "new", label: "New" },
  { value: "open", label: "Open" },
  { value: "pending", label: "Pending" },
  { value: "resolved", label: "Resolved" },
  { value: "escalated", label: "Escalated" },
  { value: "closed", label: "Closed" },
] satisfies Array<{ value: TicketStatus; label: string }>;

const PRIORITY_OPTIONS = [
  { value: "low", label: "Low" },
  { value: "normal", label: "Normal" },
  { value: "high", label: "High" },
  { value: "urgent", label: "Urgent" },
] satisfies Array<{ value: TicketPriority; label: string }>;

type DetailState = "loading" | "ready" | "error";
type EscalationState = "idle" | "loading" | "ready";

export function TicketDetailPanel({
  ticketId,
  teams,
  isInternal,
  onChanged,
  onOpenTicket,
  showResolutionAction = false,
}: {
  ticketId: string | null;
  teams: Team[];
  isInternal: boolean;
  /** Called after any write so the list can refresh (status/team changes). */
  onChanged: () => void;
  /** Jump to another ticket from the related list. */
  onOpenTicket?: (ticketId: string) => void;
  /** Human-resolution mode: show the escalation context and a resolve action. */
  showResolutionAction?: boolean;
}) {
  const router = useRouter();
  const { refresh, user } = useAuth();
  const [ticket, setTicket] = useState<TicketDetail | null>(null);
  const [state, setState] = useState<DetailState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reply, setReply] = useState("");
  const [internalNote, setInternalNote] = useState(false);
  const [escalationRecord, setEscalationRecord] =
    useState<EscalationRecord | null>(null);
  const [escalationState, setEscalationState] = useState<EscalationState>("idle");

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

  // Escalation context (reason / SLA / confidence at handoff) for the
  // human-resolution view. A 404 simply means the ticket was never escalated.
  useEffect(() => {
    if (!ticketId || !showResolutionAction) {
      setEscalationRecord(null);
      setEscalationState("idle");
      return;
    }
    let active = true;
    setEscalationState("loading");
    getEscalation(ticketId)
      .then((record) => {
        if (!active) return;
        setEscalationRecord(record);
        setEscalationState("ready");
      })
      .catch(() => {
        if (!active) return;
        setEscalationRecord(null);
        setEscalationState("ready");
      });
    return () => {
      active = false;
    };
  }, [ticketId, showResolutionAction]);

  /** Runs one ticket change and shows the result; returns whether it succeeded. */
  async function applyChange(
    change: (ticketId: string) => Promise<TicketDetail>,
  ): Promise<boolean> {
    if (!ticket) return false;
    setBusy(true);
    setActionError(null);
    try {
      setTicket(await change(ticket.id));
      onChanged();
      return true;
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return false;
      }
      // Someone else changed the ticket first: show who holds it now.
      if (cause instanceof ApiError && cause.status === 409) void load({ quiet: true });
      setActionError(
        cause instanceof ApiError ? cause.message : "Could not update the ticket.",
      );
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function applyPatch(patch: TicketPatch) {
    const updated = await applyChange((id) => patchTicket(id, patch));
    if (!updated) return;
    if (patch.status === "resolved") toast.success("Ticket resolved");
    if (patch.status === "closed") toast.success("Ticket closed");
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
      toast.success(isInternal && internalNote ? "Internal note added" : "Reply sent");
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
      <Card aria-labelledby="ticket-detail-heading">
        <CardContent>
          <Empty className="p-4">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <MessageSquareIcon />
              </EmptyMedia>
              <EmptyTitle id="ticket-detail-heading">No ticket selected</EmptyTitle>
              <EmptyDescription>
                Select a ticket to read its messages and reply.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        </CardContent>
      </Card>
    );
  }

  const slaOverdue =
    escalationRecord?.sla_due_at !== null &&
    escalationRecord?.sla_due_at !== undefined &&
    new Date(escalationRecord.sla_due_at).getTime() < Date.now() &&
    ticket?.status === "escalated";

  return (
    <Card aria-labelledby="ticket-detail-heading" aria-busy={busy}>
      <h2 id="ticket-detail-heading" className="sr-only">
        Conversation
      </h2>

      {state === "loading" && (
        <CardContent>
          <TicketDetailSkeleton />
        </CardContent>
      )}

      {state === "error" && (
        <CardContent>
          <ErrorAlert
            description={loadError ?? "Could not load this ticket."}
            onRetry={() => void load()}
          />
        </CardContent>
      )}

      {state === "ready" && ticket && (
        <>
          <CardHeader>
            <CardTitle className="text-xl text-balance">{ticket.subject}</CardTitle>
            <CardDescription className="flex flex-wrap items-center gap-1.5">
              <Badge variant="outline" className="font-mono">
                #{shortId(ticket.id)}
              </Badge>
              <Badge variant="secondary" className="tabular-nums">
                {formatDate(ticket.created_at)}
              </Badge>
              {isInternal && (
                <>
                  <Badge variant="secondary" className="capitalize">
                    {ticket.channel}
                  </Badge>
                  <Badge variant="outline">{ticket.team ?? "Unassigned"}</Badge>
                  {ticket.priority && (
                    <Badge variant="secondary" className="capitalize">
                      {ticket.priority}
                    </Badge>
                  )}
                  {ticket.confidence !== null && (
                    <Badge variant="outline" className="tabular-nums">
                      confidence {ticket.confidence.toFixed(2)}
                    </Badge>
                  )}
                </>
              )}
            </CardDescription>
            <CardAction className="flex flex-wrap items-center gap-2 sm:flex-col sm:items-end">
              <TicketStatusBadge
                status={ticket.status}
                audience={isInternal ? "agent" : "requester"}
              />
              {isInternal && user && ticket.assignee_id === null && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => void applyChange(claimTicket)}
                >
                  <UserRoundCheckIcon data-icon="inline-start" />
                  Assign to me
                </Button>
              )}
              {isInternal && user && ticket.assignee_id === user.id && (
                <Badge variant="secondary">Assigned to you</Badge>
              )}
              {showResolutionAction && ticket.status === "escalated" && (
                <Button
                  type="button"
                  size="sm"
                  disabled={busy}
                  onClick={() => void applyPatch({ status: "resolved" })}
                >
                  {busy ? (
                    <Spinner data-icon="inline-start" />
                  ) : (
                    <CheckIcon data-icon="inline-start" />
                  )}
                  Mark resolved
                </Button>
              )}
            </CardAction>
          </CardHeader>

          <CardContent className="flex flex-col gap-6">
            {showResolutionAction && escalationState === "loading" && (
              <Skeleton className="h-24 w-full" aria-hidden="true" />
            )}

            {showResolutionAction && escalationRecord && (
              <Alert>
                <UserRoundCheckIcon />
                <AlertTitle>
                  {slaOverdue ? "Escalated · SLA overdue" : "Escalated to a human"}
                </AlertTitle>
                <AlertDescription>
                  <p>
                    {ESCALATION_REASON_LABELS[escalationRecord.reason]} —
                    handed off {formatDate(escalationRecord.created_at)}. Read
                    the handoff summary in the internal notes, reply, then mark
                    the ticket resolved.
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="secondary">
                      {ESCALATION_REASON_LABELS[escalationRecord.reason]}
                    </Badge>
                    {escalationRecord.sla_due_at && (
                      <Badge
                        variant={slaOverdue ? "destructive" : "outline"}
                        className="tabular-nums"
                      >
                        SLA due {formatDate(escalationRecord.sla_due_at)}
                      </Badge>
                    )}
                    {escalationRecord.confidence !== null && (
                      <Badge variant="outline" className="tabular-nums">
                        confidence at handoff{" "}
                        {(escalationRecord.confidence * 100).toFixed(0)}%
                      </Badge>
                    )}
                  </div>
                </AlertDescription>
              </Alert>
            )}

            {isInternal && (
              <div className="grid gap-3 sm:grid-cols-3">
                <SelectField
                  id="detail-status"
                  label="Status"
                  options={STATUS_OPTIONS}
                  value={ticket.status}
                  disabled={busy}
                  onValueChange={(value) =>
                    void applyPatch({ status: value as TicketStatus })
                  }
                />
                <SelectField
                  id="detail-priority"
                  label="Priority"
                  options={PRIORITY_OPTIONS}
                  value={ticket.priority ?? ""}
                  emptyValue=""
                  unsetLabel="Unset"
                  disabled={busy}
                  onValueChange={(value) =>
                    void applyPatch({
                      priority: value ? (value as TicketPriority) : null,
                    })
                  }
                />
                <SelectField
                  id="detail-team"
                  label="Team"
                  options={teams.map((team) => ({
                    value: team.id,
                    label: team.name,
                  }))}
                  value={ticket.team_id ?? ""}
                  emptyValue=""
                  unsetLabel="Unassigned"
                  disabled={busy}
                  onValueChange={(value) =>
                    void applyPatch({ team_id: value || null })
                  }
                />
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

            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold">Original message</h3>
              <p className="rounded-xl border bg-muted/40 p-4 text-sm leading-relaxed whitespace-pre-wrap text-muted-foreground">
                {ticket.body}
              </p>
            </div>

            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold">Messages</h3>
              {ticket.messages.length === 0 ? (
                <p className="text-sm text-muted-foreground text-pretty">
                  {isInternal
                    ? "No replies yet. Start the conversation below."
                    : "We have your ticket. A person reviews it before anyone replies, and the reply will appear here. You can add more detail below at any time."}
                </p>
              ) : (
                <ol className="flex flex-col gap-3">
                  {ticket.messages.map((message) => (
                    <li
                      key={message.id}
                      className={cn(
                        "flex flex-col gap-2 rounded-xl border p-4",
                        message.is_internal
                          ? "border-primary/40 bg-accent/60"
                          : "bg-muted/30",
                      )}
                    >
                      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                        <Badge
                          variant={message.is_internal ? "default" : "secondary"}
                          className="capitalize"
                        >
                          {message.role}
                        </Badge>
                        {message.is_internal && (
                          <Badge variant="outline">
                            <LockIcon data-icon="inline-start" />
                            Internal note
                          </Badge>
                        )}
                        <span className="tabular-nums">
                          {formatDate(message.created_at)}
                        </span>
                      </div>
                      <Markdown>{message.body}</Markdown>
                    </li>
                  ))}
                </ol>
              )}
            </div>

            {actionError && <ErrorAlert description={actionError} />}

            <div className="flex flex-col gap-4">
              <Separator />
              <form
                onSubmit={onSubmitReply}
                className="flex flex-col gap-3"
              >
                <TextareaField
                  id="reply-body"
                  label={isInternal ? "Reply or internal note" : "Reply"}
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

                {isInternal && (
                  <Field orientation="horizontal">
                    <Checkbox
                      id="internal-note"
                      checked={internalNote}
                      disabled={busy}
                      onCheckedChange={(checked) =>
                        setInternalNote(checked === true)
                      }
                    />
                    <FieldContent>
                      <FieldLabel htmlFor="internal-note">
                        Internal note
                      </FieldLabel>
                      <FieldDescription>
                        Hidden from requesters — use for handoff context.
                      </FieldDescription>
                    </FieldContent>
                  </Field>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="submit"
                    disabled={busy || reply.trim().length === 0}
                  >
                    {busy ? (
                      <Spinner data-icon="inline-start" />
                    ) : (
                      <SendIcon data-icon="inline-start" />
                    )}
                    {busy ? "Sending…" : "Send reply"}
                  </Button>

                  {!isInternal && ticket.status !== "closed" && (
                    <AlertDialog>
                      <AlertDialogTrigger asChild>
                        <Button type="button" variant="outline" disabled={busy}>
                          <CircleXIcon data-icon="inline-start" />
                          Close ticket
                        </Button>
                      </AlertDialogTrigger>
                      <AlertDialogContent>
                        <AlertDialogHeader>
                          <AlertDialogTitle>Close this ticket?</AlertDialogTitle>
                          <AlertDialogDescription>
                            Close it only if you no longer need help with this. To keep the
                            conversation going, send a reply instead.
                          </AlertDialogDescription>
                        </AlertDialogHeader>
                        <AlertDialogFooter>
                          <AlertDialogCancel>Keep open</AlertDialogCancel>
                          <AlertDialogAction
                            onClick={() => void applyPatch({ status: "closed" })}
                          >
                            Close ticket
                          </AlertDialogAction>
                        </AlertDialogFooter>
                      </AlertDialogContent>
                    </AlertDialog>
                  )}
                </div>
              </form>
            </div>
          </CardContent>
        </>
      )}
    </Card>
  );
}
