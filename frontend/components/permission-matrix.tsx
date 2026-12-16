"use client";

import { Fragment, useCallback, useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { InfoIcon, RotateCcwIcon } from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  getRoles,
  resetRolePresets,
  updateRolePreset,
  type Capability,
  type CapabilityRead,
  type RolePreset,
  type RolesResponse,
  type UserRole,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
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
import { Spinner } from "@/components/ui/spinner";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";

type LoadState = "loading" | "ready" | "error";

const ROLE_ORDER: UserRole[] = ["owner", "agent", "requester"];

const ROLE_LABELS: Record<UserRole, string> = {
  owner: "Owner",
  agent: "Agent",
  requester: "Requester",
};

const ROLE_HINTS: Record<UserRole, string> = {
  owner: "Full access",
  agent: "Editable preset",
  requester: "Fixed preset",
};

const ROLE_DESCRIPTIONS: Record<UserRole, string> = {
  owner:
    "Owners always have every capability. This column is locked and cannot be reduced.",
  agent:
    "Toggles write the shared agent preset. Changes apply to every agent without a per-person override on their next request.",
  requester:
    "The requester preset is fixed. Per-person overrides do not apply to requesters.",
};

type CapabilityGroup = { name: string; items: CapabilityRead[] };

function groupCatalog(catalog: CapabilityRead[]): CapabilityGroup[] {
  const map = new Map<string, CapabilityRead[]>();
  for (const item of catalog) {
    const list = map.get(item.group);
    if (list) list.push(item);
    else map.set(item.group, [item]);
  }
  return [...map.entries()].map(([name, items]) => ({ name, items: items }));
}

function presetCapabilities(
  roles: RolesResponse,
  role: UserRole,
): Set<string> {
  if (role === "owner") {
    return new Set(roles.catalog.map((item) => item.key));
  }
  const preset = roles.presets.find((item) => item.role === role);
  const capabilities = preset?.capabilities ?? roles.defaults[role] ?? [];
  return new Set(capabilities);
}

function MatrixSwitch({
  capability,
  role,
  checked,
  disabled,
  onCheckedChange,
}: {
  capability: CapabilityRead;
  role: UserRole;
  checked: boolean;
  disabled: boolean;
  onCheckedChange?: (checked: boolean) => void;
}) {
  const id = useId();
  const isAdminOrg = capability.key === "admin:org";
  const label =
    role === "owner"
      ? `${capability.label} for Owner: full access, locked`
      : role === "requester"
        ? `${capability.label} for Requester: fixed preset, locked`
        : isAdminOrg
          ? `${capability.label} for Agent: owner only, cannot be granted`
          : `${capability.label} for Agent`;
  const title =
    role === "owner"
      ? "Owners always have full access"
      : role === "requester"
        ? "The requester preset is fixed"
        : isAdminOrg
          ? "Owner only — cannot be granted to other roles"
          : undefined;

  return (
    <label
      htmlFor={id}
      title={title}
      className={cn(
        "inline-flex min-h-11 min-w-11 items-center justify-center",
        disabled ? "cursor-not-allowed" : "cursor-pointer",
      )}
    >
      <Switch
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={onCheckedChange}
        aria-label={label}
      />
    </label>
  );
}

function MatrixSkeleton() {
  return (
    <div
      aria-busy="true"
      className="flex flex-col gap-1 rounded-xl border bg-card p-4"
    >
      <span role="status" className="sr-only">
        Loading role presets
      </span>
      {Array.from({ length: 7 }, (_, index) => (
        <div
          key={index}
          className="flex items-center justify-between gap-4 border-b py-3 last:border-b-0"
          aria-hidden="true"
        >
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-48 max-w-full" />
            <Skeleton className="h-3 w-32 max-w-full" />
          </div>
          <Skeleton className="h-5 w-9 shrink-0 rounded-full" />
          <Skeleton className="hidden h-5 w-9 shrink-0 rounded-full sm:block" />
          <Skeleton className="hidden h-5 w-9 shrink-0 rounded-full sm:block" />
        </div>
      ))}
    </div>
  );
}

function RoleCapabilityCard({
  role,
  groups,
  capabilities,
  saving,
  onToggle,
}: {
  role: UserRole;
  groups: CapabilityGroup[];
  capabilities: Set<string>;
  saving: boolean;
  onToggle: (capability: CapabilityRead, checked: boolean) => void;
}) {
  const locked = role !== "agent";
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>{ROLE_LABELS[role]}</CardTitle>
          <Badge variant={role === "agent" ? "secondary" : "outline"}>
            {ROLE_HINTS[role]}
          </Badge>
        </div>
        <CardDescription>{ROLE_DESCRIPTIONS[role]}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {groups.map((group) => (
          <section key={group.name} className="flex flex-col gap-1">
            <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              {group.name}
            </h3>
            <div className="flex flex-col divide-y">
              {group.items.map((item) => {
                const isAdminOrg = item.key === "admin:org";
                const lockedForRole =
                  locked || (role === "agent" && isAdminOrg);
                return (
                  <div
                    key={item.key}
                    className="flex min-h-11 items-center justify-between gap-3 py-2"
                  >
                    <div className="flex min-w-0 flex-col">
                      <span className="text-sm">{item.label}</span>
                      <span className="font-mono text-xs text-muted-foreground">
                        {item.key}
                      </span>
                    </div>
                    <MatrixSwitch
                      capability={item}
                      role={role}
                      checked={capabilities.has(item.key)}
                      disabled={saving || lockedForRole}
                      onCheckedChange={
                        lockedForRole
                          ? undefined
                          : (checked) => onToggle(item, checked)
                      }
                    />
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </CardContent>
    </Card>
  );
}

/**
 * Role-preset matrix (plan §10.2): presets × capabilities only. Per-person
 * exceptions stay in People → Controls. The API owns every guard (owner and
 * requester immutability, `admin:org` not grantable); this screen only reflects
 * them.
 */
export function PermissionMatrix() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [roles, setRoles] = useState<RolesResponse | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [resetOpen, setResetOpen] = useState(false);
  const [resetting, setResetting] = useState(false);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);

    getRoles()
      .then((response) => {
        if (!active) return;
        setRoles(response);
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
            : "Could not load role presets. Try refreshing.",
        );
        setState("error");
      });

    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const groups = useMemo(
    () => (roles ? groupCatalog(roles.catalog) : []),
    [roles],
  );

  const ownerCaps = useMemo(
    () => (roles ? presetCapabilities(roles, "owner") : new Set<string>()),
    [roles],
  );
  const agentCaps = useMemo(
    () => (roles ? presetCapabilities(roles, "agent") : new Set<string>()),
    [roles],
  );
  const requesterCaps = useMemo(
    () => (roles ? presetCapabilities(roles, "requester") : new Set<string>()),
    [roles],
  );

  async function handleAgentToggle(
    capability: CapabilityRead,
    checked: boolean,
  ) {
    if (!roles || saving) return;
    if (capability.key === "admin:org") return;
    const next = new Set<string>(agentCaps);
    if (checked) next.add(capability.key);
    else next.delete(capability.key);

    setSaving(true);
    setActionError(null);
    try {
      const updated: RolePreset = await updateRolePreset(
        "agent",
        [...next].sort() as Capability[],
      );
      setRoles((current) =>
        current
          ? {
              ...current,
              presets: current.presets.map((preset) =>
                preset.role === "agent" ? updated : preset,
              ),
            }
          : current,
      );
      toast.success(
        checked
          ? `${capability.label} allowed for Agent`
          : `${capability.label} removed from Agent`,
      );
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setActionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not update the Agent preset. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleReset() {
    if (resetting) return;
    setResetting(true);
    setActionError(null);
    try {
      const response = await resetRolePresets();
      setRoles(response);
      setResetOpen(false);
      toast.success("Role presets reset to defaults");
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setActionError(
        cause instanceof ApiError
          ? cause.message
          : "Could not reset role presets. Try again.",
      );
      setResetOpen(false);
    } finally {
      setResetting(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Access
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            Role presets
          </h2>
          <p className="text-sm text-muted-foreground">
            Capabilities granted by role across the organization. Toggles apply
            to everyone with that role on their next request.
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          className="h-11"
          onClick={() => setResetOpen(true)}
          disabled={state !== "ready" || saving || resetting}
        >
          <RotateCcwIcon data-icon="inline-start" />
          Reset to defaults
        </Button>
      </div>

      <Alert>
        <InfoIcon />
        <AlertTitle>Changes apply to everyone with this role</AlertTitle>
        <AlertDescription>
          <p>
            Per-person exceptions live in{" "}
            <Link
              href="/admin/people"
              className="font-medium text-foreground underline underline-offset-4 transition-colors hover:text-primary"
            >
              People
            </Link>
            . Use People → Controls for one-off allow or deny overrides.
          </p>
        </AlertDescription>
      </Alert>

      {actionError && <ErrorAlert description={actionError} />}

      {state === "loading" && <MatrixSkeleton />}

      {state === "error" && (
        <ErrorAlert
          description={loadError ?? "Could not load role presets."}
          onRetry={() => setReloadToken((token) => token + 1)}
        />
      )}

      {state === "ready" && roles && (
        <>
          <div
            aria-busy={saving}
            className="hidden overflow-hidden rounded-xl border bg-card shadow-sm md:block"
          >
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-[46%]">Capability</TableHead>
                  <TableHead className="w-[18%] text-center">
                    <span className="flex flex-col items-center gap-0.5">
                      <span>Owner</span>
                      <span className="text-xs font-normal text-muted-foreground">
                        {ROLE_HINTS.owner}
                      </span>
                    </span>
                  </TableHead>
                  <TableHead className="w-[18%] text-center">
                    <span className="flex flex-col items-center gap-0.5">
                      <span className="inline-flex items-center gap-1.5">
                        Agent
                        {saving && <Spinner className="size-3" />}
                      </span>
                      <span className="text-xs font-normal text-muted-foreground">
                        {ROLE_HINTS.agent}
                      </span>
                    </span>
                  </TableHead>
                  <TableHead className="w-[18%] text-center">
                    <span className="flex flex-col items-center gap-0.5">
                      <span>Requester</span>
                      <span className="text-xs font-normal text-muted-foreground">
                        {ROLE_HINTS.requester}
                      </span>
                    </span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {groups.map((group) => (
                  <Fragment key={group.name}>
                    <TableRow className="bg-muted/40 hover:bg-muted/40">
                      <TableCell
                        colSpan={4}
                        className="py-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase"
                      >
                        {group.name}
                      </TableCell>
                    </TableRow>
                    {group.items.map((item) => {
                      const isAdminOrg = item.key === "admin:org";
                      return (
                        <TableRow key={item.key}>
                          <TableCell className="py-3 whitespace-normal">
                            <div className="flex flex-col gap-0.5">
                              <span className="text-sm font-medium">
                                {item.label}
                              </span>
                              <span className="font-mono text-xs text-muted-foreground">
                                {item.key}
                              </span>
                              {isAdminOrg && (
                                <span className="text-xs text-muted-foreground">
                                  Owner only — cannot be granted to other roles
                                </span>
                              )}
                            </div>
                          </TableCell>
                          <TableCell className="text-center">
                            <div className="flex justify-center">
                              <MatrixSwitch
                                capability={item}
                                role="owner"
                                checked={ownerCaps.has(item.key)}
                                disabled
                              />
                            </div>
                          </TableCell>
                          <TableCell className="text-center">
                            <div className="flex justify-center">
                              <MatrixSwitch
                                capability={item}
                                role="agent"
                                checked={agentCaps.has(item.key)}
                                disabled={saving || isAdminOrg}
                                onCheckedChange={
                                  isAdminOrg
                                    ? undefined
                                    : (checked) =>
                                        void handleAgentToggle(item, checked)
                                }
                              />
                            </div>
                          </TableCell>
                          <TableCell className="text-center">
                            <div className="flex justify-center">
                              <MatrixSwitch
                                capability={item}
                                role="requester"
                                checked={requesterCaps.has(item.key)}
                                disabled
                              />
                            </div>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </div>

          <div className="flex flex-col gap-4 md:hidden">
            {ROLE_ORDER.map((role) => (
              <RoleCapabilityCard
                key={role}
                role={role}
                groups={groups}
                capabilities={
                  role === "owner"
                    ? ownerCaps
                    : role === "agent"
                      ? agentCaps
                      : requesterCaps
                }
                saving={saving}
                onToggle={(capability, checked) =>
                  void handleAgentToggle(capability, checked)
                }
              />
            ))}
          </div>
        </>
      )}

      <AlertDialog
        open={resetOpen}
        onOpenChange={(next) => {
          if (!resetting) setResetOpen(next);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Reset Agent and Requester presets to defaults?
            </AlertDialogTitle>
            <AlertDialogDescription>
              This restores the Agent and Requester presets to their default
              capabilities. Owners always have full access and are not affected.
              Per-person overrides in People stay as they are.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="h-11" disabled={resetting}>
              Cancel
            </AlertDialogCancel>
            <Button
              type="button"
              className="h-11"
              onClick={() => void handleReset()}
              disabled={resetting}
            >
              {resetting && <Spinner data-icon="inline-start" />}
              {resetting ? "Resetting…" : "Reset to defaults"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
