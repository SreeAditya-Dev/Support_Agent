"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRightIcon, RefreshCwIcon } from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  reindexAllKb,
  type EmbeddingImpact,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

/**
 * Informational embedding impact panel (plan §8.5, §10.2). It never blocks a
 * binding change; it tells the owner which rows were embedded with the old
 * model and offers a reindex action.
 */
export function ModelImpactPanel({
  impact,
  loading,
  error,
  onRetry,
  onReindexed,
  className,
}: {
  impact: EmbeddingImpact | null;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onReindexed?: () => void;
  className?: string;
}) {
  const [reindexing, setReindexing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleReindex() {
    if (reindexing) return;
    setReindexing(true);
    setActionError(null);
    try {
      const result = await reindexAllKb();
      if (result.failed > 0) {
        toast.warning(
          `Reindexed ${result.documents} documents; ${result.failed} failed.`,
        );
      } else {
        toast.success(
          `Reindexed ${result.documents} ${result.documents === 1 ? "document" : "documents"} (${result.chunks} chunks).`,
        );
      }
      onReindexed?.();
    } catch (cause) {
      setActionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not reindex knowledge. Try again.",
      );
    } finally {
      setReindexing(false);
    }
  }

  const hasMismatch =
    impact !== null && (impact.documents > 0 || impact.tickets > 0);

  return (
    <div
      className={cn(
        "flex flex-col gap-3 rounded-lg border bg-muted/30 p-4",
        className,
      )}
    >
      <div className="flex flex-col gap-1">
        <p className="text-sm font-medium">Embedding impact</p>
        <p className="text-xs text-muted-foreground">
          Changing the embedding model does not re-embed existing content. You
          can still save the binding at any time.
        </p>
      </div>

      {loading && (
        <div aria-busy="true" className="flex flex-col gap-2">
          <span role="status" className="sr-only">
            Loading embedding impact
          </span>
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-3/4" />
        </div>
      )}

      {!loading && error && (
        <ErrorAlert
          description={error}
          onRetry={onRetry ? () => onRetry() : undefined}
        />
      )}

      {!loading && !error && impact && (
        <>
          {!impact.active_model ? (
            <p className="text-sm text-muted-foreground">
              No embedding model is bound yet. Bind one to enable document and
              ticket indexing.
            </p>
          ) : hasMismatch ? (
            <p className="text-sm">
              <span className="font-medium tabular-nums">
                {impact.documents}{" "}
                {impact.documents === 1 ? "document" : "documents"}
              </span>{" "}
              and{" "}
              <span className="font-medium tabular-nums">
                {impact.tickets} {impact.tickets === 1 ? "ticket" : "tickets"}
              </span>{" "}
              were embedded with{" "}
              <code className="font-mono text-xs">
                {impact.old_model ?? "a previous model"}
              </code>
              . Results may rank poorly until reindexed.
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">
              No documents or tickets are embedded with a different model.
            </p>
          )}

          {actionError && (
            <p role="alert" className="text-xs text-destructive">
              {actionError}
            </p>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => void handleReindex()}
              disabled={reindexing || !impact.active_model}
            >
              {reindexing ? (
                <Spinner data-icon="inline-start" />
              ) : (
                <RefreshCwIcon data-icon="inline-start" />
              )}
              {reindexing ? "Reindexing…" : "Reindex all"}
            </Button>
            <Button asChild variant="ghost" className="h-11">
              <Link href="/kb">
                Open knowledge base
                <ArrowRightIcon data-icon="inline-end" />
              </Link>
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
