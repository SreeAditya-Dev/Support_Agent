"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { ChevronRightIcon, ScrollTextIcon, XIcon } from "lucide-react";

import {
  ApiError,
  listAudit,
  type AuditEntry,
  type AuditPage,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { formatDate, shortId } from "@/lib/format";
import { cn } from "@/lib/utils";

import { ErrorAlert } from "@/components/error-alert";
import { TextField } from "@/components/form-fields";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

type LoadState = "loading" | "ready" | "error";

type Filters = {
  action: string;
  entity: string;
  since: string;
  until: string;
};

const EMPTY_FILTERS: Filters = { action: "", entity: "", since: "", until: "" };

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") {
    return value.length > 48 ? `"${value.slice(0, 48)}…"` : `"${value}"`;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return `${value.length} ${value.length === 1 ? "item" : "items"}`;
  }
  return "object";
}

function changedKeys(entry: AuditEntry): string[] {
  const before = entry.before ?? {};
  const after = entry.after ?? {};
  const keys = Array.from(
    new Set([...Object.keys(before), ...Object.keys(after)]),
  );
  return keys.filter(
    (key) => JSON.stringify(before[key]) !== JSON.stringify(after[key]),
  );
}

function summarize(entry: AuditEntry): string {
  const before = entry.before ?? {};
  const after = entry.after ?? {};
  const keys = changedKeys(entry);
  if (keys.length === 0) {
    const metaKeys = Object.keys(entry.metadata ?? {});
    if (metaKeys.length > 0) return `Recorded ${metaKeys.join(", ")}`;
    return "No field changes recorded";
  }
  const shown = keys.slice(0, 2).map((key) => {
    const hasBefore = key in before;
    const hasAfter = key in after;
    if (!hasBefore) return `${key}: ${formatValue(after[key])}`;
    if (!hasAfter) return `${key} removed`;
    return `${key}: ${formatValue(before[key])} → ${formatValue(after[key])}`;
  });
  const rest = keys.length - shown.length;
  return `${shown.join(" · ")}${rest > 0 ? ` · +${rest} more` : ""}`;
}

function prettify(value: unknown): string {
  if (value === undefined) return "—";
  try {
    return JSON.stringify(value, null, 2) ?? "—";
  } catch {
    return String(value);
  }
}

function toIsoBoundary(dateValue: string, endOfDay: boolean): string | undefined {
  if (!dateValue) return undefined;
  const date = new Date(
    `${dateValue}T${endOfDay ? "23:59:59.999" : "00:00:00.000"}`,
  );
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toISOString();
}

function AuditSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2">
      <span role="status" className="sr-only">
        Loading audit log
      </span>
      {Array.from({ length: 6 }, (_, index) => (
        <div
          key={index}
          className="flex items-center gap-4 rounded-lg border p-3"
          aria-hidden="true"
        >
          <Skeleton className="hidden h-4 w-28 sm:block" />
          <Skeleton className="h-4 w-24" />
          <Skeleton className="h-4 w-32" />
          <Skeleton className="hidden h-4 w-20 md:block" />
          <Skeleton className="h-4 flex-1" />
        </div>
      ))}
    </div>
  );
}

