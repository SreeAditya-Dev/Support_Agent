"use client";

import { useState } from "react";
import { RefreshCwIcon } from "lucide-react";

import {
  ApiError,
  testBinding,
  type ModelBinding,
  type ModelBindingTestResult,
  type ModelPurpose,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import { BindingBadges } from "@/components/binding-badges";
import { ProviderLogo, providerMeta } from "@/components/provider-logo";
import { StatusDot, type StatusTone } from "@/components/status-dot";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";

export const PURPOSE_ORDER: readonly ModelPurpose[] = [
  "decision",
  "generation",
  "embedding",
  "groundedness",
];

export const PURPOSE_META: Record<
  ModelPurpose,
  { label: string; description: string }
> = {
  decision: {
    label: "Decision",
    description: "Routes tickets to a team with calibrated probabilities.",
  },
  generation: {
    label: "Generation",
    description: "Drafts suggested replies grounded in knowledge.",
  },
  embedding: {
    label: "Embedding",
    description: "Indexes documents and searches for related tickets.",
  },
  groundedness: {
    label: "Groundedness",
    description: "Checks that answers are supported by their citations.",
  },
};

export function bindingStatus(binding: ModelBinding | null): {
  tone: StatusTone;
  label: string;
} {
  if (!binding || !binding.credential) {
    return { tone: "muted", label: "Not configured" };
  }
  if (binding.credential.status === "ok") {
    return { tone: "success", label: "Verified" };
  }
  if (binding.credential.status === "error") {
    return { tone: "danger", label: "Failed" };
  }
  return { tone: "muted", label: "Not verified" };
}

/**
 * One purpose's binding (plan §10.2): provider, model, status, warnings,
 * last-test latency, and the Test / Change actions.
 */
export function BindingCard({
  purpose,
  binding,
  onChange,
}: {
  purpose: ModelPurpose;
  binding: ModelBinding | null;
  onChange: () => void;
}) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<ModelBindingTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const meta = PURPOSE_META[purpose];
  const credential = binding?.credential ?? null;
  const status = bindingStatus(binding);

  async function handleTest() {
    if (!binding || testing) return;
    setTesting(true);
    setTestError(null);
    try {
      setResult(await testBinding(purpose));
    } catch (cause) {
      setResult(null);
      setTestError(
        cause instanceof ApiError
          ? cause.message
          : "Could not run the contract test. Try again.",
      );
    } finally {
      setTesting(false);
    }
  }

  const errorDetail =
    credential?.status === "error" ? credential.last_error : null;

  return (
    <Card className="gap-4 py-5">
      <CardHeader className="px-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-1">
            <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
              {meta.label}
            </p>
            <CardTitle className="text-base">{meta.label} model</CardTitle>
            <p className="text-sm text-muted-foreground">{meta.description}</p>
          </div>
          {binding && <BindingBadges binding={binding} />}
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-3 px-5">
        {credential ? (
          <div className="flex items-center gap-2 text-sm">
            <ProviderLogo kind={credential.kind} className="size-4" />
            <span className="font-medium">
              {providerMeta(credential.kind).label}
            </span>
            <span className="truncate text-muted-foreground">
              · {credential.label}
            </span>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">
            No provider credential is connected for this purpose yet.
          </p>
        )}

        {binding ? (
          <p className="font-mono text-xs break-all text-foreground">
            {binding.model_id}
          </p>
        ) : (
          <p className="text-sm text-muted-foreground">No model bound.</p>
        )}

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <StatusDot tone={status.tone} label={status.label} />
          {result ? (
            <span className="text-xs tabular-nums text-muted-foreground">
              {result.passed
                ? `Last test ${result.latency_ms} ms`
                : `Failed in ${result.latency_ms} ms`}
            </span>
          ) : credential?.last_checked_at ? (
            <span className="text-xs text-muted-foreground">
              Last checked{" "}
              {new Intl.DateTimeFormat("en", {
                dateStyle: "medium",
                timeStyle: "short",
              }).format(new Date(credential.last_checked_at))}
            </span>
          ) : null}
        </div>

        {errorDetail && !result && (
          <p className="text-xs break-words text-destructive">{errorDetail}</p>
        )}

        {result && (
          <div
            className={cn(
              "text-xs",
              result.passed ? "text-muted-foreground" : "text-destructive",
            )}
          >
            {result.passed
              ? `Contract test passed on ${result.provider}.`
              : result.detail || "Contract test failed."}
            {result.dimensions !== null && result.passed
              ? ` · ${result.dimensions} dimensions`
              : ""}
          </div>
        )}

        {testError && (
          <p className="text-xs break-words text-destructive">{testError}</p>
        )}
      </CardContent>

      <CardFooter className="flex flex-wrap gap-2 px-5">
        <Button
          type="button"
          variant="outline"
          className="h-11"
          onClick={() => void handleTest()}
          disabled={!binding || testing}
        >
          {testing ? (
            <Spinner data-icon="inline-start" />
          ) : (
            <RefreshCwIcon data-icon="inline-start" />
          )}
          {testing ? "Testing…" : "Test"}
        </Button>
        <Button
          type="button"
          variant="secondary"
          className="h-11"
          onClick={onChange}
        >
          {binding ? "Change" : "Configure"}
        </Button>
      </CardFooter>
    </Card>
  );
}
