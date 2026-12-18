"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  EyeIcon,
  EyeOffIcon,
  PlugZapIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  createProvider,
  deleteBinding,
  getEmbeddingImpact,
  testBinding,
  updateBinding,
  updateProvider,
  verifyProvider,
  type EmbeddingImpact,
  type ModelBinding,
  type ModelBindingTestResult,
  type ModelOption,
  type ModelPurpose,
  type ProviderCredential,
  type ProviderCredentialUpdate,
  type ProviderKind,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import { PURPOSE_META } from "@/components/binding-card";
import { ErrorAlert } from "@/components/error-alert";
import { ModelImpactPanel } from "@/components/model-impact-panel";
import { ModelPicker } from "@/components/model-picker";
import {
  PROVIDER_KINDS,
  ProviderLogo,
  providerMeta,
} from "@/components/provider-logo";
import { StatusDot, type StatusTone } from "@/components/status-dot";
import { TextField } from "@/components/form-fields";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";

type WizardStep = { key: string; label: string };

function manualOption(id: string, purpose: ModelPurpose): ModelOption {
  return {
    id,
    label: id,
    purposes: [purpose],
    source: "manual",
    context_window: null,
    dimensions: null,
  };
}

function credentialStatus(status: ProviderCredential["status"]): {
  tone: StatusTone;
  label: string;
} {
  if (status === "ok") return { tone: "success", label: "Verified" };
  if (status === "error") return { tone: "danger", label: "Failed" };
  if (status === "disabled") return { tone: "muted", label: "Disabled" };
  return { tone: "muted", label: "Not verified" };
}

function parsePrice(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) {
    throw new Error("Enter a positive number or leave the price blank.");
  }
  return parsed;
}

export type ProviderWizardProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Bind the chosen model to this purpose. Null adds a provider only. */
  purpose: ModelPurpose | null;
  /** Existing credential to scope the flow to (binding change). */
  credential?: ProviderCredential | null;
  /** Existing binding for the purpose, when one is configured. */
  binding?: ModelBinding | null;
  onSaved: () => void;
};

/**
 * Provider setup wizard (plan §10.2). Adding a provider walks through provider
 * -> credentials -> optional model -> review. Changing an existing binding
 * reuses the connection + model steps scoped to its credential, and an
 * embedding change opens on the informational impact panel first.
 */
