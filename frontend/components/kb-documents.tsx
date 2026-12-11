"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { BookOpenIcon, CheckIcon, RefreshCwIcon } from "lucide-react";

import {
  ApiError,
  listKbDocuments,
  reindexKbDocument,
  type KbDocument,
  type KbDocumentStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField } from "@/components/form-fields";
import { KbStatusBadge } from "@/components/kb-status-badge";
import { DocumentListSkeleton } from "@/components/skeletons";
import {
  Alert,
  AlertDescription,
} from "@/components/ui/alert";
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
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Spinner } from "@/components/ui/spinner";
import { formatDate, shortId } from "@/lib/format";

type ListState = "loading" | "ready" | "error";
type StatusFilter = KbDocumentStatus | "all";

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "All statuses" },
  { value: "ready", label: "Ready" },
  { value: "pending", label: "Pending" },
  { value: "failed", label: "Failed" },
];

const LIMIT_OPTIONS = [25, 50, 100].map((value) => ({
  value: String(value),
  label: `${value} documents`,
}));

/**
 * Document inventory for the knowledge base. `refreshToken` is bumped by the
 * ingest panel so a new document shows up without a manual refresh.
 */
export function KbDocuments({ refreshToken }: { refreshToken: number }) {
  const router = useRouter();
  const { refresh } = useAuth();

  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [limit, setLimit] = useState(50);
  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [state, setState] = useState<ListState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const handleSessionLost = useCallback(async () => {
    // Clear provider state first, otherwise /login redirects straight back.
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);

    listKbDocuments({
      status: statusFilter === "all" ? undefined : statusFilter,
      limit,
    })
      .then((rows) => {
        if (!active) return;
        setDocuments(rows);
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
            : "Could not load documents. Try refreshing.",
        );
        setState("error");
      });

    return () => {
      active = false;
    };
  }, [statusFilter, limit, refreshToken, reloadToken, handleSessionLost]);

  async function handleReindex(doc: KbDocument) {
    if (busyId !== null) return;
    setBusyId(doc.id);
    setActionError(null);
    setNotice(null);
    try {
      const result = await reindexKbDocument(doc.id);
      setNotice(
        `Re-embedded “${doc.title}” — ${result.chunk_count} chunk${
          result.chunk_count === 1 ? "" : "s"
        } with ${result.embedding_model}.`,
      );
      setReloadToken((token) => token + 1);
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setActionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not reindex that document.",
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <CardTitle>Documents</CardTitle>
            <CardDescription>
              {state === "ready"
                ? `${documents.length} shown${statusFilter === "all" ? "" : ` · ${statusFilter}`}`
                : "Everything this organization can answer from."}
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setReloadToken((token) => token + 1)}
            disabled={state === "loading"}
            aria-label="Refresh document list"
          >
            {state === "loading" ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <RefreshCwIcon data-icon="inline-start" />
            )}
            Refresh
          </Button>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectField
            id="kb-status-filter"
            label="Status"
            options={STATUS_OPTIONS}
            value={statusFilter}
            disabled={state === "loading"}
            onValueChange={(value) =>
              setStatusFilter(value as StatusFilter)
            }
          />
          <SelectField
            id="kb-document-limit"
            label="Show"
            options={LIMIT_OPTIONS}
            value={String(limit)}
            disabled={state === "loading"}
            onValueChange={(value) => setLimit(Number(value))}
          />
        </div>

        <div aria-live="polite" aria-busy={state === "loading"}>
          {state === "loading" && <DocumentListSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={loadError ?? "Could not load documents."}
              onRetry={() => setReloadToken((token) => token + 1)}
            />
          )}

          {state === "ready" && documents.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <BookOpenIcon />
                </EmptyMedia>
                <EmptyTitle>No documents</EmptyTitle>
                <EmptyDescription>
                  {statusFilter === "all"
                    ? "Ingest one with paste, upload, or a URL to make it searchable."
                    : `No ${statusFilter} documents. Try another status filter.`}
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}

          {state === "ready" && documents.length > 0 && (
            <ul className="flex flex-col gap-2">
              {documents.map((doc) => (
                <li
                  key={doc.id}
                  className="flex flex-col gap-3 rounded-xl border p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                      <p className="text-sm font-medium break-words">{doc.title}</p>
                      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                        <Badge variant="outline" className="font-mono">
                          #{shortId(doc.id)}
                        </Badge>
                        <Badge variant="secondary">{doc.source_type}</Badge>
                        <Badge variant="outline" className="tabular-nums">
                          {doc.chunk_count} chunk{doc.chunk_count === 1 ? "" : "s"}
                        </Badge>
                        <span className="tabular-nums">{formatDate(doc.updated_at)}</span>
                        {doc.product && (
                          <span>
                            {doc.product}
                            {doc.version ? ` ${doc.version}` : ""}
                          </span>
                        )}
                        <span>{doc.locale}</span>
                      </div>
                      {doc.source_url && (
                        <a
                          href={doc.source_url}
                          target="_blank"
                          rel="noreferrer noopener"
                          className="text-xs break-all text-primary underline-offset-4 transition-colors hover:text-accent-foreground hover:underline"
                        >
                          {doc.source_url}
                        </a>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      <KbStatusBadge status={doc.status} />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={busyId !== null}
                        onClick={() => void handleReindex(doc)}
                        aria-label={`Reindex ${doc.title}`}
                      >
                        {busyId === doc.id ? (
                          <Spinner data-icon="inline-start" />
                        ) : (
                          <RefreshCwIcon data-icon="inline-start" />
                        )}
                        {busyId === doc.id ? "Reindexing…" : "Reindex"}
                      </Button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        {actionError && <ErrorAlert description={actionError} />}

        {notice && (
          <Alert>
            <CheckIcon />
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}
