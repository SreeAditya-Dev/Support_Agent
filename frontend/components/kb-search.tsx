"use client";

import { useCallback, useState } from "react";
import { useRouter } from "next/navigation";
import { SearchIcon, SearchXIcon } from "lucide-react";

import { ApiError, searchKb, type KbSearchHit } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { TextField } from "@/components/form-fields";
import { SearchResultsSkeleton } from "@/components/skeletons";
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
import { shortId } from "@/lib/format";

function clampInt(raw: string, min: number, max: number, fallback: number): number {
  const parsed = Number.parseInt(raw, 10);
  if (Number.isNaN(parsed)) return fallback;
  return Math.min(max, Math.max(min, parsed));
}

function score(value: number | null, digits: number): string {
  return value === null ? "—" : value.toFixed(digits);
}

/**
 * Retrieval debug surface: runs the same hybrid search the answer pipeline will
 * use (pgvector + Postgres FTS → RRF) and shows the per-retriever scores so a
 * bad result can be traced to embedding recall or full-text recall.
 */
export function KbSearch() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [query, setQuery] = useState("");
  const [product, setProduct] = useState("");
  const [version, setVersion] = useState("");
  const [localeFilter, setLocaleFilter] = useState("");
  const [topK, setTopK] = useState("8");
  const [maxPerDocument, setMaxPerDocument] = useState("3");

  const [hits, setHits] = useState<KbSearchHit[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = query.trim();
    if (!text || pending) return;

    setPending(true);
    setError(null);
    try {
      const results = await searchKb({
        query: text,
        topK: clampInt(topK, 1, 50, 8),
        maxPerDocument: clampInt(maxPerDocument, 1, 20, 3),
        product: product.trim() || null,
        version: version.trim() || null,
        locale: localeFilter.trim() || null,
      });
      setHits(results);
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Search failed. Check the API and try again.",
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Search</CardTitle>
        <CardDescription>
          Hybrid retrieval (pgvector + full-text → RRF). Filters apply before
          ranking.
        </CardDescription>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          <TextField
            id="kb-search-query"
            label="Query"
            required
            maxLength={4000}
            value={query}
            disabled={pending}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Why was I charged twice for the same order?"
          />

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <TextField
              id="kb-search-product"
              label="Product"
              maxLength={120}
              value={product}
              disabled={pending}
              onChange={(event) => setProduct(event.target.value)}
              placeholder="Any"
            />
            <TextField
              id="kb-search-version"
              label="Version"
              maxLength={64}
              value={version}
              disabled={pending}
              onChange={(event) => setVersion(event.target.value)}
              placeholder="Any"
            />
            <TextField
              id="kb-search-locale"
              label="Locale"
              maxLength={16}
              value={localeFilter}
              disabled={pending}
              onChange={(event) => setLocaleFilter(event.target.value)}
              placeholder="Any"
            />
            <TextField
              id="kb-search-top-k"
              label="Top K"
              type="number"
              min={1}
              max={50}
              step={1}
              value={topK}
              disabled={pending}
              onChange={(event) => setTopK(event.target.value)}
            />
            <TextField
              id="kb-search-max-per-doc"
              label="Per document"
              type="number"
              min={1}
              max={20}
              step={1}
              value={maxPerDocument}
              disabled={pending}
              onChange={(event) => setMaxPerDocument(event.target.value)}
            />
          </div>

          <div>
            <Button
              type="submit"
              disabled={pending || query.trim().length === 0}
            >
              {pending ? (
                <Spinner data-icon="inline-start" />
              ) : (
                <SearchIcon data-icon="inline-start" />
              )}
              {pending ? "Searching…" : "Run search"}
            </Button>
          </div>
        </form>

        {error && <ErrorAlert description={error} />}

        <div aria-busy={pending}>
          {/* Announce a short summary; the result list itself is not a live region. */}
          <p role="status" aria-live="polite" className="sr-only">
            {pending
              ? "Searching the knowledge base."
              : hits === null
                ? ""
                : `${hits.length} hit${hits.length === 1 ? "" : "s"} found.`}
          </p>

          {pending && <SearchResultsSkeleton />}

          {!pending && hits === null && (
            <Empty className="p-6">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <SearchIcon />
                </EmptyMedia>
                <EmptyTitle>No query yet</EmptyTitle>
                <EmptyDescription>
                  Run a query to see which chunks the retriever returns.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}

          {!pending && hits !== null && hits.length === 0 && (
            <Empty className="p-6">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <SearchXIcon />
                </EmptyMedia>
                <EmptyTitle>No chunks matched</EmptyTitle>
                <EmptyDescription>
                  If the topic is new, ingest a document above and search again.
                  Active filters also narrow results — clear product, version or
                  locale to widen the net.
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}

          {!pending && hits !== null && hits.length > 0 && (
            <div className="flex flex-col gap-3">
              <p className="text-sm text-muted-foreground">
                {hits.length} hit{hits.length === 1 ? "" : "s"}
              </p>
              <ol className="flex flex-col gap-3">
                {hits.map((hit) => (
                  <li key={hit.chunk_id}>
                    <article className="flex flex-col gap-2 rounded-xl border p-4">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex min-w-0 flex-col gap-1">
                          <p className="text-sm font-medium break-words">
                            {hit.document_title ?? "Untitled document"}
                          </p>
                          <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                            {hit.document_id && (
                              <span className="font-mono">
                                #{shortId(hit.document_id)}
                              </span>
                            )}
                            {hit.section_path && (
                              <>
                                <span aria-hidden="true">·</span>
                                <span>{hit.section_path}</span>
                              </>
                            )}
                            {hit.chunk_index !== null && (
                              <>
                                <span aria-hidden="true">·</span>
                                <span className="tabular-nums">
                                  chunk {hit.chunk_index}
                                </span>
                              </>
                            )}
                          </p>
                        </div>
                        <Badge className="shrink-0 font-mono tabular-nums">
                          RRF {hit.score.toFixed(4)}
                        </Badge>
                      </div>

                      <div className="flex flex-wrap gap-1.5 font-mono text-xs text-muted-foreground">
                        <Badge variant="outline" className="tabular-nums">
                          vector {score(hit.vector_score, 4)}
                        </Badge>
                        <Badge variant="outline" className="tabular-nums">
                          text {score(hit.text_score, 4)}
                        </Badge>
                      </div>

                      <p className="text-sm leading-relaxed whitespace-pre-wrap text-muted-foreground">
                        {hit.text}
                      </p>
                    </article>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
