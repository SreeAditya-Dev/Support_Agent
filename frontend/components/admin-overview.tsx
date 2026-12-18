"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRightIcon,
  Building2Icon,
  PlusIcon,
  ScrollTextIcon,
  UserPlusIcon,
} from "lucide-react";

import {
  ApiError,
  getOverview,
  type ModelBinding,
  type ModelPurpose,
  type OverviewData,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { formatDate, shortId } from "@/lib/format";

import { bindingStatus, PURPOSE_META, PURPOSE_ORDER } from "@/components/binding-card";
import { BudgetMeter } from "@/components/budget-meter";
import { ErrorAlert } from "@/components/error-alert";
import { ProviderLogo, providerMeta } from "@/components/provider-logo";
import { ProviderWizard } from "@/components/provider-wizard";
import { StatusDot, type StatusTone } from "@/components/status-dot";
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

type LoadState = "loading" | "ready" | "error";

const COUNT_META: Array<{
  key: keyof OverviewData["counts"];
  label: string;
}> = [
  { key: "people", label: "People" },
  { key: "departments", label: "Departments" },
  { key: "teams", label: "Teams" },
  { key: "documents", label: "Documents" },
];

function bindingRowStatus(
  purpose: ModelPurpose,
  binding: ModelBinding | null,
): { tone: StatusTone; label: string } {
  // An unconfigured purpose is shown as "Not configured" even if no row exists.
  if (!binding) return { tone: "muted", label: "Not configured" };
  return bindingStatus(binding);
}

function OverviewSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-6">
      <span role="status" className="sr-only">
        Loading overview
      </span>
      <div className="flex flex-wrap items-end justify-between gap-4" aria-hidden="true">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-8 w-48" />
          <Skeleton className="h-4 w-80 max-w-full" />
        </div>
        <Skeleton className="h-11 w-36" />
      </div>
      <div className="grid gap-4 md:grid-cols-2" aria-hidden="true">
        <Skeleton className="h-36 w-full rounded-xl" />
        <Skeleton className="h-36 w-full rounded-xl" />
      </div>
      <Skeleton className="h-72 w-full rounded-xl" aria-hidden="true" />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]" aria-hidden="true">
        <Skeleton className="h-52 w-full rounded-xl" />
        <Skeleton className="h-52 w-full rounded-xl" />
      </div>
    </div>
  );
}

