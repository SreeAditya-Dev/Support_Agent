"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { PlusIcon } from "lucide-react";

import {
  ApiError,
  getEmbeddingImpact,
  getUsage,
  listBindings,
  listProviders,
  type EmbeddingImpact,
  type ModelBinding,
  type ModelPurpose,
  type ProviderCredential,
  type UsageData,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { BindingCard, PURPOSE_ORDER } from "@/components/binding-card";
import { formatUsd } from "@/components/budget-meter";
import { ErrorAlert } from "@/components/error-alert";
import { ModelImpactPanel } from "@/components/model-impact-panel";
import { ProviderTable } from "@/components/provider-table";
import { ProviderWizard } from "@/components/provider-wizard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

type LoadState = "loading" | "ready" | "error";

type WizardState = {
  open: boolean;
  purpose: ModelPurpose | null;
  binding: ModelBinding | null;
};

const CLOSED_WIZARD: WizardState = {
  open: false,
  purpose: null,
  binding: null,
};

function ModelsSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-6">
      <span role="status" className="sr-only">
        Loading AI models
      </span>
      <div className="grid gap-4 md:grid-cols-2" aria-hidden="true">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-64 w-full rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-48 w-full rounded-xl" aria-hidden="true" />
      <Skeleton className="h-56 w-full rounded-xl" aria-hidden="true" />
    </div>
  );
}

