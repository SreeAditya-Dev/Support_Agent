"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { InfoIcon } from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  getAgentProfile,
  getUserPreview,
  updateAgentProfile,
  type AdminUser,
  type AgentProfile,
  type AgentProfileUpdateInput,
  type CapabilityEffect,
  type CapabilityRead,
  type DepartmentNode,
  type RolesResponse,
  type UserPreview,
  type UserRole,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";

import { CapabilityToggle, type OverrideChoice } from "@/components/capability-toggle";
import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextareaField, TextField } from "@/components/form-fields";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Spinner } from "@/components/ui/spinner";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export const ROLE_LABELS: Record<UserRole, string> = {
  owner: "Owner",
  agent: "Agent",
  requester: "Requester",
};

const ROLE_OPTIONS = [
  { value: "owner", label: "Owner" },
  { value: "agent", label: "Agent" },
  { value: "requester", label: "Requester" },
] as const;

export type FlatDepartment = {
  id: string;
  name: string;
  depth: number;
  active: boolean;
};

/** Depth-first flatten of the department tree, preserving parent order. */
export function flattenDepartments(nodes: DepartmentNode[]): FlatDepartment[] {
  const out: FlatDepartment[] = [];
  const walk = (list: DepartmentNode[], depth: number) => {
    for (const node of list) {
      out.push({
        id: node.id,
        name: node.name,
        depth,
        active: node.active,
      });
      walk(node.children, depth + 1);
    }
  };
  walk(nodes, 0);
  return out;
}

function roleCapabilities(role: UserRole, roles: RolesResponse): Set<string> {
  if (role === "owner") {
    return new Set(roles.catalog.map((item) => item.key));
  }
  const preset = roles.presets.find((item) => item.role === role);
  if (preset) return new Set(preset.capabilities);
  return new Set(roles.defaults[role] ?? []);
}

type DepartmentChoice = { selected: boolean; is_lead: boolean };

type Draft = {
  role: UserRole;
  departments: Record<string, DepartmentChoice>;
  all_departments: boolean;
  knowledge_mode: "all" | "departments";
  knowledge_department_ids: string[];
  overrides: Record<string, CapabilityEffect>;
  suggestion_accept_threshold: string;
  max_daily_suggestions: string;
  notes: string;
};

function initialDraft(
  profile: AgentProfile,
  departments: FlatDepartment[],
): Draft {
  const assignments: Record<string, DepartmentChoice> = {};
  for (const department of departments) {
    assignments[department.id] = { selected: false, is_lead: false };
  }
  for (const membership of profile.departments) {
    assignments[membership.id] = {
      selected: true,
      is_lead: membership.is_lead,
    };
  }
  return {
    role: profile.role,
    departments: assignments,
    all_departments: profile.all_departments,
    knowledge_mode: profile.knowledge_mode,
    knowledge_department_ids: [...new Set(profile.knowledge_department_ids)].sort(),
    overrides: { ...profile.overrides },
    suggestion_accept_threshold: String(profile.suggestion_accept_threshold),
    max_daily_suggestions:
      profile.max_daily_suggestions === null
        ? ""
        : String(profile.max_daily_suggestions),
    notes: profile.notes,
  };
}

function canonicalDraft(draft: Draft): string {
  const departments = Object.entries(draft.departments)
    .filter(([, choice]) => choice.selected)
    .map(([id, choice]) => ({ id, is_lead: choice.is_lead }))
    .sort((a, b) => a.id.localeCompare(b.id));
  const overrides = Object.entries(draft.overrides)
    .filter(([, effect]) => effect === "grant" || effect === "deny")
    .sort(([a], [b]) => a.localeCompare(b));
  return JSON.stringify({
    role: draft.role,
    departments,
    all_departments: draft.all_departments,
    knowledge_mode: draft.knowledge_mode,
    knowledge_department_ids: [...new Set(draft.knowledge_department_ids)].sort(),
    overrides,
    suggestion_accept_threshold: draft.suggestion_accept_threshold.trim(),
    max_daily_suggestions: draft.max_daily_suggestions.trim(),
    notes: draft.notes,
  });
}

