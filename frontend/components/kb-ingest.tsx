"use client";

import { useState } from "react";
import { CheckIcon } from "lucide-react";

import {
  ApiError,
  ingestKbText,
  ingestKbUrl,
  uploadKbDocument,
  type KbIngestResult,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { TextField, TextareaField } from "@/components/form-fields";
import {
  Alert,
  AlertDescription,
  AlertTitle,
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
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { shortId } from "@/lib/format";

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
      <TextField
        id={`${idPrefix}-product`}
        label="Product"
        optional
        maxLength={120}
        value={meta.product}
        disabled={disabled}
        onChange={(event) => onChange({ product: event.target.value })}
        placeholder="acme-cloud"
      />
      <TextField
        id={`${idPrefix}-version`}
        label="Version"
        optional
        maxLength={64}
        value={meta.version}
        disabled={disabled}
        onChange={(event) => onChange({ version: event.target.value })}
        placeholder="2.4"
      />
      <TextField
        id={`${idPrefix}-locale`}
        label="Locale"
        maxLength={16}
        value={meta.locale}
        disabled={disabled}
        onChange={(event) => onChange({ locale: event.target.value })}
        placeholder="en"
      />
    </div>
  );
}

/**
 * Ingestion form: paste / upload / URL in one tab set. Each mode owns its
 * form; metadata (product, version, locale) is kept across modes so a batch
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
    <Card>
      <CardHeader>
        <CardTitle>Ingest</CardTitle>
        <CardDescription>
          Add source material to this organization&apos;s knowledge base.
        </CardDescription>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        <Tabs
          value={mode}
          onValueChange={(value) => {
            setMode(value as Mode);
            setError(null);
          }}
          className="flex flex-col gap-3"
        >
          <TabsList className="grid w-full grid-cols-3">
            {MODES.map((item) => (
              <TabsTrigger key={item.id} value={item.id} disabled={busy}>
                {item.label}
              </TabsTrigger>
            ))}
          </TabsList>
          <p className="text-sm text-muted-foreground">
            {MODES.find((item) => item.id === mode)?.hint}
          </p>

          {/* Paste ------------------------------------------------------------ */}
          <TabsContent value="paste">
            <form onSubmit={submitPaste} className="flex flex-col gap-4">
              <FieldGroup className="gap-4">
                <TextField
                  id="kb-paste-title"
                  label="Title"
                  maxLength={300}
                  required
                  value={pasteTitle}
                  disabled={busy}
                  onChange={(event) => setPasteTitle(event.target.value)}
                  placeholder="Refunds and duplicate charges"
                />
                <TextareaField
                  id="kb-paste-content"
                  label="Content"
                  className="font-mono"
                  rows={8}
                  required
                  value={pasteContent}
                  disabled={busy}
                  onChange={(event) => setPasteContent(event.target.value)}
                  placeholder={"# Refunds\n\nDuplicate charges are refunded within three business days…"}
                />
              </FieldGroup>
              <MetadataFields
                idPrefix="kb-paste"
                meta={meta}
                onChange={updateMeta}
                disabled={busy}
              />
              <Button
                type="submit"
                className="w-full"
                disabled={busy || pasteTitle.trim().length === 0 || pasteContent.trim().length === 0}
              >
                {busyMode === "paste" && <Spinner data-icon="inline-start" />}
                {busyMode === "paste" ? "Ingesting…" : "Ingest text"}
              </Button>
            </form>
          </TabsContent>

          {/* Upload ----------------------------------------------------------- */}
          <TabsContent value="upload">
            <form onSubmit={submitUpload} className="flex flex-col gap-4">
              <FieldGroup className="gap-4">
                <Field>
                  <FieldLabel htmlFor="kb-upload-file">File</FieldLabel>
                  <Input
                    id="kb-upload-file"
                    type="file"
                    required
                    accept=".pdf,.md,.markdown,.txt,.html,.htm,application/pdf,text/markdown,text/plain,text/html"
                    disabled={busy}
                    onChange={(event) => setUploadFile(event.target.files?.[0] ?? null)}
                  />
                  <FieldDescription>
                    {uploadFile
                      ? `${uploadFile.name} · ${(uploadFile.size / 1024).toFixed(0)} KB`
                      : "PDF, Markdown, plain text or HTML · up to 20 MB."}
                  </FieldDescription>
                </Field>
                <TextField
                  id="kb-upload-title"
                  label="Title"
                  optional
                  description="Defaults to the filename."
                  maxLength={300}
                  value={uploadTitle}
                  disabled={busy}
                  onChange={(event) => setUploadTitle(event.target.value)}
                  placeholder="Billing FAQ"
                />
              </FieldGroup>
              <MetadataFields
                idPrefix="kb-upload"
                meta={meta}
                onChange={updateMeta}
                disabled={busy}
              />
              <Button
                type="submit"
                className="w-full"
                disabled={busy || uploadFile === null}
              >
                {busyMode === "upload" && <Spinner data-icon="inline-start" />}
                {busyMode === "upload" ? "Uploading…" : "Upload document"}
              </Button>
            </form>
          </TabsContent>

          {/* URL -------------------------------------------------------------- */}
          <TabsContent value="url">
            <form onSubmit={submitUrl} className="flex flex-col gap-4">
              <FieldGroup className="gap-4">
                <TextField
                  id="kb-url-url"
                  label="Page URL"
                  inputMode="url"
                  required
                  value={url}
                  disabled={busy}
                  onChange={(event) => setUrl(event.target.value)}
                  placeholder="https://docs.example.com/billing/refunds"
                  description="One page per ingest. Private hosts, credentials and non-http(s) schemes are refused."
                />
                <TextField
                  id="kb-url-title"
                  label="Title"
                  optional
                  description="Defaults to the page title."
                  maxLength={300}
                  value={urlTitle}
                  disabled={busy}
                  onChange={(event) => setUrlTitle(event.target.value)}
                  placeholder="Refund policy"
                />
              </FieldGroup>
              <MetadataFields
                idPrefix="kb-url"
                meta={meta}
                onChange={updateMeta}
                disabled={busy}
              />
              <Button
                type="submit"
                className="w-full"
                disabled={busy || url.trim().length === 0}
              >
                {busyMode === "url" && <Spinner data-icon="inline-start" />}
                {busyMode === "url" ? "Fetching…" : "Fetch and ingest"}
              </Button>
            </form>
          </TabsContent>
        </Tabs>

        {error && <ErrorAlert description={error} />}

        {result && (
          <Alert>
            <CheckIcon />
            <AlertTitle>
              {result.reused
                ? "Already ingested — reused the existing document."
                : "Document ingested."}
            </AlertTitle>
            <AlertDescription>
              <div className="flex flex-wrap gap-1.5">
                <Badge variant="outline" className="font-mono">
                  doc #{shortId(result.document_id)}
                </Badge>
                <Badge variant="secondary" className="tabular-nums">
                  {result.chunk_count} chunk{result.chunk_count === 1 ? "" : "s"}
                </Badge>
                <Badge variant="outline">{result.source_type}</Badge>
                <Badge variant="secondary" className="capitalize">
                  {result.status}
                </Badge>
                <Badge variant="outline">
                  {result.embedding_model} · {result.dimensions}d
                </Badge>
              </div>
            </AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}
