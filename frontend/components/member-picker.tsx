"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import {
  ApiError,
  listAdminUsers,
  listDepartmentMembers,
  replaceDepartmentMembers,
  type AdminUser,
  type DepartmentMember,
  type DepartmentNode,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { ROLE_LABELS } from "@/components/profile-sheet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from "@/components/ui/empty";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

type MemberDraft = { member: boolean; lead: boolean };

type LoadState = "loading" | "ready" | "error";

function toDraft(members: DepartmentMember[]): Record<string, MemberDraft> {
  const draft: Record<string, MemberDraft> = {};
  for (const member of members) {
    draft[member.user_id] = { member: true, lead: member.is_lead };
  }
  return draft;
}

/**
 * Department membership editor (plan §10.2). Sends the full membership set on
 * save; a lead is always kept as a member so the API's invariant holds.
 */
export function MemberPicker({
  open,
  onOpenChange,
  department,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  department: DepartmentNode | null;
  onSaved: () => void;
}) {
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [initial, setInitial] = useState<Record<string, MemberDraft>>({});
  const [draft, setDraft] = useState<Record<string, MemberDraft>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const departmentId = department?.id ?? null;

  const load = useCallback(async () => {
    if (!departmentId) return;
    setState("loading");
    setLoadError(null);
    setSaveError(null);
    try {
      const [memberRows, userResponse] = await Promise.all([
        listDepartmentMembers(departmentId),
        listAdminUsers(),
      ]);
      const next = toDraft(memberRows);
      setUsers(userResponse.items);
      setInitial(next);
      setDraft(next);
      setState("ready");
    } catch (cause) {
      setLoadError(
        cause instanceof ApiError
          ? cause.message
          : "Could not load department members. Try again.",
      );
      setState("error");
    }
  }, [departmentId]);

  useEffect(() => {
    if (!open || !departmentId) return;
    void load();
  }, [open, departmentId, reloadToken, load]);

  const visibleUsers = useMemo(() => {
    const currentMembers = new Set(Object.keys(initial));
    return users.filter(
      (user) => user.active || currentMembers.has(user.id),
    );
  }, [users, initial]);

  const dirty = useMemo(
    () => JSON.stringify(draft) !== JSON.stringify(initial),
    [draft, initial],
  );

  function toggleMember(userId: string, next: boolean) {
    setDraft((current) => ({
      ...current,
      [userId]: {
        member: next,
        lead: next ? (current[userId]?.lead ?? false) : false,
      },
    }));
  }

  function toggleLead(userId: string, next: boolean) {
    setDraft((current) => ({
      ...current,
      [userId]: {
        member: next ? true : (current[userId]?.member ?? false),
        lead: next,
      },
    }));
  }

  async function handleSave() {
    if (!departmentId || saving || !dirty) return;
    setSaving(true);
    setSaveError(null);
    try {
      const members = Object.entries(draft)
        .filter(([, entry]) => entry.member)
        .map(([user_id, entry]) => ({ user_id, is_lead: entry.lead }));
      await replaceDepartmentMembers(departmentId, members);
      toast.success("Department members saved");
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      setSaveError(
        cause instanceof ApiError
          ? cause.message
          : "Could not save department members. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  function handleOpenChange(next: boolean) {
    if (saving) return;
    onOpenChange(next);
  }

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetContent className="w-full gap-0 p-0 sm:max-w-xl">
        <SheetHeader className="border-b p-4 pr-12">
          <SheetTitle>
            Members{department ? ` · ${department.name}` : ""}
          </SheetTitle>
          <SheetDescription>
            Choose who belongs to this department and mark leads. Leads can
            manage this department&apos;s agents and always count as members.
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="min-h-0 flex-1">
          <div className="flex flex-col gap-1 p-4">
            {state === "loading" && (
              <div
                aria-busy="true"
                className="flex flex-col gap-2"
              >
                <span role="status" className="sr-only">
                  Loading department members
                </span>
                {Array.from({ length: 5 }, (_, index) => (
                  <div
                    key={index}
                    className="flex items-center gap-4 rounded-lg border p-3"
                    aria-hidden="true"
                  >
                    <div className="flex flex-1 flex-col gap-1.5">
                      <Skeleton className="h-4 w-40 max-w-full" />
                      <Skeleton className="h-3 w-56 max-w-full" />
                    </div>
                    <Skeleton className="h-4 w-16" />
                    <Skeleton className="h-4 w-16" />
                  </div>
                ))}
              </div>
            )}

            {state === "error" && (
              <ErrorAlert
                description={loadError ?? "Could not load department members."}
                onRetry={() => setReloadToken((token) => token + 1)}
              />
            )}

            {state === "ready" && visibleUsers.length === 0 && (
              <Empty className="p-6">
                <EmptyHeader>
                  <EmptyTitle>No people available</EmptyTitle>
                  <EmptyDescription>
                    Add people in the People screen before assigning department
                    members.
                  </EmptyDescription>
                </EmptyHeader>
              </Empty>
            )}

            {state === "ready" &&
              visibleUsers.map((user) => {
                const entry = draft[user.id] ?? {
                  member: false,
                  lead: false,
                };
                const name = user.name || user.email;
                return (
                  <div
                    key={user.id}
                    className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-lg border px-3 py-2"
                  >
                    <div className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-sm font-medium">
                        {name}
                      </span>
                      <span className="truncate text-xs text-muted-foreground">
                        {user.email}
                      </span>
                    </div>
                    <Badge variant="outline">{ROLE_LABELS[user.role]}</Badge>
                    <div className="flex items-center gap-4">
                      <label className="flex min-h-11 cursor-pointer items-center gap-2 text-sm">
                        <Checkbox
                          checked={entry.member}
                          onCheckedChange={(checked) =>
                            toggleMember(user.id, checked === true)
                          }
                          disabled={saving}
                          aria-label={`${name} is a member`}
                        />
                        Member
                      </label>
                      <label className="flex min-h-11 cursor-pointer items-center gap-2 text-sm">
                        <Checkbox
                          checked={entry.lead}
                          onCheckedChange={(checked) =>
                            toggleLead(user.id, checked === true)
                          }
                          disabled={saving || !entry.member}
                          aria-label={`${name} is a lead`}
                        />
                        Lead
                      </label>
                    </div>
                  </div>
                );
              })}
          </div>
        </ScrollArea>

        <SheetFooter className="border-t p-4">
          {saveError && <ErrorAlert description={saveError} />}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={() => handleOpenChange(false)}
              disabled={saving}
            >
              Cancel
            </Button>
            <Button
              type="button"
              className="h-11"
              onClick={() => void handleSave()}
              disabled={saving || state !== "ready" || !dirty}
            >
              {saving && <Spinner data-icon="inline-start" />}
              Save changes
            </Button>
          </div>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