function applyRole(draft: Draft, role: UserRole): Draft {
  if (role === "owner") {
    return {
      ...draft,
      role,
      all_departments: true,
      knowledge_mode: "all",
      knowledge_department_ids: [],
    };
  }
  if (role === "requester") {
    return {
      ...draft,
      role,
      all_departments: false,
      knowledge_mode: "departments",
      knowledge_department_ids: [],
      overrides: {},
    };
  }
  return { ...draft, role };
}

function buildPayload(
  draft: Draft,
  roles: RolesResponse,
): { input?: AgentProfileUpdateInput; error?: string } {
  const thresholdRaw = draft.suggestion_accept_threshold.trim();
  const threshold = Number(thresholdRaw);
  if (thresholdRaw === "" || Number.isNaN(threshold) || threshold < 0 || threshold > 1) {
    return {
      error: "Acceptance threshold must be a number between 0 and 1.",
    };
  }

  const maxRaw = draft.max_daily_suggestions.trim();
  let maxDaily: number | null = null;
  if (maxRaw !== "") {
    const parsed = Number(maxRaw);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 100_000) {
      return {
        error:
          "Daily suggestion limit must be a whole number between 1 and 100000, or blank for no limit.",
      };
    }
    maxDaily = parsed;
  }

  const isOwner = draft.role === "owner";
  const isRequester = draft.role === "requester";
  const inherited = roleCapabilities(draft.role, roles);

  const overrides: Record<string, CapabilityEffect> = {};
  if (!isRequester) {
    for (const [key, effect] of Object.entries(draft.overrides)) {
      if (effect !== "grant" && effect !== "deny") continue;
      // A deny on a capability the role already lacks is inert: labelled in
      // the UI and never stored (plan §10.2).
      if (effect === "deny" && !inherited.has(key)) continue;
      overrides[key] = effect;
    }
  }

  return {
    input: {
      role: draft.role,
      departments: Object.entries(draft.departments)
        .filter(([, choice]) => choice.selected)
        .map(([department_id, choice]) => ({
          department_id,
          is_lead: choice.is_lead,
        })),
      all_departments: isOwner ? true : isRequester ? false : draft.all_departments,
      knowledge_mode: isOwner
        ? "all"
        : isRequester
          ? "departments"
          : draft.knowledge_mode,
      knowledge_department_ids:
        isOwner || isRequester || draft.knowledge_mode === "all"
          ? []
          : [...new Set(draft.knowledge_department_ids)].sort(),
      overrides,
      suggestion_accept_threshold: Math.round(threshold * 1000) / 1000,
      max_daily_suggestions: maxDaily,
      notes: draft.notes,
    },
  };
}

function describeScope(
  profile: AgentProfile,
  departments: FlatDepartment[],
): string {
  if (profile.role === "owner") {
    return "Owners see every ticket and every document in the organization.";
  }
  if (profile.role === "requester") {
    return "Requesters see only the tickets they submitted themselves.";
  }

  const nameFor = (id: string): string =>
    departments.find((department) => department.id === id)?.name ??
    profile.departments.find((department) => department.id === id)?.name ??
    "Unknown department";

  let ticketSentence: string;
  if (profile.all_departments) {
    ticketSentence = "Sees tickets in every department.";
  } else if (profile.departments.length === 0) {
    ticketSentence =
      "Assigned to no department, so no department-scoped tickets are visible.";
  } else {
    const names = profile.departments.map((department) => department.name);
    ticketSentence = `Sees tickets in ${names.join(", ")}.`;
  }

  let knowledgeSentence: string;
  if (profile.knowledge_mode === "all") {
    knowledgeSentence = "Can read documents in every department.";
  } else if (profile.knowledge_department_ids.length === 0) {
    knowledgeSentence = "Can read org-wide documents only.";
  } else {
    const names = profile.knowledge_department_ids.map(nameFor);
    knowledgeSentence = `Can read documents from ${names.join(", ")} plus org-wide documents.`;
  }

  const leadNames = profile.departments
    .filter((department) => department.is_lead)
    .map((department) => department.name);
  const leadSentence =
    leadNames.length > 0
      ? ` Department lead in ${leadNames.join(", ")}.`
      : "";

  return `${ticketSentence} ${knowledgeSentence}${leadSentence}`;
}

