"use client";

import { useEffect, useState } from "react";
import {
  CopyIcon,
  EyeIcon,
  EyeOffIcon,
  KeyRoundIcon,
  MoreHorizontalIcon,
  PencilIcon,
  PlugZapIcon,
  RefreshCwIcon,
  Trash2Icon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  deleteProvider,
  rotateProviderKeys,
  updateProvider,
  verifyProvider,
  type ProviderCredential,
  type ProviderKind,
} from "@/lib/api";
import { formatDate } from "@/lib/format";

import { ErrorAlert } from "@/components/error-alert";
import { TextField } from "@/components/form-fields";
import { ProviderLogo, providerMeta } from "@/components/provider-logo";
import { StatusDot, type StatusTone } from "@/components/status-dot";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

function credentialStatus(status: ProviderCredential["status"]): {
  tone: StatusTone;
  label: string;
} {
  if (status === "ok") return { tone: "success", label: "Verified" };
  if (status === "error") return { tone: "danger", label: "Failed" };
  if (status === "disabled") return { tone: "muted", label: "Disabled" };
  return { tone: "muted", label: "Not verified" };
}

function baseUrlRequired(kind: ProviderKind): boolean {
  return kind === "openai_compatible" || kind === "azure_openai";
}

function ProviderFormDialog({
  open,
  onOpenChange,
  credential,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  credential: ProviderCredential | null;
  onSaved: () => void;
}) {
  const [label, setLabel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [labelError, setLabelError] = useState<string | null>(null);
  const [baseError, setBaseError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open || !credential) return;
    setLabel(credential.label);
    setBaseUrl(
      credential.base_url ??
        providerMeta(credential.kind).defaultBaseUrl ??
        "",
    );
    setApiKey("");
    setShowKey(false);
    setLabelError(null);
    setBaseError(null);
    setFormError(null);
    setSubmitting(false);
  }, [open, credential]);

  if (!credential) return null;
  const current = credential;
  const meta = providerMeta(current.kind);
  const editableBase = baseUrlRequired(current.kind);

  function handleOpenChange(next: boolean) {
    if (submitting) return;
    onOpenChange(next);
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const trimmedLabel = label.trim();
    const trimmedBase = baseUrl.trim();
    if (!trimmedLabel) {
      setLabelError("Enter a label for this provider.");
      return;
    }
    if (editableBase && !trimmedBase) {
      setBaseError("Enter the endpoint base URL for this provider.");
      return;
    }
    setLabelError(null);
    setBaseError(null);
    setFormError(null);
    setSubmitting(true);
    try {
      const patch: Parameters<typeof updateProvider>[1] = {};
      if (trimmedLabel !== current.label) patch.label = trimmedLabel;
      if (editableBase && trimmedBase !== (current.base_url ?? "")) {
        patch.base_url = trimmedBase;
        patch.change_base_url = true;
      }
      if (apiKey.trim()) patch.api_key = apiKey.trim();
      if (Object.keys(patch).length === 0) {
        onOpenChange(false);
        return;
      }
      await updateProvider(current.id, patch);
      toast.success("Provider updated");
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 400) {
        setBaseError(cause.message);
      } else {
        setFormError(
          cause instanceof ApiError
            ? cause.message
            : "Could not update this provider. Try again.",
        );
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Edit provider</DialogTitle>
          <DialogDescription>
            Update the label, endpoint, or stored API key. Changing the key or
            base URL resets verification.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="flex flex-col gap-4"
        >
          <div className="flex items-center gap-2 text-sm">
            <ProviderLogo kind={credential.kind} className="size-4" />
            <span className="font-medium">{meta.label}</span>
          </div>

          <div className="flex flex-col gap-1.5">
            <TextField
              id="edit-provider-label"
              label="Label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              maxLength={120}
              disabled={submitting}
              className="h-11"
              aria-invalid={labelError !== null}
            />
            {labelError && <FieldError>{labelError}</FieldError>}
          </div>

          <div className="flex flex-col gap-1.5">
            <TextField
              id="edit-provider-base-url"
              label="Base URL"
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              readOnly={!editableBase}
              disabled={submitting}
              className={
                editableBase
                  ? "h-11"
                  : "h-11 bg-muted/50 text-muted-foreground"
              }
              description={
                editableBase
                  ? "HTTPS endpoint. Private and loopback addresses are rejected."
                  : "Default endpoint for this provider kind."
              }
              aria-invalid={baseError !== null}
            />
            {baseError && <FieldError>{baseError}</FieldError>}
          </div>

          <Field>
            <FieldLabel htmlFor="edit-provider-api-key">
              New API key
            </FieldLabel>
            <div className="relative">
              <Input
                id="edit-provider-api-key"
                type={showKey ? "text" : "password"}
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder="Leave blank to keep the stored key"
                autoComplete="new-password"
                disabled={submitting}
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
              {credential.has_key
                ? `Stored key ends in ••••${credential.last4 ?? ""}. Enter a new key only to replace it.`
                : "No key stored yet. Enter one to connect this provider."}
            </FieldDescription>
          </Field>

          {formError && <ErrorAlert description={formError} />}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => handleOpenChange(false)}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button type="submit" className="h-11" disabled={submitting}>
              {submitting && <Spinner data-icon="inline-start" />}
              Save changes
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RotateKeyDialog({
  open,
  onOpenChange,
  credential,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  credential: ProviderCredential | null;
  onSaved: () => void;
}) {
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setApiKey("");
    setShowKey(false);
    setError(null);
    setSubmitting(false);
  }, [open, credential?.id]);

  if (!credential) return null;

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const trimmed = apiKey.trim();
    if (!trimmed) {
      setError("Enter the new API key.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await updateProvider(credential!.id, { api_key: trimmed });
      toast.success("API key rotated");
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not rotate this key. Try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Rotate key · {credential.label}</DialogTitle>
          <DialogDescription>
            Replace the stored API key. The new key is encrypted at rest and
            never returned by the API. Rotating resets verification.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="flex flex-col gap-4"
        >
          <Field>
            <FieldLabel htmlFor="rotate-provider-api-key">New API key</FieldLabel>
            <div className="relative">
              <Input
                id="rotate-provider-api-key"
                type={showKey ? "text" : "password"}
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                autoComplete="new-password"
                autoFocus
                disabled={submitting}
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
              {credential.has_key
                ? `Current key ends in ••••${credential.last4 ?? ""}.`
                : "This provider has no stored key yet."}
            </FieldDescription>
          </Field>
          {error && <FieldError>{error}</FieldError>}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              className="h-11"
              disabled={submitting || !apiKey.trim()}
            >
              {submitting && <Spinner data-icon="inline-start" />}
              Rotate key
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function DeleteProviderDialog({
  open,
  onOpenChange,
  credential,
  onDeleted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  credential: ProviderCredential | null;
  onDeleted: () => void;
}) {
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setConfirmation("");
    setError(null);
    setSubmitting(false);
  }, [open, credential?.id]);

  if (!credential) return null;
  const matches = confirmation.trim() === credential.label;

  async function copyLabel() {
    if (!credential) return;
    try {
      await navigator.clipboard.writeText(credential.label);
      toast.success("Copied. Paste it below to confirm.");
    } catch {
      toast.error("Could not copy. Type it instead.");
    }
  }

  async function handleDelete() {
    if (!credential || !matches || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await deleteProvider(credential.id);
      toast.success("Provider deleted");
      onDeleted();
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not delete this provider. Try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Delete {credential.label}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Deleting removes this credential and its stored API key. Providers
            still referenced by a model binding cannot be deleted.
          </AlertDialogDescription>
        </AlertDialogHeader>

        {error && <ErrorAlert description={error} />}

        <div className="flex flex-col gap-1.5">
          <div className="flex items-center gap-1">
            <label
              htmlFor="provider-delete-confirm"
              className="text-sm font-medium"
            >
              Type <span className="font-mono text-xs">{credential.label}</span>{" "}
              to confirm
            </label>
            <button
              type="button"
              onClick={() => void copyLabel()}
              disabled={submitting}
              aria-label={`Copy ${credential.label}`}
              className="inline-flex size-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <CopyIcon className="size-3.5" />
            </button>
          </div>
          <Input
            id="provider-delete-confirm"
            value={confirmation}
            onChange={(event) => setConfirmation(event.target.value)}
            disabled={submitting}
            autoComplete="off"
            className="h-11"
          />
        </div>

        <AlertDialogFooter>
          <Button
            type="button"
            variant="outline"
            className="h-11"
            onClick={() => onOpenChange(false)}
            disabled={submitting}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            className="h-11"
            onClick={() => void handleDelete()}
            disabled={!matches || submitting}
          >
            {submitting && <Spinner data-icon="inline-start" />}
            Delete provider
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function RowActions({
  credential,
  verifying,
  onVerify,
  onRotate,
  onEdit,
  onDelete,
}: {
  credential: ProviderCredential;
  verifying: boolean;
  onVerify: () => void;
  onRotate: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  function run(action: () => void) {
    setOpen(false);
    action();
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`Actions for ${credential.label}`}
          className="h-11 w-11"
          disabled={verifying}
        >
          {verifying ? (
            <Spinner />
          ) : (
            <MoreHorizontalIcon aria-hidden="true" />
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-56 p-1">
        <div role="menu" aria-label={`Actions for ${credential.label}`}>
          <button
            type="button"
            role="menuitem"
            onClick={() => run(onVerify)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <PlugZapIcon aria-hidden="true" className="size-4" />
            Verify connection
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => run(onRotate)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <KeyRoundIcon aria-hidden="true" className="size-4" />
            Rotate key
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => run(onEdit)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <PencilIcon aria-hidden="true" className="size-4" />
            Edit
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => run(onDelete)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm text-destructive transition-colors hover:bg-destructive/10 focus-visible:bg-destructive/10 focus-visible:outline-none"
          >
            <Trash2Icon aria-hidden="true" className="size-4" />
            Delete
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

function ProviderSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2">
      <span role="status" className="sr-only">
        Loading providers
      </span>
      {Array.from({ length: 3 }, (_, index) => (
        <div
          key={index}
          className="flex items-center gap-4 rounded-lg border p-3"
          aria-hidden="true"
        >
          <Skeleton className="size-8 rounded-md" />
          <div className="flex flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-3 w-44" />
          </div>
          <Skeleton className="hidden h-4 w-24 md:block" />
          <Skeleton className="hidden h-4 w-20 sm:block" />
          <Skeleton className="h-8 w-8" />
        </div>
      ))}
    </div>
  );
}

/**
 * Providers table (plan §10.2): masked key, base URL, status, last verified,
 * and per-row Verify / Rotate key / Edit / Delete actions.
 */
export function ProviderTable({
  providers,
  loading,
  error,
  onRetry,
  onChanged,
  onAddProvider,
}: {
  providers: ProviderCredential[];
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onChanged: () => void;
  onAddProvider: () => void;
}) {
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [reencrypting, setReencrypting] = useState(false);
  const [editTarget, setEditTarget] = useState<ProviderCredential | null>(null);
  const [rotateTarget, setRotateTarget] = useState<ProviderCredential | null>(
    null,
  );
  const [deleteTarget, setDeleteTarget] = useState<ProviderCredential | null>(
    null,
  );

  async function handleVerify(credential: ProviderCredential) {
    if (verifyingId) return;
    setVerifyingId(credential.id);
    try {
      const updated = await verifyProvider(credential.id);
      if (updated.status === "ok") {
        const discovered = updated.extra?.discovered_models;
        const count = Array.isArray(discovered) ? discovered.length : 0;
        toast.success(
          count > 0
            ? `Connection verified · ${count} ${count === 1 ? "model" : "models"} discovered.`
            : "Connection verified",
        );
      } else {
        toast.error(
          updated.last_error ||
            "Connection failed. Check the base URL and API key.",
        );
      }
      onChanged();
    } catch (cause) {
      toast.error(
        cause instanceof ApiError
          ? cause.message
          : "Could not verify this provider. Try again.",
      );
    } finally {
      setVerifyingId(null);
    }
  }

  async function handleReencrypt() {
    if (reencrypting) return;
    setReencrypting(true);
    try {
      const result = await rotateProviderKeys();
      toast.success(
        `Re-encrypted ${result.rotated} ${result.rotated === 1 ? "credential" : "credentials"} under the current key`,
      );
      onChanged();
    } catch (cause) {
      toast.error(
        cause instanceof ApiError
          ? cause.message
          : "Could not re-encrypt stored keys. Try again.",
      );
    } finally {
      setReencrypting(false);
    }
  }

  return (
    <>
      <div className="flex flex-col gap-4">
        {!loading && !error && providers.length > 0 && (
          <div className="flex justify-end">
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => void handleReencrypt()}
              disabled={reencrypting}
            >
              {reencrypting ? (
                <Spinner data-icon="inline-start" />
              ) : (
                <RefreshCwIcon data-icon="inline-start" />
              )}
              Re-encrypt stored keys
            </Button>
          </div>
        )}

        {loading && <ProviderSkeleton />}

        {!loading && error && (
          <ErrorAlert
            description={error}
            onRetry={onRetry}
          />
        )}

        {!loading && !error && providers.length === 0 && (
          <Empty className="p-6 md:p-8">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <KeyRoundIcon />
              </EmptyMedia>
              <EmptyTitle>No providers connected</EmptyTitle>
              <EmptyDescription>
                Add a provider with an API key so the pipeline can call its
                models.
              </EmptyDescription>
            </EmptyHeader>
            <EmptyContent>
              <Button
                type="button"
                className="h-11"
                onClick={onAddProvider}
              >
                Add provider
              </Button>
            </EmptyContent>
          </Empty>
        )}

        {!loading && !error && providers.length > 0 && (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Provider</TableHead>
                <TableHead>API key</TableHead>
                <TableHead>Base URL</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last verified</TableHead>
                <TableHead className="w-12">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {providers.map((credential) => {
                const meta = providerMeta(credential.kind);
                const status = credentialStatus(credential.status);
                const effectiveBaseUrl =
                  credential.base_url ?? meta.defaultBaseUrl ?? "—";
                return (
                  <TableRow key={credential.id}>
                    <TableCell className="min-w-44 py-3 whitespace-normal">
                      <div className="flex items-center gap-2">
                        <ProviderLogo kind={credential.kind} />
                        <div className="flex min-w-0 flex-col">
                          <span className="truncate text-sm font-medium">
                            {credential.label}
                          </span>
                          <span className="text-xs text-muted-foreground">
                            {meta.label}
                          </span>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs whitespace-nowrap">
                      {credential.has_key ? (
                        `••••${credential.last4 ?? ""}`
                      ) : (
                        <span className="font-sans text-muted-foreground">
                          No key
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="max-w-60">
                      <span
                        className="block truncate font-mono text-xs text-muted-foreground"
                        title={effectiveBaseUrl}
                      >
                        {effectiveBaseUrl}
                      </span>
                    </TableCell>
                    <TableCell className="max-w-56 whitespace-normal">
                      <div className="flex flex-col gap-0.5">
                        <StatusDot tone={status.tone} label={status.label} />
                        {credential.status === "error" &&
                          credential.last_error && (
                            <span
                              className="line-clamp-2 text-xs break-words text-destructive"
                              title={credential.last_error}
                            >
                              {credential.last_error}
                            </span>
                          )}
                      </div>
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap text-muted-foreground">
                      {formatDate(credential.last_checked_at)}
                    </TableCell>
                    <TableCell className="text-right">
                      <RowActions
                        credential={credential}
                        verifying={verifyingId === credential.id}
                        onVerify={() => void handleVerify(credential)}
                        onRotate={() => setRotateTarget(credential)}
                        onEdit={() => setEditTarget(credential)}
                        onDelete={() => setDeleteTarget(credential)}
                      />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </div>

      <ProviderFormDialog
        open={editTarget !== null}
        onOpenChange={(open) => {
          if (!open) setEditTarget(null);
        }}
        credential={editTarget}
        onSaved={onChanged}
      />

      <RotateKeyDialog
        open={rotateTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRotateTarget(null);
        }}
        credential={rotateTarget}
        onSaved={onChanged}
      />

      <DeleteProviderDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        credential={deleteTarget}
        onDeleted={onChanged}
      />
    </>
  );
}