export function ProviderWizard({
  open,
  onOpenChange,
  purpose,
  credential,
  binding,
  onSaved,
}: ProviderWizardProps) {
  const existingCredential = credential ?? binding?.credential ?? null;
  const isBindingMode = purpose !== null && existingCredential !== null;

  const steps = useMemo<WizardStep[]>(() => {
    const list: WizardStep[] = [];
    if (isBindingMode) {
      if (purpose === "embedding") list.push({ key: "impact", label: "Impact" });
      list.push({ key: "credentials", label: "Connection" });
    } else {
      list.push({ key: "provider", label: "Provider" });
      list.push({ key: "credentials", label: "Credentials" });
    }
    if (purpose) list.push({ key: "model", label: "Model" });
    list.push({ key: "review", label: "Review" });
    return list;
  }, [isBindingMode, purpose]);

  const [stepIndex, setStepIndex] = useState(0);
  const [kind, setKind] = useState<ProviderKind>("google");
  const [label, setLabel] = useState("");
  const [labelTouched, setLabelTouched] = useState(false);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [savedCredential, setSavedCredential] =
    useState<ProviderCredential | null>(null);
  const [busy, setBusy] = useState<"test" | "next" | null>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [connectionNotice, setConnectionNotice] = useState<string | null>(null);

  const [model, setModel] = useState<ModelOption | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] =
    useState<ModelBindingTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const [impact, setImpact] = useState<EmbeddingImpact | null>(null);
  const [impactLoading, setImpactLoading] = useState(false);
  const [impactError, setImpactError] = useState<string | null>(null);
  const [impactToken, setImpactToken] = useState(0);

  const [showPricing, setShowPricing] = useState(false);
  const [inputPrice, setInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setStepIndex(0);
    setBusy(null);
    setFieldError(null);
    setConnectionError(null);
    setConnectionNotice(null);
    setApiKey("");
    setShowKey(false);
    setTesting(false);
    setTestResult(null);
    setTestError(null);
    setImpact(null);
    setImpactLoading(false);
    setImpactError(null);
    setShowPricing(false);
    setSubmitError(null);
    setSubmitting(false);

    if (isBindingMode && existingCredential) {
      const meta = providerMeta(existingCredential.kind);
      setSavedCredential(existingCredential);
      setKind(existingCredential.kind);
      setLabel(existingCredential.label);
      setLabelTouched(true);
      setBaseUrl(existingCredential.base_url ?? meta.defaultBaseUrl ?? "");
      setModel(
        binding && purpose ? manualOption(binding.model_id, purpose) : null,
      );
      setInputPrice(
        binding?.input_price_per_mtok != null
          ? String(binding.input_price_per_mtok)
          : "",
      );
      setOutputPrice(
        binding?.output_price_per_mtok != null
          ? String(binding.output_price_per_mtok)
          : "",
      );
    } else {
      const meta = PROVIDER_KINDS[0];
      setSavedCredential(null);
      setKind(meta.kind);
      setLabel(meta.label);
      setLabelTouched(false);
      setBaseUrl(meta.defaultBaseUrl ?? "");
      setModel(null);
      setInputPrice("");
      setOutputPrice("");
    }
  }, [open, isBindingMode, existingCredential, binding, purpose]);

  useEffect(() => {
    if (!open || purpose !== "embedding" || !isBindingMode) return;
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
  }, [open, purpose, isBindingMode, impactToken]);

  const currentStep = steps[Math.min(stepIndex, steps.length - 1)];
  const meta = providerMeta(kind);
  const defaultsAreKnown = meta.defaultBaseUrl !== null;

  const dialogTitle = (() => {
    if (isBindingMode && purpose) {
      return `Change ${PURPOSE_META[purpose].label} model`;
    }
    if (purpose) {
      return `Add provider for ${PURPOSE_META[purpose].label}`;
    }
    return "Add provider";
  })();

  const dialogDescription = (() => {
    if (purpose) {
      return `Connect a provider and choose the model that serves the ${PURPOSE_META[purpose].label.toLowerCase()} purpose.`;
    }
    return "Connect an AI provider. You can bind its models to pipeline purposes afterwards.";
  })();

  function handleKindChange(next: ProviderKind) {
    const nextMeta = providerMeta(next);
    const previousMeta = providerMeta(kind);
    setKind(next);
    if (!labelTouched || label === previousMeta.label) {
      setLabel(nextMeta.label);
    }
    setBaseUrl(nextMeta.defaultBaseUrl ?? "");
    setFieldError(null);
    setConnectionError(null);
    setConnectionNotice(null);
  }

  async function ensureCredential(): Promise<ProviderCredential | null> {
    const trimmedLabel = label.trim();
    const trimmedBase = baseUrl.trim();
    if (!trimmedLabel) {
      setFieldError("Enter a label for this provider.");
      return null;
    }
    if (!trimmedBase) {
      setFieldError("Enter a base URL for this provider.");
      return null;
    }
    setFieldError(null);

    if (savedCredential) {
      const patch: ProviderCredentialUpdate = {};
      if (trimmedLabel !== savedCredential.label) patch.label = trimmedLabel;
      if (
        !defaultsAreKnown &&
        trimmedBase !== (savedCredential.base_url ?? "")
      ) {
        patch.base_url = trimmedBase;
        patch.change_base_url = true;
      }
      if (apiKey.trim()) patch.api_key = apiKey.trim();
      if (Object.keys(patch).length === 0) return savedCredential;
      const updated = await updateProvider(savedCredential.id, patch);
      setSavedCredential(updated);
      setApiKey("");
      return updated;
    }

    const created = await createProvider({
      kind,
      label: trimmedLabel,
      base_url: trimmedBase || null,
      api_key: apiKey.trim() || null,
    });
    setSavedCredential(created);
    setApiKey("");
    return created;
  }

  async function handleTestConnection() {
    if (busy !== null) return;
    setBusy("test");
    setConnectionError(null);
    setConnectionNotice(null);
    try {
      const cred = await ensureCredential();
      if (!cred) return;
      const verified = await verifyProvider(cred.id);
      setSavedCredential(verified);
      if (verified.status === "ok") {
        const discovered = verified.extra?.discovered_models;
        const count = Array.isArray(discovered) ? discovered.length : 0;
        setConnectionNotice(
          count > 0
            ? `Connection verified · ${count} ${count === 1 ? "model" : "models"} discovered.`
            : "Connection verified.",
        );
      } else {
        setConnectionError(
          verified.last_error ||
            "Connection failed. Check the base URL and API key.",
        );
      }
    } catch (cause) {
      setConnectionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not test the connection. Try again.",
      );
    } finally {
      setBusy(null);
    }
  }

  async function handleCredentialsNext() {
    if (busy !== null) return;
    setBusy("next");
    setConnectionError(null);
    try {
      const cred = await ensureCredential();
      if (!cred) return;
      setStepIndex((index) => Math.min(index + 1, steps.length - 1));
    } catch (cause) {
      setConnectionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not save this provider. Try again.",
      );
    } finally {
      setBusy(null);
    }
  }

  async function handleSelectModel(nextModel: ModelOption) {
    if (!purpose || !savedCredential || testing) return;
    setModel(nextModel);
    setTestResult(null);
    setTestError(null);
    setTesting(true);
    const previous = binding ?? null;
    try {
      await updateBinding(purpose, {
        credential_id: savedCredential.id,
        model_id: nextModel.id,
        params: previous?.params ?? {},
        input_price_per_mtok: previous?.input_price_per_mtok ?? null,
        output_price_per_mtok: previous?.output_price_per_mtok ?? null,
      });
      const result = await testBinding(purpose);
      setTestResult(result);
      if (!result.passed) {
        // A failed contract test must not leave the binding pointing at a model
        // that cannot serve this purpose.
        if (previous?.credential) {
          await updateBinding(purpose, {
            credential_id: previous.credential.id,
            model_id: previous.model_id,
            params: previous.params,
            input_price_per_mtok: previous.input_price_per_mtok,
            output_price_per_mtok: previous.output_price_per_mtok,
          }).catch(() => undefined);
        } else if (!previous) {
          await deleteBinding(purpose).catch(() => undefined);
        }
      }
    } catch (cause) {
      setTestError(
        cause instanceof ApiError
          ? cause.message
          : "Could not test this model. Try again.",
      );
    } finally {
      setTesting(false);
    }
  }

  async function handleFinish() {
    if (submitting) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const cred = await ensureCredential();
      if (!cred) return;
      if (purpose) {
        if (!model || !testResult?.passed) {
          setSubmitError("Run the contract test before saving this binding.");
          return;
        }
        await updateBinding(purpose, {
          credential_id: cred.id,
          model_id: model.id,
          params: binding?.params ?? {},
          input_price_per_mtok: parsePrice(inputPrice),
          output_price_per_mtok: parsePrice(outputPrice),
        });
        toast.success(
          binding ? "Model binding updated" : "Model binding saved",
        );
      } else {
        toast.success(isBindingMode ? "Provider updated" : "Provider added");
      }
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      setSubmitError(
        cause instanceof ApiError
          ? cause.message
          : cause instanceof Error
            ? cause.message
            : "Could not save. Try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  function handlePrimary() {
    if (!currentStep) return;
    if (currentStep.key === "provider" || currentStep.key === "impact") {
      setStepIndex((index) => Math.min(index + 1, steps.length - 1));
      return;
    }
    if (currentStep.key === "credentials") {
      void handleCredentialsNext();
      return;
    }
    if (currentStep.key === "model") {
      setStepIndex((index) => Math.min(index + 1, steps.length - 1));
      return;
    }
    void handleFinish();
  }

  function handleBack() {
    if (busy !== null || testing || submitting) return;
    setStepIndex((index) => Math.max(0, index - 1));
  }

  function handleOpenChange(next: boolean) {
    if (!next && (busy !== null || testing || submitting)) return;
    onOpenChange(next);
  }

  const primaryDisabled =
    busy !== null ||
    testing ||
    submitting ||
    (currentStep?.key === "model" && !testResult?.passed);

  const primaryLabel = (() => {
    if (!currentStep) return "Next";
    if (currentStep.key === "credentials") {
      return busy === "next" ? "Saving…" : "Continue";
    }
    if (currentStep.key === "review") {
      if (submitting) return "Saving…";
      return purpose ? "Save binding" : "Save provider";
    }
    return "Next";
  })();

  const activeCredential = savedCredential ?? existingCredential;
  const credentialTone = activeCredential
    ? credentialStatus(activeCredential.status)
    : null;

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{dialogTitle}</DialogTitle>
          <DialogDescription>{dialogDescription}</DialogDescription>
        </DialogHeader>

        <ol
          aria-label="Setup steps"
          className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs"
        >
          {steps.map((step, index) => {
            const isDone = index < stepIndex;
            const isCurrent = index === stepIndex;
            return (
              <li
                key={step.key}
                aria-current={isCurrent ? "step" : undefined}
                className="flex items-center gap-1.5"
              >
                <span
                  className={cn(
                    "flex size-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium",
                    isDone && "border-primary bg-primary text-primary-foreground",
                    isCurrent && !isDone && "border-primary text-primary",
                    !isDone && !isCurrent && "text-muted-foreground",
                  )}
                >
                  {isDone ? (
                    <CheckIcon aria-hidden="true" className="size-3" />
                  ) : (
                    index + 1
                  )}
                </span>
                <span
                  className={cn(
                    "font-medium",
                    isCurrent ? "text-foreground" : "text-muted-foreground",
                  )}
                >
                  {step.label}
                </span>
              </li>
            );
          })}
        </ol>

        <div className="flex flex-col gap-4 py-1">
          {currentStep?.key === "impact" && (
            <ModelImpactPanel
              impact={impact}
              loading={impactLoading}
              error={impactError}
              onRetry={() => setImpactToken((token) => token + 1)}
              onReindexed={() => setImpactToken((token) => token + 1)}
            />
          )}

          {currentStep?.key === "provider" && (
            <div
              role="radiogroup"
              aria-label="Provider"
              className="grid gap-3 sm:grid-cols-2"
            >
              {PROVIDER_KINDS.map((entry) => {
                const selected = kind === entry.kind;
                return (
                  <button
                    key={entry.kind}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => handleKindChange(entry.kind)}
                    className={cn(
                      "flex min-h-24 items-start gap-3 rounded-lg border p-4 text-left transition-colors hover:bg-muted/40 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none",
                      selected
                        ? "border-primary bg-primary/5 ring-1 ring-primary"
                        : "border-border",
                    )}
                  >
                    <ProviderLogo kind={entry.kind} className="mt-0.5" />
                    <span className="flex min-w-0 flex-col gap-1">
                      <span className="text-sm font-medium">
                        {entry.label}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {entry.description}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {currentStep?.key === "credentials" && (
            <>
              {isBindingMode && activeCredential ? (
                <div className="flex flex-col gap-3 rounded-lg border p-4">
                  <div className="flex items-center gap-2">
                    <ProviderLogo kind={activeCredential.kind} />
                    <div className="flex min-w-0 flex-col">
                      <p className="text-sm font-medium">
                        {activeCredential.label}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {providerMeta(activeCredential.kind).label}
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-col gap-1">
                    <p className="text-xs text-muted-foreground">Base URL</p>
                    <p className="font-mono text-xs break-all">
                      {activeCredential.base_url ||
                        providerMeta(activeCredential.kind).defaultBaseUrl ||
                        "Not set"}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    {credentialTone && (
                      <StatusDot
                        tone={credentialTone.tone}
                        label={credentialTone.label}
                      />
                    )}
                    <span className="text-xs text-muted-foreground">
                      {activeCredential.has_key
                        ? `Key ending ••••${activeCredential.last4 ?? ""}`
                        : "No key stored"}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    To change the key or base URL, edit this provider from the
                    Providers table.
                  </p>
                  <div className="flex flex-col gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      className="h-11 w-fit"
                      onClick={() => void handleTestConnection()}
                      disabled={busy !== null}
                    >
                      {busy === "test" ? (
                        <Spinner data-icon="inline-start" />
                      ) : (
                        <PlugZapIcon data-icon="inline-start" />
                      )}
                      {busy === "test" ? "Testing…" : "Test connection"}
                    </Button>
                    {connectionNotice && (
                      <StatusDot
                        tone="success"
                        label={connectionNotice}
                      />
                    )}
                    {connectionError && (
                      <p
                        role="alert"
                        className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm break-words text-destructive"
                      >
                        {connectionError}
                      </p>
                    )}
                  </div>
                </div>
              ) : (
                <>
                  <TextField
                    id="provider-label"
                    label="Label"
                    value={label}
                    onChange={(event) => {
                      setLabel(event.target.value);
                      setLabelTouched(true);
                    }}
                    maxLength={120}
                    disabled={busy !== null}
                    className="h-11"
                  />
                  <TextField
                    id="provider-base-url"
                    label="Base URL"
                    value={baseUrl}
                    onChange={(event) => setBaseUrl(event.target.value)}
                    readOnly={defaultsAreKnown}
                    disabled={busy !== null}
                    className={cn(
                      "h-11",
                      defaultsAreKnown && "bg-muted/50 text-muted-foreground",
                    )}
                    description={
                      defaultsAreKnown
                        ? "Default endpoint for this provider."
                        : "HTTPS endpoint. Private and loopback addresses are rejected."
                    }
                  />
                  <Field>
                    <FieldLabel htmlFor="provider-api-key">API key</FieldLabel>
                    <div className="relative">
                      <Input
                        id="provider-api-key"
                        type={showKey ? "text" : "password"}
                        value={apiKey}
                        onChange={(event) => setApiKey(event.target.value)}
                        autoComplete="new-password"
                        disabled={busy !== null}
                        className="h-11 pr-12"
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={showKey ? "Hide API key" : "Show API key"}
                        onClick={() => setShowKey((visible) => !visible)}
                        className="absolute top-0 right-0 h-11 w-11"
                      >
                        {showKey ? (
                          <EyeOffIcon aria-hidden="true" />
                        ) : (
                          <EyeIcon aria-hidden="true" />
                        )}
                      </Button>
                    </div>
                    <FieldDescription>
                      {activeCredential?.has_key
                        ? `A key ending ••••${activeCredential.last4 ?? ""} is stored. Enter a new key only to replace it.`
                        : "Write-only. Stored encrypted and never displayed again."}
                    </FieldDescription>
                  </Field>
                  {fieldError && <FieldError>{fieldError}</FieldError>}

                  <div className="flex flex-col gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      className="h-11 w-fit"
                      onClick={() => void handleTestConnection()}
                      disabled={busy !== null}
                    >
                      {busy === "test" ? (
                        <Spinner data-icon="inline-start" />
                      ) : (
                        <PlugZapIcon data-icon="inline-start" />
                      )}
                      {busy === "test" ? "Testing…" : "Test connection"}
                    </Button>
                    {connectionNotice && (
                      <StatusDot tone="success" label={connectionNotice} />
                    )}
                    {connectionError && (
                      <p
                        role="alert"
                        className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm break-words text-destructive"
                      >
                        {connectionError}
                      </p>
                    )}
                  </div>
                </>
              )}
            </>
          )}

          {currentStep?.key === "model" && purpose && (
            <>
              <div className="flex flex-col gap-1">
                <p className="text-sm font-medium">
                  {PURPOSE_META[purpose].label} model
                </p>
                <p className="text-xs text-muted-foreground">
                  {PURPOSE_META[purpose].description} Selecting a model saves it
                  to this binding and runs the contract test right away.
                </p>
              </div>

              <div className="flex flex-col gap-2">
                <span className="text-sm font-medium">Model</span>
                <ModelPicker
                  credentialId={
                    savedCredential?.id ?? existingCredential?.id ?? null
                  }
                  purpose={purpose}
                  value={model?.id ?? ""}
                  onSelect={(next) => void handleSelectModel(next)}
                  disabled={testing}
                />
              </div>

              {!testing && model && !testResult && (
                <Button
                  type="button"
                  variant="outline"
                  className="h-11 w-fit"
                  onClick={() => void handleSelectModel(model)}
                >
                  Run contract test
                </Button>
              )}

              {testing && (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Spinner />
                  Running contract test…
                </div>
              )}

              {testResult && (
                <div className="flex flex-col gap-1 rounded-lg border p-3">
                  <StatusDot
                    tone={testResult.passed ? "success" : "danger"}
                    label={
                      testResult.passed
                        ? "Contract test passed"
                        : "Contract test failed"
                    }
                  />
                  <p className="text-xs tabular-nums text-muted-foreground">
                    {testResult.latency_ms} ms · {testResult.model_id} on{" "}
                    {testResult.provider}
                    {testResult.dimensions !== null && testResult.passed
                      ? ` · ${testResult.dimensions} dimensions`
                      : ""}
                  </p>
                  {!testResult.passed && testResult.detail && (
                    <p className="text-xs break-words text-destructive">
                      {testResult.detail}
                    </p>
                  )}
                </div>
              )}

              {testError && (
                <p
                  role="alert"
                  className="text-sm break-words text-destructive"
                >
                  {testError}
                </p>
              )}
            </>
          )}

          {currentStep?.key === "review" && (
            <>
              <dl className="grid gap-2 rounded-lg border p-4 text-sm">
                <div className="flex flex-col gap-1">
                  <dt className="text-xs text-muted-foreground">Provider</dt>
                  <dd className="flex items-center gap-2">
                    <ProviderLogo kind={kind} className="size-4" />
                    <span className="font-medium">
                      {activeCredential?.label ?? label}
                    </span>
                    <span className="text-muted-foreground">
                      · {providerMeta(kind).label}
                    </span>
                  </dd>
                </div>
                <div className="flex flex-col gap-1">
                  <dt className="text-xs text-muted-foreground">Base URL</dt>
                  <dd className="font-mono text-xs break-all">
                    {activeCredential?.base_url ?? baseUrl ?? "Not set"}
                  </dd>
                </div>
                <div className="flex flex-col gap-1">
                  <dt className="text-xs text-muted-foreground">API key</dt>
                  <dd className="text-sm">
                    {activeCredential?.has_key
                      ? `Stored (ending ••••${activeCredential.last4 ?? ""})`
                      : "Not stored"}
                  </dd>
                </div>
                {purpose && (
                  <>
                    <div className="flex flex-col gap-1">
                      <dt className="text-xs text-muted-foreground">Purpose</dt>
                      <dd className="text-sm">{PURPOSE_META[purpose].label}</dd>
                    </div>
                    <div className="flex flex-col gap-1">
                      <dt className="text-xs text-muted-foreground">Model</dt>
                      <dd className="font-mono text-xs break-all">
                        {model?.id ?? "—"}
                      </dd>
                    </div>
                  </>
                )}
              </dl>

              {purpose && (
                <div className="flex flex-col gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-11 w-fit justify-start px-2"
                    aria-expanded={showPricing}
                    onClick={() => setShowPricing((shown) => !shown)}
                  >
                    {showPricing ? (
                      <ChevronDownIcon data-icon="inline-start" />
                    ) : (
                      <ChevronRightIcon data-icon="inline-start" />
                    )}
                    Advanced — pricing
                  </Button>
                  {showPricing && (
                    <div className="grid gap-4 rounded-lg border p-4 sm:grid-cols-2">
                      <TextField
                        id="binding-input-price"
                        label="Input price (USD per MTok)"
                        type="number"
                        min={0}
                        step="0.0001"
                        inputMode="decimal"
                        value={inputPrice}
                        onChange={(event) => setInputPrice(event.target.value)}
                        disabled={submitting}
                        className="h-11 tabular-nums"
                      />
                      <TextField
                        id="binding-output-price"
                        label="Output price (USD per MTok)"
                        type="number"
                        min={0}
                        step="0.0001"
                        inputMode="decimal"
                        value={outputPrice}
                        onChange={(event) => setOutputPrice(event.target.value)}
                        disabled={submitting}
                        className="h-11 tabular-nums"
                      />
                      <p className="text-xs text-muted-foreground sm:col-span-2">
                        Leave blank to use the built-in price table, or for free
                        and self-hosted models. Unpriced models count spend as
                        $0.00 and trigger an Unpriced warning.
                      </p>
                    </div>
                  )}
                </div>
              )}

              <p className="text-xs text-muted-foreground">
                API keys are stored encrypted and never returned by the API
                after saving.
              </p>

              {submitError && <ErrorAlert description={submitError} />}
            </>
          )}
        </div>

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            {stepIndex > 0 && (
              <Button
                type="button"
                variant="outline"
                className="h-11"
                onClick={handleBack}
                disabled={busy !== null || testing || submitting}
              >
                <ChevronLeftIcon data-icon="inline-start" />
                Back
              </Button>
            )}
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => handleOpenChange(false)}
              disabled={busy !== null || testing || submitting}
            >
              Cancel
            </Button>
            <Button
              type="button"
              className="h-11"
              onClick={handlePrimary}
              disabled={primaryDisabled}
            >
              {busy === "next" || submitting ? (
                <Spinner data-icon="inline-start" />
              ) : null}
              {primaryLabel}
              {!busy &&
                !submitting &&
                currentStep?.key !== "review" && (
                  <ChevronRightIcon data-icon="inline-end" />
                )}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