type LoadState = "loading" | "ready" | "error";

export function ProfileSheet({
  userId,
  users,
  departments,
  roles,
  onClose,
  onSaved,
}: {
  userId: string;
  users: AdminUser[];
  departments: FlatDepartment[];
  roles: RolesResponse;
  onClose: () => void;
  onSaved: (profile: AgentProfile) => void;
}) {
  const router = useRouter();
  const { user: currentUser, refresh } = useAuth();

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  const [profile, setProfile] = useState<AgentProfile | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [baseline, setBaseline] = useState<string | null>(null);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [activeTab, setActiveTab] = useState("profile");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [preview, setPreview] = useState<UserPreview | null>(null);
  const [previewState, setPreviewState] = useState<LoadState>("loading");
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewToken, setPreviewToken] = useState(0);

  useEffect(() => {
    let active = true;
    setLoadState("loading");
    setLoadError(null);
    getAgentProfile(userId)
      .then((result) => {
        if (!active) return;
        const nextDraft = initialDraft(result, departments);
        setProfile(result);
        setDraft(nextDraft);
        setBaseline(canonicalDraft(nextDraft));
        setLoadState("ready");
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
            : "Could not load this person's profile.",
        );
        setLoadState("error");
      });
    return () => {
      active = false;
    };
  }, [userId, reloadToken, departments, handleSessionLost]);

  useEffect(() => {
    if (activeTab !== "preview") return;
    let active = true;
    setPreviewState("loading");
    setPreviewError(null);
    getUserPreview(userId)
      .then((result) => {
        if (!active) return;
        setPreview(result);
        setPreviewState("ready");
      })
      .catch(async (cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.isUnauthenticated) {
          await handleSessionLost();
          return;
        }
        setPreviewError(
          cause instanceof ApiError
            ? cause.message
            : "Could not compute this person's preview.",
        );
        setPreviewState("error");
      });
    return () => {
      active = false;
    };
  }, [activeTab, userId, previewToken, handleSessionLost]);

  const departmentOptions = useMemo<FlatDepartment[]>(() => {
    const known = new Set(departments.map((department) => department.id));
    const extras: FlatDepartment[] = [];
    if (profile) {
      for (const membership of profile.departments) {
        if (!known.has(membership.id)) {
          extras.push({
            id: membership.id,
            name: membership.name,
            depth: 0,
            active: false,
          });
        }
      }
    }
    return extras.length > 0 ? [...departments, ...extras] : departments;
  }, [departments, profile]);

  const catalogByKey = useMemo(() => {
    const map = new Map<string, CapabilityRead>();
    for (const item of roles.catalog) map.set(item.key, item);
    return map;
  }, [roles.catalog]);

  const capabilityGroups = useMemo(() => {
    const map = new Map<string, CapabilityRead[]>();
    for (const item of roles.catalog) {
      // Administration capabilities stay owner-only; controls edit the five
      // operational areas (plan §10.2).
      if (item.group === "Administration") continue;
      const list = map.get(item.group);
      if (list) list.push(item);
      else map.set(item.group, [item]);
    }
    return [...map.entries()].map(([name, items]) => ({ name, items }));
  }, [roles.catalog]);

  const updateDraft = useCallback((updater: (current: Draft) => Draft) => {
    setDraft((current) => (current ? updater(current) : current));
  }, []);

  async function handleSave() {
    if (!draft || !profile) return;
    const payload = buildPayload(draft, roles);
    if (payload.error || !payload.input) {
      setSaveError(payload.error ?? "Check the form and try again.");
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      const saved = await updateAgentProfile(profile.user_id, payload.input);
      const nextDraft = initialDraft(saved, departmentOptions);
      setProfile(saved);
      setDraft(nextDraft);
      setBaseline(canonicalDraft(nextDraft));
      setPreview(null);
      setPreviewState("loading");
      setPreviewToken((token) => token + 1);
      toast.success("Profile saved");
      onSaved(saved);
      if (currentUser?.id === saved.user_id) {
        await refresh();
      }
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        await handleSessionLost();
        return;
      }
      setSaveError(
        cause instanceof ApiError
          ? cause.message
          : "Could not save the profile. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  const currentKey = draft ? canonicalDraft(draft) : null;
  const dirty =
    currentKey !== null && baseline !== null && currentKey !== baseline;

  const inherited = draft
    ? roleCapabilities(draft.role, roles)
    : new Set<string>();

  const isSelf = currentUser?.id === profile?.user_id;
  const activeOwners = users.filter(
    (person) => person.role === "owner" && person.active,
  ).length;
  const isLastOwner =
    profile?.role === "owner" && profile.active && activeOwners <= 1;
  const roleLocked = isSelf || isLastOwner;

  const isOwnerDraft = draft?.role === "owner";
  const isRequesterDraft = draft?.role === "requester";
  const allDepartmentsLocked = isOwnerDraft || isRequesterDraft;
  const allDepartmentsValue = isOwnerDraft
    ? true
    : isRequesterDraft
      ? false
      : (draft?.all_departments ?? false);
  const knowledgeLocked = isOwnerDraft || isRequesterDraft;
  const knowledgeMode = isOwnerDraft
    ? "all"
    : isRequesterDraft
      ? "departments"
      : (draft?.knowledge_mode ?? "departments");
  const restrictedOverride = draft?.overrides["kb:read_restricted"];
  const restrictedAllowed =
    restrictedOverride === "grant" ||
    (restrictedOverride !== "deny" && inherited.has("kb:read_restricted"));

  const selectedKnowledgeNames = useMemo(() => {
    if (!draft) return [];
    return draft.knowledge_department_ids.map(
      (id) =>
        departmentOptions.find((department) => department.id === id)?.name ??
        profile?.departments.find((department) => department.id === id)?.name ??
        "Unknown department",
    );
  }, [draft, departmentOptions, profile]);

  if (!draft || !profile) {
    return (
      <Sheet
        open
        onOpenChange={(next) => {
          if (!next) onClose();
        }}
      >
        <SheetContent className="w-full gap-0 p-0 sm:max-w-2xl">
          <SheetHeader className="border-b px-6 py-5 pr-12">
            <SheetTitle>Person</SheetTitle>
            <SheetDescription>
              {loadState === "error"
                ? "Profile could not be loaded"
                : "Loading profile"}
            </SheetDescription>
          </SheetHeader>
          {loadState === "error" ? (
            <div className="px-6 py-4">
              <ErrorAlert
                description={loadError ?? "Could not load this person's profile."}
                onRetry={() => setReloadToken((token) => token + 1)}
              />
            </div>
          ) : (
            <div
              aria-busy="true"
              className="flex flex-col gap-4 px-6 py-4"
            >
              <span role="status" className="sr-only">
                Loading profile
              </span>
              <Skeleton className="h-11 w-full" />
              {Array.from({ length: 5 }, (_, index) => (
                <Skeleton key={index} className="h-12 w-full" />
              ))}
            </div>
          )}
        </SheetContent>
      </Sheet>
    );
  }

  return (
    <Sheet
      open
      onOpenChange={(next) => {
        if (!next && !saving) onClose();
      }}
    >
      <SheetContent className="w-full gap-0 p-0 sm:max-w-2xl">
        <SheetHeader className="border-b px-6 py-5 pr-12">
          <SheetTitle className="text-xl">
            {profile.name || profile.email}
          </SheetTitle>
          <SheetDescription>
            {profile.email} · {ROLE_LABELS[profile.role]}
            {profile.active ? "" : " · Inactive"}
          </SheetDescription>
        </SheetHeader>

        <Tabs
          value={activeTab}
          onValueChange={setActiveTab}
          className="flex min-h-0 flex-1 flex-col gap-0"
        >
          <div className="border-b px-6 py-2">
            <TabsList className="grid h-auto w-full grid-cols-4 group-data-[orientation=horizontal]/tabs:h-auto">
              <TabsTrigger value="profile" className="h-11">
                Profile
              </TabsTrigger>
              <TabsTrigger value="knowledge" className="h-11">
                Knowledge
              </TabsTrigger>
              <TabsTrigger value="controls" className="h-11">
                Controls
              </TabsTrigger>
              <TabsTrigger value="preview" className="h-11">
                Preview
              </TabsTrigger>
            </TabsList>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
            <TabsContent value="profile" className="flex flex-col gap-5">
              <div className="flex flex-col gap-2">
                <SelectField
                  id="profile-role"
                  label="Role"
                  options={ROLE_OPTIONS}
                  value={draft.role}
                  onValueChange={(value) =>
                    updateDraft((current) =>
                      applyRole(current, value as UserRole),
                    )
                  }
                  disabled={roleLocked || saving}
                  triggerClassName="h-11"
                />
                {roleLocked && (
                  <p className="text-xs text-muted-foreground">
                    {isSelf
                      ? "You cannot change your own role."
                      : "The last active owner cannot be demoted. Make another person an owner first."}
                  </p>
                )}
              </div>

              <label
                htmlFor="profile-all-departments"
                className={cn(
                  "flex min-h-11 items-start justify-between gap-4 rounded-lg border p-4",
                  allDepartmentsLocked ? "cursor-not-allowed" : "cursor-pointer",
                )}
              >
                <span className="flex flex-col gap-1">
                  <span className="text-sm font-medium">All departments</span>
                  <span className="text-xs text-muted-foreground">
                    See tickets from every department. When off, this person sees
                    only assigned departments.
                    {isOwnerDraft
                      ? " Owners are always org-wide."
                      : isRequesterDraft
                        ? " Requesters never have a department scope."
                        : ""}
                  </span>
                </span>
                <Switch
                  id="profile-all-departments"
                  checked={allDepartmentsValue}
                  disabled={allDepartmentsLocked || saving}
                  onCheckedChange={(checked) =>
                    updateDraft((current) => ({
                      ...current,
                      all_departments: checked,
                    }))
                  }
                  className="mt-1"
                />
              </label>

              <div className="flex flex-col gap-2">
                <div className="flex flex-col gap-1">
                  <span className="text-sm font-medium">Departments</span>
                  <span className="text-xs text-muted-foreground">
                    Assign this person to departments and mark leads. Leads can
                    manage department members.
                  </span>
                </div>
                {departmentOptions.length === 0 ? (
                  <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
                    No departments exist yet. An agent with no department
                    assignment stays org-wide.
                  </p>
                ) : (
                  <div className="flex flex-col divide-y rounded-lg border">
                    {departmentOptions.map((department) => {
                      const choice = draft.departments[department.id] ?? {
                        selected: false,
                        is_lead: false,
                      };
                      const checkboxId = `profile-dept-${department.id}`;
                      const leadId = `profile-dept-lead-${department.id}`;
                      return (
                        <div
                          key={department.id}
                          className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-1 pr-3"
                          style={{
                            paddingLeft: `${12 + department.depth * 16}px`,
                          }}
                        >
                          <label
                            htmlFor={checkboxId}
                            className="flex min-h-11 flex-1 cursor-pointer items-center gap-3"
                          >
                            <Checkbox
                              id={checkboxId}
                              checked={choice.selected}
                              disabled={saving}
                              onCheckedChange={(checked) => {
                                const selected = checked === true;
                                updateDraft((current) => {
                                  const existing = current.departments[
                                    department.id
                                  ] ?? { selected: false, is_lead: false };
                                  return {
                                    ...current,
                                    departments: {
                                      ...current.departments,
                                      [department.id]: {
                                        selected,
                                        is_lead: selected
                                          ? existing.is_lead
                                          : false,
                                      },
                                    },
                                  };
                                });
                              }}
                            />
                            <span className="text-sm">
                              {department.name}
                              {!department.active ? " (archived)" : ""}
                            </span>
                          </label>
                          <label
                            htmlFor={leadId}
                            className={cn(
                              "flex min-h-11 items-center gap-2 text-sm",
                              choice.selected
                                ? "cursor-pointer"
                                : "cursor-not-allowed text-muted-foreground",
                            )}
                          >
                            <Checkbox
                              id={leadId}
                              checked={choice.is_lead}
                              disabled={!choice.selected || saving}
                              onCheckedChange={(checked) =>
                                updateDraft((current) => {
                                  const existing = current.departments[
                                    department.id
                                  ] ?? { selected: true, is_lead: false };
                                  return {
                                    ...current,
                                    departments: {
                                      ...current.departments,
                                      [department.id]: {
                                        selected: true,
                                        is_lead: checked === true,
                                      },
                                    },
                                  };
                                })
                              }
                            />
                            <span>Lead</span>
                          </label>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </TabsContent>

            <TabsContent value="knowledge" className="flex flex-col gap-5">
              <div className="flex flex-col gap-2">
                <span className="text-sm font-medium">Document scope</span>
                <RadioGroup
                  value={knowledgeMode}
                  onValueChange={(value) =>
                    updateDraft((current) => ({
                      ...current,
                      knowledge_mode: value as "all" | "departments",
                    }))
                  }
                  disabled={knowledgeLocked || saving}
                  className="gap-0 divide-y rounded-lg border"
                >
                  <label
                    htmlFor="knowledge-mode-all"
                    className={cn(
                      "flex min-h-11 items-center gap-3 px-3 py-2",
                      knowledgeLocked ? "cursor-not-allowed" : "cursor-pointer",
                    )}
                  >
                    <RadioGroupItem
                      id="knowledge-mode-all"
                      value="all"
                      disabled={knowledgeLocked || saving}
                    />
                    <span className="flex flex-col">
                      <span className="text-sm font-medium">All documents</span>
                      <span className="text-xs text-muted-foreground">
                        Retrieve from every department&apos;s knowledge.
                      </span>
                    </span>
                  </label>
                  <label
                    htmlFor="knowledge-mode-departments"
                    className={cn(
                      "flex min-h-11 items-center gap-3 px-3 py-2",
                      knowledgeLocked ? "cursor-not-allowed" : "cursor-pointer",
                    )}
                  >
                    <RadioGroupItem
                      id="knowledge-mode-departments"
                      value="departments"
                      disabled={knowledgeLocked || saving}
                    />
                    <span className="flex flex-col">
                      <span className="text-sm font-medium">
                        Selected departments
                      </span>
                      <span className="text-xs text-muted-foreground">
                        Retrieve only from the departments chosen below, plus
                        org-wide documents.
                      </span>
                    </span>
                  </label>
                </RadioGroup>
                {isOwnerDraft && (
                  <p className="text-xs text-muted-foreground">
                    Owners always read every document.
                  </p>
                )}
                {isRequesterDraft && (
                  <p className="text-xs text-muted-foreground">
                    Requesters cannot read the knowledge base.
                  </p>
                )}
              </div>

              {knowledgeMode === "departments" && !knowledgeLocked && (
                <div className="flex flex-col gap-2">
                  <span className="text-sm font-medium">
                    Departments whose documents this person can read
                  </span>
                  {departmentOptions.length === 0 ? (
                    <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
                      No departments exist yet.
                    </p>
                  ) : (
                    <div className="flex flex-col divide-y rounded-lg border">
                      {departmentOptions.map((department) => {
                        const checked = draft.knowledge_department_ids.includes(
                          department.id,
                        );
                        const checkboxId = `knowledge-dept-${department.id}`;
                        return (
                          <label
                            key={department.id}
                            htmlFor={checkboxId}
                            className="flex min-h-11 cursor-pointer items-center gap-3 px-3"
                            style={{
                              paddingLeft: `${12 + department.depth * 16}px`,
                            }}
                          >
                            <Checkbox
                              id={checkboxId}
                              checked={checked}
                              disabled={saving}
                              onCheckedChange={(value) =>
                                updateDraft((current) => {
                                  const ids = new Set(
                                    current.knowledge_department_ids,
                                  );
                                  if (value === true) ids.add(department.id);
                                  else ids.delete(department.id);
                                  return {
                                    ...current,
                                    knowledge_department_ids: [...ids],
                                  };
                                })
                              }
                            />
                            <span className="text-sm">
                              {department.name}
                              {!department.active ? " (archived)" : ""}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                  {selectedKnowledgeNames.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {selectedKnowledgeNames.map((name, index) => (
                        <Badge
                          key={`${name}-${index}`}
                          variant="secondary"
                        >
                          {name}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <label
                htmlFor="knowledge-restricted"
                className={cn(
                  "flex min-h-11 items-start justify-between gap-4 rounded-lg border p-4",
                  isRequesterDraft ? "cursor-not-allowed" : "cursor-pointer",
                )}
              >
                <span className="flex flex-col gap-1">
                  <span className="text-sm font-medium">
                    Can read restricted
                  </span>
                  <span className="text-xs text-muted-foreground">
                    Grants <span className="font-mono">kb:read_restricted</span>{" "}
                    as a per-person override
                    {inherited.has("kb:read_restricted")
                      ? " — this role already allows it."
                      : "."}
                  </span>
                </span>
                <Switch
                  id="knowledge-restricted"
                  checked={restrictedAllowed}
                  disabled={isRequesterDraft || saving}
                  onCheckedChange={(checked) => {
                    const roleHas = inherited.has("kb:read_restricted");
                    updateDraft((current) => {
                      const next = { ...current.overrides };
                      if (roleHas) {
                        if (checked) delete next["kb:read_restricted"];
                        else next["kb:read_restricted"] = "deny";
                      } else if (checked) {
                        next["kb:read_restricted"] = "grant";
                      } else {
                        delete next["kb:read_restricted"];
                      }
                      return { ...current, overrides: next };
                    });
                  }}
                  className="mt-1"
                />
              </label>

              <div className="flex items-start gap-2 rounded-lg border bg-muted/30 p-3 text-xs text-muted-foreground">
                <InfoIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                <p>
                  Assigning a department gives ticket visibility only. Knowledge
                  access is limited to the documents selected here and is never
                  widened by department assignment.
                </p>
              </div>
            </TabsContent>

            <TabsContent value="controls" className="flex flex-col gap-6">
              {isRequesterDraft ? (
                <div className="flex items-start gap-2 rounded-lg border bg-muted/30 p-3 text-sm text-muted-foreground">
                  <InfoIcon
                    aria-hidden="true"
                    className="mt-0.5 size-4 shrink-0"
                  />
                  <p>
                    Requesters use the fixed requester preset. Per-person
                    overrides do not apply.
                  </p>
                </div>
              ) : (
                <div className="flex flex-col gap-5">
                  <p className="text-xs text-muted-foreground">
                    Deny always wins over the role preset and any allow. Leave a
                    capability on Inherit to follow the role.
                  </p>
                  {capabilityGroups.map((group) => (
                    <section
                      key={group.name}
                      className="flex flex-col gap-2"
                    >
                      <h3 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                        {group.name}
                      </h3>
                      <div className="flex flex-col gap-2">
                        {group.items.map((item) => {
                          const currentValue: OverrideChoice =
                            draft.overrides[item.key] ?? "inherit";
                          return (
                            <CapabilityToggle
                              key={item.key}
                              capability={item}
                              inherited={inherited.has(item.key)}
                              value={currentValue}
                              disabled={saving}
                              onChange={(next) =>
                                updateDraft((current) => {
                                  const overrides = { ...current.overrides };
                                  if (next === "inherit") {
                                    delete overrides[item.key];
                                  } else {
                                    overrides[item.key] = next;
                                  }
                                  return { ...current, overrides };
                                })
                              }
                            />
                          );
                        })}
                      </div>
                    </section>
                  ))}
                </div>
              )}

              <section className="flex flex-col gap-3 border-t pt-5">
                <div className="flex flex-col gap-1">
                  <h3 className="text-sm font-semibold">Guards</h3>
                  <p className="text-xs text-muted-foreground">
                    Guard, not a permission — these thresholds shape agent
                    behaviour without granting capabilities.
                  </p>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <TextField
                    id="profile-threshold"
                    label="Acceptance threshold"
                    type="number"
                    min={0}
                    max={1}
                    step={0.01}
                    className="h-11"
                    value={draft.suggestion_accept_threshold}
                    disabled={saving}
                    onChange={(event) =>
                      updateDraft((current) => ({
                        ...current,
                        suggestion_accept_threshold: event.target.value,
                      }))
                    }
                    description="Below this groundedness score the agent is asked to confirm before accepting."
                  />
                  <TextField
                    id="profile-max-daily"
                    label="Daily suggestion limit"
                    type="number"
                    min={1}
                    max={100000}
                    step={1}
                    className="h-11"
                    placeholder="No limit"
                    value={draft.max_daily_suggestions}
                    disabled={saving}
                    onChange={(event) =>
                      updateDraft((current) => ({
                        ...current,
                        max_daily_suggestions: event.target.value,
                      }))
                    }
                    description="Maximum AI suggestions per UTC day. Leave blank for no limit."
                  />
                </div>
                <TextareaField
                  id="profile-notes"
                  label="Notes"
                  optional
                  rows={3}
                  maxLength={2000}
                  value={draft.notes}
                  disabled={saving}
                  onChange={(event) =>
                    updateDraft((current) => ({
                      ...current,
                      notes: event.target.value,
                    }))
                  }
                  description="Visible to owners only."
                />
              </section>
            </TabsContent>

            <TabsContent value="preview" className="flex flex-col gap-4">
              {previewState === "error" ? (
                <ErrorAlert
                  description={
                    previewError ?? "Could not compute this person's preview."
                  }
                  onRetry={() => setPreviewToken((token) => token + 1)}
                />
              ) : previewState === "loading" || preview === null ? (
                <div className="flex flex-col gap-4" aria-busy="true">
                  <span role="status" className="sr-only">
                    Loading preview
                  </span>
                  <Skeleton className="h-24 w-full" />
                  <Skeleton className="h-4 w-40" />
                  <div className="flex flex-wrap gap-2">
                    {Array.from({ length: 8 }, (_, index) => (
                      <Skeleton key={index} className="h-6 w-24 rounded-full" />
                    ))}
                  </div>
                </div>
              ) : (
                <>
                  <div className="flex flex-col gap-1.5 rounded-lg border p-4">
                    <p className="text-2xl font-semibold tracking-tight tabular-nums">
                      Can see {preview.tickets_visible}{" "}
                      {preview.tickets_visible === 1 ? "ticket" : "tickets"} and{" "}
                      {preview.documents_visible}{" "}
                      {preview.documents_visible === 1
                        ? "document"
                        : "documents"}
                    </p>
                    <p className="text-sm text-muted-foreground">
                      {describeScope(profile, departmentOptions)}
                    </p>
                  </div>
                  {dirty && (
                    <p className="text-xs text-muted-foreground">
                      Preview uses saved settings. Save changes to update these
                      numbers.
                    </p>
                  )}
                  <div className="flex flex-col gap-2">
                    <h3 className="text-sm font-semibold">
                      Effective capabilities
                    </h3>
                    {preview.capabilities.length === 0 ? (
                      <p className="text-sm text-muted-foreground">
                        No capabilities granted.
                      </p>
                    ) : (
                      <div className="flex flex-wrap gap-1.5">
                        {preview.capabilities.map((capability) => (
                          <Badge
                            key={capability}
                            variant="secondary"
                            title={capability}
                          >
                            {catalogByKey.get(capability)?.label ?? capability}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}
            </TabsContent>
          </div>

          {saveError && (
            <div className="border-t px-6 py-3">
              <ErrorAlert description={saveError} />
            </div>
          )}

          <SheetFooter className="flex-row justify-end gap-2 border-t bg-background px-6 py-4">
            <Button
              type="button"
              variant="outline"
              className="h-11"
              onClick={onClose}
              disabled={saving}
            >
              Cancel
            </Button>
            <Button
              type="button"
              className="h-11"
              onClick={() => void handleSave()}
              disabled={!dirty || saving}
            >
              {saving && <Spinner data-icon="inline-start" />}
              {saving ? "Saving…" : "Save changes"}
            </Button>
          </SheetFooter>
        </Tabs>
      </SheetContent>
    </Sheet>
  );
}
