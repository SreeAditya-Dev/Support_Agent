"use client";

import { useState, useTransition } from "react";
import { previewRoute, type RouteResult } from "@/lib/api";

export function TicketIntake() {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [result, setResult] = useState<RouteResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

  function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    startTransition(async () => {
      try {
        setResult(await previewRoute(subject, body));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Request failed");
      }
    });
  }

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <form
        onSubmit={onSubmit}
        className="rounded-xl border border-line bg-surface-2 p-5"
      >
        <h2 className="mb-4 text-sm font-semibold tracking-wide text-ink-soft uppercase">
          New ticket
        </h2>

        <label className="mb-1 block text-xs text-ink-soft" htmlFor="subject">
          Subject
        </label>
        <input
          id="subject"
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          required
          placeholder="Charged twice for the same order"
          className="mb-4 w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
        />

        <label className="mb-1 block text-xs text-ink-soft" htmlFor="body">
          Message
        </label>
        <textarea
          id="body"
          value={body}
          onChange={(e) => setBody(e.target.value)}
          required
          rows={6}
          placeholder="I see two charges on my invoice..."
          className="mb-4 w-full resize-y rounded-lg border border-line bg-surface px-3 py-2 text-sm outline-none focus:border-primary"
        />

        <button
          type="submit"
          disabled={pending}
          className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-surface transition-opacity disabled:opacity-50"
        >
          {pending ? "Routing..." : "Preview routing"}
        </button>

        {error && <p className="mt-3 text-xs text-red-400">{error}</p>}
      </form>

      <div className="rounded-xl border border-line bg-surface-2 p-5">
        <h2 className="mb-4 text-sm font-semibold tracking-wide text-ink-soft uppercase">
          Decision output
        </h2>

        {result ? (
          <dl className="space-y-2 text-sm">
            <Row label="Team" value={result.team} />
            <Row label="Confidence" value={result.confidence.toFixed(3)} />
            <Row label="Needs review" value={result.needs_review ? "yes" : "no"} />
            <Row label="Severity" value={result.severity?.toFixed(2) ?? "—"} />
            <Row label="Churn risk" value={result.churn_risk?.toFixed(2) ?? "—"} />
            <Row label="In scope" value={result.in_scope?.toFixed(3) ?? "—"} />
            <Row label="Model" value={result.model} />
            <Row label="Latency" value={`${result.latency_ms} ms`} />
            <Row label="Cost" value={`$${result.cost_usd.toFixed(6)}`} />
          </dl>
        ) : (
          <p className="text-sm text-ink-soft">
            No call yet. Submit a ticket to see routing, confidence, and cost.
          </p>
        )}
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line/60 pb-2">
      <dt className="text-ink-soft">{label}</dt>
      <dd className="font-mono text-xs">{value}</dd>
    </div>
  );
}