export function AdminOverview() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [data, setData] = useState<OverviewData | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [wizardOpen, setWizardOpen] = useState(false);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);
    getOverview()
      .then((overview) => {
        if (!active) return;
        setData(overview);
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
            : "Could not load the overview. Try refreshing.",
        );
        setState("error");
      });
    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const reload = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  const bindingsByPurpose = useMemo(() => {
    const map = new Map<ModelPurpose, ModelBinding>();
    for (const binding of data?.bindings ?? []) {
      map.set(binding.purpose, binding);
    }
    return map;
  }, [data]);

  const decisionBinding = bindingsByPurpose.get("decision") ?? null;
  const unpricedCount = data?.budget.unpriced_bindings ?? 0;
  const decisionUncalibrated =
    decisionBinding !== null && !decisionBinding.calibrated;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Organization
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            Overview
          </h2>
          <p className="text-sm text-muted-foreground">
            Who and what this desk is made of, how the AI pipeline is wired, and
            what changed lately.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button asChild variant="ghost" className="h-11">
            <Link href="/admin/departments">
              Create department
            </Link>
          </Button>
          <Button asChild variant="ghost" className="h-11">
            <Link href="/admin/people">
              <UserPlusIcon data-icon="inline-start" />
              Invite user
            </Link>
          </Button>
          <Button
            type="button"
            className="h-11"
            onClick={() => setWizardOpen(true)}
          >
            <PlusIcon data-icon="inline-start" />
            Add provider
          </Button>
        </div>
      </div>

      {state === "loading" && <OverviewSkeleton />}

      {state === "error" && (
        <ErrorAlert
          description={loadError ?? "Could not load the overview."}
          onRetry={reload}
        />
      )}

      {state === "ready" && data && (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Building2Icon
                    aria-hidden="true"
                    className="size-4 text-muted-foreground"
                  />
                  Organization
                </CardTitle>
                <CardDescription>
                  Identity and current plan for this workspace.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-4">
                <div className="flex flex-col gap-1">
                  <p className="text-lg font-semibold tracking-tight">
                    {data.org.name}
                  </p>
                  <p className="font-mono text-xs text-muted-foreground">
                    /{data.org.slug}
                  </p>
                </div>
                <Badge variant="outline" className="capitalize">
                  {data.org.plan} plan
                </Badge>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Model spend</CardTitle>
                <CardDescription>
                  Month-to-date model calls against the organization budget.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <BudgetMeter budget={data.budget} />
                {data.budget.unpriced_bindings > 0 && (
                  <p className="mt-3 text-xs text-muted-foreground">
                    Spend excludes {data.budget.unpriced_bindings}{" "}
                    {data.budget.unpriced_bindings === 1
                      ? "binding with no price"
                      : "bindings with no price"}
                    .
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Model bindings</CardTitle>
              <CardDescription>
                The provider and model each pipeline purpose uses right now.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <ul className="divide-y rounded-lg border">
                {PURPOSE_ORDER.map((purpose) => {
                  const binding = bindingsByPurpose.get(purpose) ?? null;
                  const credential = binding?.credential ?? null;
                  const status = bindingRowStatus(purpose, binding);
                  return (
                    <li
                      key={purpose}
                      className="flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-3"
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <div className="flex size-8 shrink-0 items-center justify-center rounded-md border bg-muted/30">
                          {credential ? (
                            <ProviderLogo
                              kind={credential.kind}
                              className="size-4"
                            />
                          ) : (
                            <span
                              aria-hidden="true"
                              className="size-2 rounded-full bg-muted-foreground/40"
                            />
                          )}
                        </div>
                        <div className="flex min-w-0 flex-col gap-0.5">
                          <span className="text-sm font-medium">
                            {PURPOSE_META[purpose].label}
                          </span>
                          {credential && binding ? (
                            <span className="truncate text-xs text-muted-foreground">
                              {providerMeta(credential.kind).label} ·{" "}
                              <span className="font-mono">{binding.model_id}</span>
                            </span>
                          ) : (
                            <span className="text-xs text-muted-foreground">
                              No model bound
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                        <StatusDot tone={status.tone} label={status.label} />
                        <span className="text-xs whitespace-nowrap text-muted-foreground">
                          {credential?.last_checked_at
                            ? `Checked ${formatDate(credential.last_checked_at)}`
                            : "Not checked"}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ul>

              {(unpricedCount > 0 || decisionUncalibrated) && (
                <div className="flex flex-col gap-2">
                  {unpricedCount > 0 && (
                    <Link
                      href="/admin/models"
                      className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm transition-colors hover:bg-amber-500/15 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                    >
                      <Badge
                        variant="outline"
                        className="border-amber-500/40 text-amber-800 dark:text-amber-300"
                      >
                        Unpriced
                      </Badge>
                      <span className="min-w-0 flex-1">
                        {unpricedCount === 1
                          ? "1 binding has no price configured"
                          : `${unpricedCount} bindings have no price configured`}
                        . Spend will read $0.00.
                      </span>
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-foreground">
                        AI models
                        <ArrowRightIcon aria-hidden="true" className="size-3" />
                      </span>
                    </Link>
                  )}
                  {decisionUncalibrated && (
                    <Link
                      href="/admin/models"
                      className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm transition-colors hover:bg-amber-500/15 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                    >
                      <Badge
                        variant="outline"
                        className="border-amber-500/40 text-amber-800 dark:text-amber-300"
                      >
                        Uncalibrated
                      </Badge>
                      <span className="min-w-0 flex-1">
                        Decision uses an uncalibrated model. Auto-routing is
                        capped at review.
                      </span>
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-foreground">
                        AI models
                        <ArrowRightIcon aria-hidden="true" className="size-3" />
                      </span>
                    </Link>
                  )}
                </div>
              )}
            </CardContent>
          </Card>

          <div className="grid gap-4 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
            <Card>
              <CardHeader>
                <CardTitle>At a glance</CardTitle>
                <CardDescription>Active records in this organization.</CardDescription>
              </CardHeader>
              <CardContent>
                <dl className="grid grid-cols-2 gap-x-4 gap-y-5">
                  {COUNT_META.map((entry) => (
                    <div key={entry.key} className="flex flex-col gap-0.5">
                      <dt className="text-xs text-muted-foreground">
                        {entry.label}
                      </dt>
                      <dd className="text-2xl font-semibold tabular-nums">
                        {data.counts[entry.key]}
                      </dd>
                    </div>
                  ))}
                </dl>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div className="flex items-center justify-between gap-3">
                  <div className="flex min-w-0 flex-col gap-1">
                    <CardTitle>Recent activity</CardTitle>
                    <CardDescription>The last five admin changes.</CardDescription>
                  </div>
                  <Button asChild variant="ghost" className="h-11 shrink-0">
                    <Link href="/admin/audit">
                      View all
                      <ArrowRightIcon data-icon="inline-end" />
                    </Link>
                  </Button>
                </div>
              </CardHeader>
              <CardContent>
                {data.recent_audit.length === 0 ? (
                  <div className="flex items-center gap-2 rounded-lg border border-dashed px-3 py-6 text-sm text-muted-foreground">
                    <ScrollTextIcon aria-hidden="true" className="size-4" />
                    Administrative changes will appear here as they happen.
                  </div>
                ) : (
                  <ul className="divide-y">
                    {data.recent_audit.slice(0, 5).map((entry) => (
                      <li
                        key={entry.id}
                        className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5 first:pt-0 last:pb-0"
                      >
                        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                          <span className="font-mono text-xs break-all">
                            {entry.action}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {entry.actor_name || "System"} · {entry.entity}
                            {entry.entity_id ? ` ${shortId(entry.entity_id)}` : ""}
                          </span>
                        </div>
                        <time
                          dateTime={entry.created_at}
                          className="text-xs whitespace-nowrap text-muted-foreground"
                        >
                          {formatDate(entry.created_at)}
                        </time>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}

      <ProviderWizard
        open={wizardOpen}
        onOpenChange={setWizardOpen}
        purpose={null}
        onSaved={reload}
      />
    </div>
  );
}
