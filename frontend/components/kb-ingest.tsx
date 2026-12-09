"use client";

import { useState } from "react";

import {
  ApiError,
  ingestKbText,
  ingestKbUrl,
  uploadKbDocument,
  type KbIngestResult,
} from "@/lib/api";
import { buttonPrimary, card, input, label } from "@/lib/classes";
import { shortId } from "@/lib/format";
import { cn } from "@/lib/utils";

type Mode = "paste" | "upload" | "url";
type Meta = { product: string; version: string; locale: string };

const MODES: Array<{ id: Mode; label: string; hint: string }> = [
  {
    id: "paste",
    label: "Paste text",
    hint: "Markdown or plain text pasted directly. Idempotent on the content hash.",
  },
  {
    id: "upload",
    label: "Upload file",
    hint: "PDF, Markdown, plain text or HTML. The API caps uploads at 20 MB.",
  },
  {
    id: "url",
    label: "From URL",
    hint: "One public http(s) documentation page. No crawling, no JavaScript rendering.",
  },
];

const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

/** Map ingestion failures onto the status codes the API promises (PLAN §8). */
function describeIngestError(cause: unknown): string {
  if (!(cause instanceof ApiError)) {
    return "Ingestion failed. Try again.";
  }
  switch (cause.status) {
    case 400:
      return "That URL was rejected as unsafe. Only public http(s) pages can be fetched.";
    case 401:
      return "Your session expired. Sign in again to keep working.";
    case 403:
      return "Only owners and agents can manage the knowledge base.";
    case 413:
      return "That source is too large. Uploads are capped at 20 MB.";
    case 415:
      return "Unsupported file type. Use PDF, Markdown, plain text or HTML.";
    case 502:
      return "Could not fetch that URL. Make sure the page is public and reachable.";
    default:
      return cause.message;
  }
}

/** Prefix a scheme-less host with https:// so the API's http(s) check passes. */
function normaliseUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return trimmed;
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
}

function MetadataFields({
  idPrefix,
  meta,
  onChange,
  disabled,
}: {
  idPrefix: string;
  meta: Meta;
  onChange: (patch: Partial<Meta>) => void;
  disabled: boolean;
}) {
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <div>
        <label className={label} htmlFor={`${idPrefix}-product`}>
          Product <span className="font-normal">(optional)</span>
        </label>
        <input
          id={`${idPrefix}-product`}
          className={input}
          maxLength={120}
          value={meta.product}
          disabled={disabled}
          onChange={(event) => onChange({ product: event.target.value })}
          placeholder="acme-cloud"
        />
      </div>
      <div>
        <label className={label} htmlFor={`${idPrefix}-version`}>
          Version <span className="font-normal">(optional)</span>
        </label>
        <input
          id={`${idPrefix}-version`}
          className={input}
          maxLength={64}
          value={meta.version}
          disabled={disabled}
          onChange={(event) => onChange({ version: event.target.value })}
          placeholder="2.4"
        />
      </div>
      <div>
        <label className={label} htmlFor={`${idPrefix}-locale`}>
          Locale
        </label>
        <input
          id={`${idPrefix}-locale`}
          className={input}
          maxLength={16}
          value={meta.locale}
          disabled={disabled}
          onChange={(event) => onChange({ locale: event.target.value })}
          placeholder="en"
        />
      </div>
    </div>
  );
}

/**
 * Ingestion form: paste / upload / URL in one segmented control. Each mode owns
 * its form; metadata (product, version, locale) is kept across modes so a batch
 * of documents for the same product does not need it re-typed.
 */