export function AdminModels() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [providers, setProviders] = useState<ProviderCredential[]>([]);
  const [bindings, setBindings] = useState<ModelBinding[]>([]);
  const [usage, setUsage] = useState<UsageData | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [impact, setImpact] = useState<EmbeddingImpact | null>(null);
  const [impactLoading, setImpactLoading] = useState(true);
  const [impactError, setImpactError] = useState<string | null>(null);
  const [impactToken, setImpactToken] = useState(0);

  const [wizard, setWizard] = useState<WizardState>(CLOSED_WIZARD);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);
    Promise.all([listProviders(), listBindings(), getUsage()])
      .then(([providerRows, bindingRows, usageData]) => {
        if (!active) return;
        setProviders(providerRows);
        setBindings(bindingRows);
        setUsage(usageData);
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
            : "Could not load AI model settings. Try refreshing.",
        );
        setState("error");
      });
    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  useEffect(() => {
    let active = true;
    setImpactLoading(true);
    setImpactError(null);
    getEmbeddingImpact()
      .then((data) => {
        if (!active) return;
        setImpact(data);
        setImpactLoading(false);
      })
      .catch((cause) => {
        if (!active) return;
        setImpactError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load embedding impact. Try again.",
        );
        setImpactLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reloadToken, impactToken]);

  const reload = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  const bindingsByPurpose = useMemo(() => {
    const map = new Map<ModelPurpose, ModelBinding>();
    for (const binding of bindings) map.set(binding.purpose, binding);
    return map;
  }, [bindings]);

  const monthLabel = usage
    ? new Intl.DateTimeFormat("en", { month: "long", year: "numeric" }).format(
        new Date(usage.since),
      )
    : null;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            AI pipeline
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            AI models
          </h2>
          <p className="text-sm text-muted-foreground">
            Bind a provider and model to each purpose, and manage the provider
            credentials that hold API keys.
          </p>
        </div>
        <Button
          type="button"
          className="h-11"
          onClick={() =>
            setWizard({ open: true, purpose: null, binding: null })
          }
        >
          <PlusIcon data-icon="inline-start" />
          Add provider
        </Button>
      </div>

      {state === "loading" && <ModelsSkeleton />}

      {state === "error" && (
        <ErrorAlert
          description={loadError ?? "Could not load AI model settings."}
          onRetry={reload}
        />
      )}

      {state === "ready" && usage && (
        <>
          <section
            aria-labelledby="bindings-heading"
            className="flex flex-col gap-4"
          >
            <div className="flex flex-col gap-1">
              <h3
                id="bindings-heading"
                className="text-base font-semibold tracking-tight"
              >
                Bindings
              </h3>
              <p className="text-sm text-muted-foreground">
                One binding per pipeline purpose. Test a binding to run its
                contract test, or change the provider and model it uses.
              </p>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              {PURPOSE_ORDER.map((purpose) => (
                <BindingCard
                  key={purpose}
                  purpose={purpose}
                  binding={bindingsByPurpose.get(purpose) ?? null}
                  onChange={() =>
                    setWizard({
                      open: true,
                      purpose,
                      binding: bindingsByPurpose.get(purpose) ?? null,
                    })
                  }
                />
              ))}
            </div>

            <ModelImpactPanel
              impact={impact}
              loading={impactLoading}
              error={impactError}
              onRetry={() => setImpactToken((token) => token + 1)}
              onReindexed={() => setImpactToken((token) => token + 1)}
            />
          </section>

          <section
            aria-labelledby="providers-heading"
            className="flex flex-col gap-4"
          >
            <div className="flex flex-col gap-1">
              <h3
                id="providers-heading"
                className="text-base font-semibold tracking-tight"
              >
                Providers
              </h3>
              <p className="text-sm text-muted-foreground">
                Credentials are write-only: keys are stored encrypted and only
                the last four characters are shown.
              </p>
            </div>

            <Card>
              <CardHeader>
                <CardTitle>Provider credentials</CardTitle>
                <CardDescription>
                  {providers.length === 0
                    ? "No provider credentials connected yet."
                    : `${providers.length} ${providers.length === 1 ? "credential" : "credentials"} connected to this organization.`}
                </CardDescription>
              </CardHeader>
              <CardContent>
                <ProviderTable
                  providers={providers}
                  loading={false}
                  error={null}
                  onRetry={reload}
                  onChanged={reload}
                  onAddProvider={() =>
                    setWizard({ open: true, purpose: null, binding: null })
                  }
                />
              </CardContent>
            </Card>
          </section>

          <section
            aria-labelledby="usage-heading"
            className="flex flex-col gap-4"
          >
            <div className="flex flex-col gap-1">
              <h3
                id="usage-heading"
                className="text-base font-semibold tracking-tight"
              >
                Usage this month
              </h3>
              <p className="text-sm text-muted-foreground">
                Model calls recorded in the cost ledger since the start of the
                month, grouped by purpose and model.
              </p>
            </div>

            <Card>
              <CardHeader>
                <CardTitle>{monthLabel ?? "This month"}</CardTitle>
                <CardDescription>
                  <span className="tabular-nums">
                    {formatUsd(usage.total_usd)}
                  </span>{" "}
                  priced spend across {usage.lines.length}{" "}
                  {usage.lines.length === 1 ? "line" : "lines"}.
                  {usage.unpriced_calls > 0 && (
                    <>
                      {" "}
                      <span className="font-medium text-amber-700 dark:text-amber-300">
                        {usage.unpriced_calls}{" "}
                        {usage.unpriced_calls === 1 ? "call" : "calls"} used an
                        unpriced model and are excluded from spend.
                      </span>
                    </>
                  )}
                </CardDescription>
              </CardHeader>
              <CardContent>
                {usage.lines.length === 0 ? (
                  <div className="rounded-lg border border-dashed px-3 py-6 text-center text-sm text-muted-foreground">
                    No model calls recorded yet this month.
                  </div>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow className="hover:bg-transparent">
                        <TableHead>Purpose</TableHead>
                        <TableHead>Model</TableHead>
                        <TableHead className="text-right">Calls</TableHead>
                        <TableHead className="text-right">Input tokens</TableHead>
                        <TableHead className="text-right">
                          Output tokens
                        </TableHead>
                        <TableHead className="text-right">Cost</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {usage.lines.map((line) => (
                        <TableRow
                          key={`${line.purpose}-${line.model}`}
                          className="hover:bg-transparent"
                        >
                          <TableCell className="text-sm capitalize">
                            {line.purpose}
                          </TableCell>
                          <TableCell className="min-w-44 py-3 whitespace-normal">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs break-all">
                                {line.model}
                              </span>
                              {!line.priced && (
                                <Badge variant="outline">Unpriced</Badge>
                              )}
                            </div>
                          </TableCell>
                          <TableCell className="text-right text-sm tabular-nums">
                            {line.calls}
                          </TableCell>
                          <TableCell className="text-right text-sm tabular-nums">
                            {line.input_tokens}
                          </TableCell>
                          <TableCell className="text-right text-sm tabular-nums">
                            {line.output_tokens}
                          </TableCell>
                          <TableCell className="text-right text-sm tabular-nums">
                            {line.priced ? formatUsd(line.cost_usd) : "—"}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </CardContent>
            </Card>
          </section>
        </>
      )}

      <ProviderWizard
        open={wizard.open}
        onOpenChange={(open) =>
          setWizard((current) =>
            open ? { ...current, open } : CLOSED_WIZARD,
          )
        }
        purpose={wizard.purpose}
        binding={wizard.binding}
        onSaved={reload}
      />
    </div>
  );
}