function AuditDetailSheet({
  entry,
  onOpenChange,
}: {
  entry: AuditEntry | null;
  onOpenChange: (open: boolean) => void;
}) {
  const before = entry?.before ?? {};
  const after = entry?.after ?? {};
  const keys = entry
    ? Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))
    : [];
  const metadataKeys = entry ? Object.keys(entry.metadata ?? {}) : [];

  return (
    <Sheet open={entry !== null} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-2xl">
        {entry && (
          <>
            <SheetHeader className="border-b p-4 pr-12">
              <SheetTitle className="font-mono text-base break-all">
                {entry.action}
              </SheetTitle>
              <SheetDescription>
                {formatDate(entry.created_at)} ·{" "}
                {entry.actor_name || "System"} · {entry.entity}
                {entry.entity_id ? ` ${shortId(entry.entity_id)}` : ""}
              </SheetDescription>
            </SheetHeader>
            <ScrollArea className="min-h-0 flex-1">
              <div className="flex flex-col gap-4 p-4">
                {keys.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    No before/after payload was recorded for this event.
                  </p>
                ) : (
                  keys.map((key) => {
                    const changed = changedKeys(entry).includes(key);
                    const hasBefore = key in before;
                    const hasAfter = key in after;
                    return (
                      <div key={key} className="rounded-lg border">
                        <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
                          <span className="font-mono text-xs break-all">
                            {key}
                          </span>
                          <Badge variant={changed ? "default" : "outline"}>
                            {changed ? "Changed" : "Unchanged"}
                          </Badge>
                        </div>
                        <div className="grid sm:grid-cols-2">
                          <div className="border-b p-3 sm:border-r sm:border-b-0">
                            <p className="mb-1 text-xs font-medium text-muted-foreground">
                              Before
                            </p>
                            <pre
                              className={cn(
                                "font-mono text-xs break-all whitespace-pre-wrap",
                                !hasBefore && "text-muted-foreground",
                              )}
                            >
                              {hasBefore ? prettify(before[key]) : "—"}
                            </pre>
                          </div>
                          <div className="p-3">
                            <p className="mb-1 text-xs font-medium text-muted-foreground">
                              After
                            </p>
                            <pre
                              className={cn(
                                "font-mono text-xs break-all whitespace-pre-wrap",
                                !hasAfter && "text-muted-foreground",
                              )}
                            >
                              {hasAfter ? prettify(after[key]) : "—"}
                            </pre>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}

                {metadataKeys.length > 0 && (
                  <div className="flex flex-col gap-2">
                    <p className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                      Metadata
                    </p>
                    <pre className="rounded-lg border bg-muted/30 p-3 font-mono text-xs break-all whitespace-pre-wrap">
                      {prettify(entry.metadata)}
                    </pre>
                  </div>
                )}

                <p className="text-xs text-muted-foreground">
                  Secrets are redacted before audit rows are stored.
                </p>
              </div>
            </ScrollArea>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

export function AuditTable() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [selected, setSelected] = useState<AuditEntry | null>(null);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  const params = useMemo(
    () => ({
      action: applied.action.trim() || undefined,
      entity: applied.entity.trim() || undefined,
      since: toIsoBoundary(applied.since, false),
      until: toIsoBoundary(applied.until, true),
    }),
    [applied],
  );

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);
    setMoreError(null);
    listAudit({ ...params, limit: 50 })
      .then((page: AuditPage) => {
        if (!active) return;
        setEntries(page.items);
        setNextCursor(page.next_cursor);
        setState("ready");
      })
      .catch(async (cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.isUnauthenticated) {
          await handleSessionLost();
          return;
        }
        setLoadError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load the audit log. Try refreshing.",
        );
        setState("error");
      });
    return () => {
      active = false;
    };
  }, [params, reloadToken, handleSessionLost]);

  async function handleLoadMore() {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await listAudit({
        ...params,
        cursor: nextCursor,
        limit: 50,
      });
      setEntries((current) => [...current, ...page.items]);
      setNextCursor(page.next_cursor);
    } catch (cause) {
      setMoreError(
        cause instanceof ApiError
          ? cause.message
          : "Could not load more entries. Try again.",
      );
    } finally {
      setLoadingMore(false);
    }
  }

  const hasDraftFilters = Object.values(draft).some((value) => value.trim());

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setApplied({ ...draft });
  }

  function clearFilters() {
    setDraft(EMPTY_FILTERS);
    setApplied(EMPTY_FILTERS);
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Security
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            Audit
          </h2>
          <p className="text-sm text-muted-foreground">
            Every administrative change, newest first. Open a row to see the
            before and after values.
          </p>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Audit log</CardTitle>
          <CardDescription>
            Filter by action, entity, or date range. Results are cursor
            paginated.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-5">
          <form
            onSubmit={applyFilters}
            className="flex flex-col gap-4"
            aria-label="Audit filters"
          >
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <TextField
                id="audit-action"
                label="Action"
                value={draft.action}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    action: event.target.value,
                  }))
                }
                placeholder="provider.created"
                disabled={state === "loading"}
                className="h-11 font-mono text-xs"
              />
              <TextField
                id="audit-entity"
                label="Entity"
                value={draft.entity}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    entity: event.target.value,
                  }))
                }
                placeholder="model_binding"
                disabled={state === "loading"}
                className="h-11 font-mono text-xs"
              />
              <TextField
                id="audit-since"
                label="From"
                type="date"
                value={draft.since}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    since: event.target.value,
                  }))
                }
                disabled={state === "loading"}
                className="h-11"
              />
              <TextField
                id="audit-until"
                label="To"
                type="date"
                value={draft.until}
                onChange={(event) =>
                  setDraft((current) => ({
                    ...current,
                    until: event.target.value,
                  }))
                }
                disabled={state === "loading"}
                className="h-11"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="submit"
                className="h-11"
                disabled={state === "loading"}
              >
                Apply filters
              </Button>
              <Button
                type="button"
                variant="outline"
                className="h-11"
                onClick={clearFilters}
                disabled={state === "loading" || !hasDraftFilters}
              >
                <XIcon data-icon="inline-start" />
                Clear filters
              </Button>
            </div>
          </form>

          {state === "loading" && <AuditSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={loadError ?? "Could not load the audit log."}
              onRetry={() => setReloadToken((token) => token + 1)}
            />
          )}

          {state === "ready" && entries.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <ScrollTextIcon />
                </EmptyMedia>
                <EmptyTitle>No audit entries</EmptyTitle>
                <EmptyDescription>
                  {hasDraftFilters || Object.keys(params).some((key) => params[key as keyof typeof params])
                    ? "No changes match these filters. Clear them to see the full log."
                    : "Administrative changes will appear here as they happen."}
                </EmptyDescription>
              </EmptyHeader>
              {(hasDraftFilters ||
                Object.keys(params).some(
                  (key) => params[key as keyof typeof params],
                )) && (
                <EmptyContent>
                  <Button
                    type="button"
                    variant="outline"
                    className="h-11"
                    onClick={clearFilters}
                  >
                    Clear filters
                  </Button>
                </EmptyContent>
              )}
            </Empty>
          )}

          {state === "ready" && entries.length > 0 && (
            <>
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Time</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Entity</TableHead>
                    <TableHead>Summary</TableHead>
                    <TableHead className="w-12">
                      <span className="sr-only">Open details</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {entries.map((entry) => (
                    <TableRow
                      key={entry.id}
                      className="cursor-pointer"
                      onClick={() => setSelected(entry)}
                    >
                      <TableCell className="text-xs whitespace-nowrap text-muted-foreground">
                        {formatDate(entry.created_at)}
                      </TableCell>
                      <TableCell className="text-sm whitespace-nowrap">
                        {entry.actor_name || (
                          <span className="text-muted-foreground">System</span>
                        )}
                      </TableCell>
                      <TableCell className="py-3 whitespace-normal">
                        <button
                          type="button"
                          aria-haspopup="dialog"
                          onClick={(event) => {
                            event.stopPropagation();
                            setSelected(entry);
                          }}
                          className="min-h-11 rounded-md text-left font-mono text-xs transition-colors hover:text-primary focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                        >
                          {entry.action}
                        </button>
                      </TableCell>
                      <TableCell className="font-mono text-xs whitespace-nowrap">
                        {entry.entity}
                        {entry.entity_id && (
                          <span className="ml-1 text-muted-foreground">
                            {shortId(entry.entity_id)}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="max-w-80 whitespace-normal">
                        <span className="line-clamp-2 text-xs text-muted-foreground">
                          {summarize(entry)}
                        </span>
                      </TableCell>
                      <TableCell className="text-right">
                        <ChevronRightIcon
                          aria-hidden="true"
                          className="inline size-4 text-muted-foreground"
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>

              {moreError && (
                <ErrorAlert
                  description={moreError}
                  onRetry={() => void handleLoadMore()}
                />
              )}

              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-xs text-muted-foreground">
                  Showing {entries.length}{" "}
                  {entries.length === 1 ? "entry" : "entries"}
                  {nextCursor ? " so far" : "."}
                </p>
                {nextCursor && (
                  <Button
                    type="button"
                    variant="outline"
                    className="h-11"
                    onClick={() => void handleLoadMore()}
                    disabled={loadingMore}
                  >
                    {loadingMore && <Spinner data-icon="inline-start" />}
                    {loadingMore ? "Loading…" : "Load more"}
                  </Button>
                )}
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <AuditDetailSheet
        entry={selected}
        onOpenChange={(open) => {
          if (!open) setSelected(null);
        }}
      />
    </div>
  );
}