export function KbIngest({
  onIngested,
}: {
  onIngested: (result: KbIngestResult) => void;
}) {
  const [mode, setMode] = useState<Mode>("paste");
  const [busyMode, setBusyMode] = useState<Mode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<KbIngestResult | null>(null);

  const [meta, setMeta] = useState<Meta>({ product: "", version: "", locale: "en" });

  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteContent, setPasteContent] = useState("");

  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);

  const [url, setUrl] = useState("");
  const [urlTitle, setUrlTitle] = useState("");

  const busy = busyMode !== null;

  function updateMeta(patch: Partial<Meta>) {
    setMeta((previous) => ({ ...previous, ...patch }));
  }

  function locale(): string {
    return meta.locale.trim() || "en";
  }

  async function run(
    task: () => Promise<KbIngestResult>,
    activeMode: Mode,
  ): Promise<boolean> {
    if (busy) return false;
    setBusyMode(activeMode);
    setError(null);
    setResult(null);
    try {
      const ingested = await task();
      setResult(ingested);
      onIngested(ingested);
      return true;
    } catch (cause) {
      setError(describeIngestError(cause));
      return false;
    } finally {
      setBusyMode(null);
    }
  }

  async function submitPaste(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const title = pasteTitle.trim();
    if (!title || pasteContent.trim().length === 0) return;

    const ok = await run(
      () =>
        ingestKbText({
          title,
          content: pasteContent,
          product: meta.product.trim() || null,
          version: meta.version.trim() || null,
          locale: locale(),
        }),
      "paste",
    );
    if (ok) {
      setPasteTitle("");
      setPasteContent("");
    }
  }

  async function submitUpload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    if (!uploadFile) {
      setError("Choose a file to upload.");
      return;
    }
    if (uploadFile.size > MAX_UPLOAD_BYTES) {
      setError("That file is larger than 20 MB. Split it or paste the relevant text.");
      return;
    }

    const ok = await run(
      () =>
        uploadKbDocument({
          file: uploadFile,
          title: uploadTitle.trim() || null,
          product: meta.product.trim() || null,
          version: meta.version.trim() || null,
          locale: locale(),
        }),
      "upload",
    );
    if (ok) {
      // `form.reset()` clears the native file input; controlled fields re-render
      // from state on the next paint.
      setUploadFile(null);
      setUploadTitle("");
      form.reset();
    }
  }

  async function submitUrl(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const target = normaliseUrl(url);
    if (!target) return;

    try {
      const parsed = new URL(target);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        setError("Only http:// and https:// URLs can be fetched.");
        return;
      }
    } catch {
      setError("Enter a valid URL, for example https://docs.example.com/refunds.");
      return;
    }

    const ok = await run(
      () =>
        ingestKbUrl({
          url: target,
          title: urlTitle.trim() || null,
          product: meta.product.trim() || null,
          version: meta.version.trim() || null,
          locale: locale(),
        }),
      "url",
    );
    if (ok) {
      setUrl("");
      setUrlTitle("");
    }
  }

  return (
    <section aria-labelledby="kb-ingest-heading" className={`${card} p-4`}>
      <h2
        id="kb-ingest-heading"
        className="text-sm font-semibold tracking-wide text-ink-soft uppercase"
      >
        Ingest
      </h2>
      <p className="mt-1 mb-4 text-xs text-ink-soft">
        Add source material to this organization&apos;s knowledge base.
      </p>

      <div
        role="group"
        aria-label="Ingestion method"
        className="mb-4 flex flex-wrap gap-1 rounded-lg border border-line bg-surface p-1"
      >
        {MODES.map((item) => {
          const selected = mode === item.id;
          return (
            <button
              key={item.id}
              type="button"
              aria-pressed={selected}
              aria-controls={`kb-panel-${item.id}`}
              disabled={busy}
              onClick={() => {
                setMode(item.id);
                setError(null);
              }}
              className={cn(
                "flex-1 rounded-md px-3 py-1.5 text-xs font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:ring-primary/60 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50",
                selected
                  ? "bg-primary/10 text-primary"
                  : "text-ink-soft hover:text-ink",
              )}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      <p className="mb-4 text-xs text-ink-soft">
        {MODES.find((item) => item.id === mode)?.hint}
      </p>

      {/* Paste ------------------------------------------------------------ */}
      <div id="kb-panel-paste" hidden={mode !== "paste"}>
        <form onSubmit={submitPaste} className="space-y-3">
          <div>
            <label className={label} htmlFor="kb-paste-title">
              Title
            </label>
            <input
              id="kb-paste-title"
              className={input}
              maxLength={300}
              required
              value={pasteTitle}
              disabled={busy}
              onChange={(event) => setPasteTitle(event.target.value)}
              placeholder="Refunds and duplicate charges"
            />
          </div>

          <div>
            <label className={label} htmlFor="kb-paste-content">
              Content
            </label>
            <textarea
              id="kb-paste-content"
              className={`${input} resize-y font-mono`}
              rows={8}
              required
              value={pasteContent}
              disabled={busy}
              onChange={(event) => setPasteContent(event.target.value)}
              placeholder={"# Refunds\n\nDuplicate charges are refunded within three business days…"}
            />
          </div>

          <MetadataFields
            idPrefix="kb-paste"
            meta={meta}
            onChange={updateMeta}
            disabled={busy}
          />

          <button
            type="submit"
            className={`${buttonPrimary} w-full`}
            disabled={busy || pasteTitle.trim().length === 0 || pasteContent.trim().length === 0}
          >
            {busyMode === "paste" ? "Ingesting…" : "Ingest text"}
          </button>
        </form>
      </div>

      {/* Upload ----------------------------------------------------------- */}
      <div id="kb-panel-upload" hidden={mode !== "upload"}>
        <form onSubmit={submitUpload} className="space-y-3">
          <div>
            <label className={label} htmlFor="kb-upload-file">
              File
            </label>
            <input
              id="kb-upload-file"
              type="file"
              required
              accept=".pdf,.md,.markdown,.txt,.html,.htm,application/pdf,text/markdown,text/plain,text/html"
              disabled={busy}
              onChange={(event) => setUploadFile(event.target.files?.[0] ?? null)}
              className="block w-full cursor-pointer rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink-soft file:mr-3 file:cursor-pointer file:rounded-md file:border-0 file:bg-surface-2 file:px-3 file:py-1 file:text-xs file:font-medium file:text-ink hover:file:text-primary focus-visible:ring-2 focus-visible:ring-primary/40 focus-visible:outline-none"
            />
            <p className="mt-1 text-xs text-ink-soft">
              {uploadFile
                ? `${uploadFile.name} · ${(uploadFile.size / 1024).toFixed(0)} KB`
                : "PDF, Markdown, plain text or HTML · up to 20 MB."}
            </p>
          </div>

          <div>
            <label className={label} htmlFor="kb-upload-title">
              Title <span className="font-normal">(optional, defaults to the filename)</span>
            </label>
            <input
              id="kb-upload-title"
              className={input}
              maxLength={300}
              value={uploadTitle}
              disabled={busy}
              onChange={(event) => setUploadTitle(event.target.value)}
              placeholder="Billing FAQ"
            />
          </div>

          <MetadataFields
            idPrefix="kb-upload"
            meta={meta}
            onChange={updateMeta}
            disabled={busy}
          />

          <button
            type="submit"
            className={`${buttonPrimary} w-full`}
            disabled={busy || uploadFile === null}
          >
            {busyMode === "upload" ? "Uploading…" : "Upload document"}
          </button>
        </form>
      </div>

      {/* URL -------------------------------------------------------------- */}
      <div id="kb-panel-url" hidden={mode !== "url"}>
        <form onSubmit={submitUrl} className="space-y-3">
          <div>
            <label className={label} htmlFor="kb-url-url">
              Page URL
            </label>
            <input
              id="kb-url-url"
              className={input}
              inputMode="url"
              required
              value={url}
              disabled={busy}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="https://docs.example.com/billing/refunds"
            />
            <p className="mt-1 text-xs text-ink-soft">
              One page per ingest. Private hosts, credentials and non-http(s) schemes are refused.
            </p>
          </div>

          <div>
            <label className={label} htmlFor="kb-url-title">
              Title <span className="font-normal">(optional, defaults to the page title)</span>
            </label>
            <input
              id="kb-url-title"
              className={input}
              maxLength={300}
              value={urlTitle}
              disabled={busy}
              onChange={(event) => setUrlTitle(event.target.value)}
              placeholder="Refund policy"
            />
          </div>

          <MetadataFields
            idPrefix="kb-url"
            meta={meta}
            onChange={updateMeta}
            disabled={busy}
          />

          <button
            type="submit"
            className={`${buttonPrimary} w-full`}
            disabled={busy || url.trim().length === 0}
          >
            {busyMode === "url" ? "Fetching…" : "Fetch and ingest"}
          </button>
        </form>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-xs text-red-400">
          {error}
        </p>
      )}

      {result && (
        <div
          role="status"
          aria-live="polite"
          className="mt-4 rounded-lg border border-primary/40 bg-primary/5 p-3"
        >
          <p className="text-sm text-ink">
            {result.reused
              ? "Already ingested — reused the existing document."
              : "Document ingested."}
          </p>
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-soft">
            <span>
              doc{" "}
              <span className="font-mono text-ink">#{shortId(result.document_id)}</span>
            </span>
            <span aria-hidden="true">·</span>
            <span>
              {result.chunk_count} chunk{result.chunk_count === 1 ? "" : "s"}
            </span>
            <span aria-hidden="true">·</span>
            <span>{result.source_type}</span>
            <span aria-hidden="true">·</span>
            <span>{result.status}</span>
            <span aria-hidden="true">·</span>
            <span>
              {result.embedding_model} · {result.dimensions}d
            </span>
          </p>
        </div>
      )}
    </section>
  );
}
