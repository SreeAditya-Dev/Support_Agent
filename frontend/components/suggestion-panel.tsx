"use client";

import { useCallback, useEffect, useState } from "react";
import { Collapsible as CollapsiblePrimitive } from "radix-ui";
import {
  CheckIcon,
  ChevronDownIcon,
  InfoIcon,
  PenLineIcon,
  SparklesIcon,
  UserRoundCheckIcon,
  XIcon,
  type LucideIcon,
} from "lucide-react";

import {
  ApiError,
  acceptSuggestion,
  rejectSuggestion,
  streamSuggestion,
  type RejectReason,
  type Suggestion,
  type SuggestionStage,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextareaField } from "@/components/form-fields";
import { Markdown } from "@/components/markdown";
import { SuggestionSkeleton } from "@/components/skeletons";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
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

const STATUS_META: Record<
  Suggestion["status"],
  {
    label: string;
    icon: LucideIcon;
    variant: "default" | "secondary" | "outline" | "destructive";
  }
> = {
  pending: { label: "Draft", icon: PenLineIcon, variant: "default" },
  accepted: { label: "Sent", icon: CheckIcon, variant: "secondary" },
  rejected: { label: "Rejected", icon: XIcon, variant: "outline" },
  escalated: {
    label: "Needs a human",
    icon: UserRoundCheckIcon,
    variant: "destructive",
  },
};

// Show a chunk id the way the source chips do (first 8 characters): [e1526873-e71a-...] -> [e1526873].
function shortenCitations(text: string): string {
  return text.replace(/\[([0-9a-f]{8})(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\]/gi, "[$1]");
}

function confidence(value: number | null): string {
  if (value === null || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(0)}%`;
}

function StatusBadge({ status }: { status: Suggestion["status"] }) {
  const meta = STATUS_META[status];
  const Icon = meta.icon;
  return (
    <Badge variant={meta.variant}>
      <Icon data-icon="inline-start" />
      {meta.label}
    </Badge>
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
  // Per-draft open state; a draft not toggled yet is open only while it still needs a decision.
  const [openMap, setOpenMap] = useState<Record<string, boolean>>({});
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
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>AI draft</CardTitle>
            <CardDescription>
              Generated only from this organization&apos;s knowledge base.
            </CardDescription>
          </div>
          <Button
            type="button"
            onClick={() => void handleGenerate()}
            disabled={stage !== null}
          >
            {stage !== null ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <SparklesIcon data-icon="inline-start" />
            )}
            {stage !== null ? "Working…" : pending ? "Draft again" : "Draft a reply"}
          </Button>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-3">
        {stage !== null && (
          <div className="flex flex-col gap-2" aria-live="polite">
            <SuggestionSkeleton />
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <Spinner />
              {STAGE_COPY[stage]}
            </p>
          </div>
        )}

        {error && <ErrorAlert description={error} />}
        {notice && (
          <Alert>
            <InfoIcon />
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        )}

        {suggestions.length === 0 && stage === null && (
          <p className="text-sm text-muted-foreground">
            No drafts yet. Generation answers only from this org&apos;s knowledge
            base and refuses when the sources do not support an answer.
          </p>
        )}

        <ul className="flex flex-col gap-3">
          {suggestions.map((item) => (
            <li key={item.id} className="rounded-xl border">
              <CollapsiblePrimitive.Root
                open={openMap[item.id] ?? item.status === "pending"}
                onOpenChange={(open) =>
                  setOpenMap((current) => ({ ...current, [item.id]: open }))
                }
              >
              <CollapsiblePrimitive.Trigger className="group flex w-full items-center gap-2 rounded-xl p-4 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <div className="flex flex-1 flex-wrap items-center gap-x-2 gap-y-1.5 text-xs text-muted-foreground">
                <StatusBadge status={item.status} />
                <span className="font-mono">#{shortId(item.id)}</span>
                <span aria-hidden="true">·</span>
                <span className="tabular-nums">{formatDate(item.created_at)}</span>
                {item.confidence !== null && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span className="tabular-nums">
                      confidence {confidence(item.confidence)}
                    </span>
                  </>
                )}
                {item.groundedness !== null && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span className="tabular-nums">
                      grounded {confidence(item.groundedness)}
                    </span>
                  </>
                )}
              </div>
              <ChevronDownIcon
                aria-hidden="true"
                className="size-4 shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-180"
              />
              </CollapsiblePrimitive.Trigger>

              <CollapsiblePrimitive.Content className="flex flex-col gap-3 px-4 pb-4">
              {item.answer ? (
                <Markdown>{shortenCitations(item.answer)}</Markdown>
              ) : (
                <p className="text-sm text-muted-foreground">
                  No answer drafted.{" "}
                  {item.groundedness === null
                    ? "The knowledge base has nothing on this topic."
                    : "The draft could not be traced back to the sources."}
                </p>
              )}

              {item.citations.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                  <span>
                    {item.citations.length} source
                    {item.citations.length === 1 ? "" : "s"} cited:
                  </span>
                  {item.citations.map((id) => (
                    <Badge key={id} variant="outline" className="font-mono">
                      {shortId(id)}
                    </Badge>
                  ))}
                  {item.model && <span>· {item.model}</span>}
                </div>
              )}

              {item.status === "pending" && (
                <div className="flex flex-col gap-3">
                  <Separator />
                  {editing ? (
                    <TextareaField
                      id={`suggestion-edit-${item.id}`}
                      label="Your reply"
                      rows={5}
                      value={draft}
                      disabled={busyId !== null}
                      onChange={(event) => setDraft(event.target.value)}
                    />
                  ) : (
                    <div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setEditing(true)}
                        disabled={busyId !== null}
                      >
                        <PenLineIcon data-icon="inline-start" />
                        Edit before sending
                      </Button>
                    </div>
                  )}

                  <p className="text-xs text-muted-foreground">
                    Source ids like [e1526873] are removed from the message the customer receives.
                  </p>

                  <div className="flex flex-wrap items-end gap-2">
                    <Button
                      type="button"
                      onClick={() => void handleAccept(item)}
                      disabled={busyId !== null || draft.trim().length === 0}
                    >
                      {busyId === item.id && <Spinner data-icon="inline-start" />}
                      Accept and send
                    </Button>
                    <div className="w-full sm:w-56">
                      <SelectField
                        id={`suggestion-reason-${item.id}`}
                        label="Reject reason"
                        options={REJECT_REASONS}
                        value={reason}
                        disabled={busyId !== null}
                        onValueChange={(value) =>
                          setReason(value as RejectReason)
                        }
                      />
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => void handleReject(item)}
                      disabled={busyId !== null}
                    >
                      Reject
                    </Button>
                  </div>
                </div>
              )}

              {item.status === "accepted" && item.edited_answer && (
                <Badge variant="secondary" className="w-fit">
                  Sent with your edits
                </Badge>
              )}
              </CollapsiblePrimitive.Content>
              </CollapsiblePrimitive.Root>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
