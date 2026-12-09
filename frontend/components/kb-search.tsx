"use client";

import { useCallback, useState } from "react";
import { useRouter } from "next/navigation";

import { ApiError, searchKb, type KbSearchHit } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { buttonPrimary, card, input, label } from "@/lib/classes";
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
    <section aria-labelledby="kb-search-heading" className={`${card} p-4`}>
      <h2
        id="kb-search-heading"
        className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
      >
        Search
      </h2>
      <p className="mt-1 mb-4 text-xs text-ink-soft">
        Hybrid retrieval (pgvector + full-text → RRF). Filters apply before
        ranking.
      </p>

      <form onSubmit={onSubmit} className="space-y-3">
        <div>
          <label className={label} htmlFor="kb-search-query">
            Query
          </label>
          <input
            id="kb-search-query"
            className={input}
            required
            maxLength={4000}
            value={query}
            disabled={pending}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Why was I charged twice for the same order?"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label className={label} htmlFor="kb-search-product">
              Product
            </label>
            <input
              id="kb-search-product"
              className={input}
              maxLength={120}
              value={product}
              disabled={pending}
              onChange={(event) => setProduct(event.target.value)}
              placeholder="Any"
            />
          </div>

          <div>
            <label className={label} htmlFor="kb-search-version">
              Version
            </label>
            <input
              id="kb-search-version"
              className={input}
              maxLength={64}
              value={version}
              disabled={pending}
              onChange={(event) => setVersion(event.target.value)}
              placeholder="Any"
            />
          </div>

          <div>
            <label className={label} htmlFor="kb-search-locale">
              Locale
            </label>
            <input
              id="kb-search-locale"
              className={input}
              maxLength={16}
              value={localeFilter}
              disabled={pending}
              onChange={(event) => setLocaleFilter(event.target.value)}
              placeholder="Any"
            />
          </div>

          <div>
            <label className={label} htmlFor="kb-search-top-k">
              Top K
            </label>
            <input
              id="kb-search-top-k"
              className={input}
              type="number"
              min={1}
              max={50}
              step={1}
              value={topK}
              disabled={pending}
              onChange={(event) => setTopK(event.target.value)}
            />
          </div>

          <div>
            <label className={label} htmlFor="kb-search-max-per-doc">
              Per document
            </label>
            <input
              id="kb-search-max-per-doc"
              className={input}
              type="number"
              min={1}
              max={20}
              step={1}
              value={maxPerDocument}
              disabled={pending}
              onChange={(event) => setMaxPerDocument(event.target.value)}
            />
          </div>
        </div>

        <button
          type="submit"
          className={buttonPrimary}
          disabled={pending || query.trim().length === 0}
        >
          {pending ? "Searching…" : "Run search"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-3 text-xs text-red-400">
          {error}
        </p>
      )}

      <div aria-busy={pending} className="mt-4">
        {/* Announce a short summary; the result list itself is not a live region. */}
        <p role="status" aria-live="polite" className="sr-only">
          {pending
            ? "Searching the knowledge base."
            : hits === null
              ? ""
              : `${hits.length} hit${hits.length === 1 ? "" : "s"} found.`}
        </p>

        {pending && <p className="text-sm text-ink-soft">Searching chunks…</p>}

        {!pending && hits === null && (
          <p className="text-sm text-ink-soft">
            Run a query to see which chunks the retriever returns.
          </p>
        )}

        {!pending && hits !== null && hits.length === 0 && (
          <p className="text-sm text-ink-soft">
            No chunks matched. If the topic is new, ingest a document above and
            search again. Active filters also narrow results — clear product,
            version or locale to widen the net.
          </p>
        )}

        {!pending && hits !== null && hits.length > 0 && (
          <>
            <p className="mb-3 text-xs text-ink-soft">
              {hits.length} hit{hits.length === 1 ? "" : "s"}
            </p>
            <ol className="list-decimal space-y-3 pl-5 marker:text-xs marker:text-ink-soft">
              {hits.map((hit) => (
                <li key={hit.chunk_id}>
                  <div className="rounded-lg border border-line bg-surface p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-medium break-words text-ink">
                          {hit.document_title ?? "Untitled document"}
                        </p>
                        <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-soft">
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
                              <span>chunk {hit.chunk_index}</span>
                            </>
                          )}
                        </p>
                      </div>
                      <span className="shrink-0 rounded-md border border-primary/40 bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">
                        RRF {hit.score.toFixed(4)}
                      </span>
                    </div>

                    <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[11px] text-ink-soft">
                      <span>vector {score(hit.vector_score, 4)}</span>
                      <span>text {score(hit.text_score, 4)}</span>
                    </p>

                    <p className="mt-2 text-sm whitespace-pre-wrap text-ink-soft">
                      {hit.text}
                    </p>
                  </div>
                </li>
              ))}
            </ol>
          </>
        )}
      </div>
    </section>
  );
}
