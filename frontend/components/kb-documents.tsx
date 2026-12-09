"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import {
  ApiError,
  listKbDocuments,
  reindexKbDocument,
  type KbDocument,
  type KbDocumentStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { buttonSubtle, card, label, select } from "@/lib/classes";
import { formatDate, shortId } from "@/lib/format";

import { KbStatusBadge } from "@/components/kb-status-badge";

type ListState = "loading" | "ready" | "error";
type StatusFilter = KbDocumentStatus | "all";

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: "all", label: "All statuses" },
  { value: "ready", label: "Ready" },
  { value: "pending", label: "Pending" },
  { value: "failed", label: "Failed" },
];

const LIMIT_OPTIONS = [25, 50, 100];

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
    <section aria-labelledby="kb-documents-heading" className={`${card} p-4`}>
      <div className="mb-4 flex items-center justify-between gap-2">
        <h2
          id="kb-documents-heading"
          className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
        >
          Documents
        </h2>
        <button
          type="button"
          className={buttonSubtle}
          onClick={() => setReloadToken((token) => token + 1)}
          aria-label="Refresh document list"
        >
          Refresh
        </button>
      </div>

      <div className="mb-4 grid grid-cols-2 gap-3">
        <div>
          <label className={label} htmlFor="kb-status-filter">
            Status
          </label>
          <select
            id="kb-status-filter"
            className={select}
            value={statusFilter}
            onChange={(event) =>
              setStatusFilter(event.target.value as StatusFilter)
            }
          >
            {STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className={label} htmlFor="kb-document-limit">
            Show
          </label>
          <select
            id="kb-document-limit"
            className={select}
            value={limit}
            onChange={(event) => setLimit(Number(event.target.value))}
          >
            {LIMIT_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {value} documents
              </option>
            ))}
          </select>
        </div>
      </div>

      <div aria-live="polite" aria-busy={state === "loading"}>
        {state === "loading" && (
          <p className="text-sm text-ink-soft">Loading documents…</p>
        )}

        {state === "error" && (
          <div role="alert" className="text-sm text-red-400">
            <p>{loadError}</p>
            <button
              type="button"
              className={`${buttonSubtle} mt-2`}
              onClick={() => setReloadToken((token) => token + 1)}
            >
              Try again
            </button>
          </div>
        )}

        {state === "ready" && documents.length === 0 && (
          <div className="text-sm text-ink-soft">
            {statusFilter === "all" ? (
              <p>
                No documents yet. Ingest one with paste, upload, or a URL to make
                it searchable.
              </p>
            ) : (
              <p>No {statusFilter} documents. Try another status filter.</p>
            )}
          </div>
        )}

        {state === "ready" && documents.length > 0 && (
          <ul className="divide-y divide-line">
            {documents.map((doc) => (
              <li key={doc.id} className="py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-medium break-words text-ink">
                      {doc.title}
                    </p>
                    <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-soft">
                      <span className="font-mono">#{shortId(doc.id)}</span>
                      <span aria-hidden="true">·</span>
                      <span>{doc.source_type}</span>
                      <span aria-hidden="true">·</span>
                      <span>
                        {doc.chunk_count} chunk
                        {doc.chunk_count === 1 ? "" : "s"}
                      </span>
                      <span aria-hidden="true">·</span>
                      <span>{formatDate(doc.updated_at)}</span>
                      {doc.product && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span>
                            {doc.product}
                            {doc.version ? ` ${doc.version}` : ""}
                          </span>
                        </>
                      )}
                      <span aria-hidden="true">·</span>
                      <span>{doc.locale}</span>
                    </p>
                    {doc.source_url && (
                      <p className="mt-1 truncate text-xs">
                        <a
                          href={doc.source_url}
                          target="_blank"
                          rel="noreferrer noopener"
                          className="text-primary underline-offset-2 transition-colors hover:text-ink hover:underline"
                        >
                          {doc.source_url}
                        </a>
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    <KbStatusBadge status={doc.status} />
                    <button
                      type="button"
                      className={buttonSubtle}
                      disabled={busyId !== null}
                      onClick={() => void handleReindex(doc)}
                      aria-label={`Reindex ${doc.title}`}
                    >
                      {busyId === doc.id ? "Reindexing…" : "Reindex"}
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      {actionError && (
        <p role="alert" className="mt-3 text-xs text-red-400">
          {actionError}
        </p>
      )}

      {notice && (
        <p
          role="status"
          aria-live="polite"
          className="mt-3 text-xs text-ink-soft"
        >
          {notice}
        </p>
      )}

      {state === "ready" && documents.length > 0 && (
        <p className="mt-3 text-xs text-ink-soft">
          {documents.length} shown
          {statusFilter === "all" ? "" : ` · ${statusFilter}`}
        </p>
      )}
    </section>
  );
}
