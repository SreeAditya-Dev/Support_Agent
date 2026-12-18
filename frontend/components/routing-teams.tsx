"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  MoreHorizontalIcon,
  PencilIcon,
  PlusIcon,
  TagsIcon,
  TriangleAlertIcon,
  XIcon,
  ArchiveIcon,
  ArchiveRestoreIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  createTeam,
  listAdminDepartments,
  listAdminTeams,
  updateTeam,
  type DepartmentNode,
  type Team,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextareaField, TextField } from "@/components/form-fields";
import { flattenDepartments } from "@/components/profile-sheet";
import { StatusDot } from "@/components/status-dot";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { Field, FieldDescription, FieldError, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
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

type LoadState = "loading" | "ready" | "error";

type DepartmentOption = { value: string; label: string };

function departmentOptions(
  departments: DepartmentNode[],
  includeId?: string,
): DepartmentOption[] {
  return flattenDepartments(departments)
    .filter((entry) => entry.active || entry.id === includeId)
    .map((entry) => ({
      value: entry.id,
      label: `${"  ".repeat(entry.depth)}${entry.depth > 0 ? "↳ " : ""}${entry.name}${entry.active ? "" : " (archived)"}`,
    }));
}

function TeamSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2">
      <span role="status" className="sr-only">
        Loading teams
      </span>
      {Array.from({ length: 4 }, (_, index) => (
        <div
          key={index}
          className="flex items-center gap-4 rounded-lg border p-3"
          aria-hidden="true"
        >
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-36 max-w-full" />
            <Skeleton className="h-3 w-64 max-w-full" />
          </div>
          <Skeleton className="hidden h-6 w-24 rounded-full md:block" />
          <Skeleton className="hidden h-4 w-16 sm:block" />
          <Skeleton className="h-8 w-8" />
        </div>
      ))}
    </div>
  );
}

function TeamDialog({
  open,
  onOpenChange,
  team,
  departments,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  team: Team | null;
  departments: DepartmentNode[];
  onSaved: () => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [keywords, setKeywords] = useState<string[]>([]);
  const [keywordInput, setKeywordInput] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [active, setActive] = useState(true);
  const [nameError, setNameError] = useState<string | null>(null);
  const [departmentError, setDepartmentError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(team?.name ?? "");
    setDescription(team?.description ?? "");
    setKeywords(team?.keywords ?? []);
    setKeywordInput("");
    setDepartmentId(team?.department_id ?? "");
    setActive(team?.active ?? true);
    setNameError(null);
    setDepartmentError(null);
    setFormError(null);
    setSubmitting(false);
  }, [open, team]);

  const options = useMemo(
    () => departmentOptions(departments, team?.department_id ?? undefined),
    [departments, team],
  );

  function addKeywords(raw: string) {
    const parts = raw
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    if (parts.length === 0) return;
    setKeywords((current) => {
      const seen = new Set(current.map((word) => word.toLowerCase()));
      const next = [...current];
      for (const part of parts) {
        const key = part.toLowerCase();
        if (!seen.has(key)) {
          seen.add(key);
          next.push(part);
        }
      }
      return next;
    });
    setKeywordInput("");
  }

  function removeKeyword(word: string) {
    setKeywords((current) => current.filter((entry) => entry !== word));
  }

  function handleOpenChange(next: boolean) {
    if (submitting) return;
    onOpenChange(next);
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const trimmedName = name.trim();
    if (!trimmedName) {
      setNameError("Enter a team name.");
      return;
    }
    // Include a pending keyword the owner typed but did not commit.
    const pending = keywordInput.trim();
    let finalKeywords = keywords;
    if (pending) {
      const seen = new Set(keywords.map((word) => word.toLowerCase()));
      finalKeywords = [...keywords];
      for (const part of pending.split(",")) {
        const trimmed = part.trim();
        if (trimmed && !seen.has(trimmed.toLowerCase())) {
          seen.add(trimmed.toLowerCase());
          finalKeywords.push(trimmed);
        }
      }
    }
    setNameError(null);
    setDepartmentError(null);
    setFormError(null);
    setSubmitting(true);
    try {
      const payload = {
        name: trimmedName,
        description: description.trim(),
        keywords: finalKeywords,
        active,
        department_id: departmentId || null,
      };
      if (team) {
        await updateTeam(team.id, payload);
        toast.success("Team updated");
      } else {
        await createTeam(payload);
        toast.success("Team created");
      }
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) {
        setNameError(cause.message);
      } else if (
        cause instanceof ApiError &&
        cause.message.toLowerCase().includes("unknown department")
      ) {
        setDepartmentError("Choose an existing department.");
      } else {
        setFormError(
          cause instanceof ApiError
            ? cause.message
            : "Could not save this team. Try again.",
        );
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{team ? "Edit team" : "Add team"}</DialogTitle>
          <DialogDescription>
            Team names, descriptions, and keywords are part of the Decision
            model&apos;s routing prompt. Describe what belongs in the team.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5">
            <TextField
              id="team-name"
              label="Name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={120}
              autoFocus
              disabled={submitting}
              className="h-11"
              aria-invalid={nameError !== null}
            />
            {nameError && <FieldError>{nameError}</FieldError>}
          </div>

          <TextareaField
            id="team-description"
            label="Description"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            maxLength={1000}
            rows={4}
            disabled={submitting}
            description="Shown to the Decision model. Explain the kinds of tickets this team resolves."
          />

          <SelectField
            id="team-department"
            label="Department"
            options={options}
            value={departmentId}
            onValueChange={(value) => {
              setDepartmentId(value);
              setDepartmentError(null);
            }}
            emptyValue=""
            unsetLabel="No department"
            disabled={submitting}
            triggerClassName="h-11"
          />
          {departmentError && <FieldError>{departmentError}</FieldError>}

          <Field>
            <FieldLabel htmlFor="team-keyword-input">Keywords</FieldLabel>
            {keywords.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {keywords.map((word) => (
                  <Badge key={word} variant="secondary" className="gap-1 pr-1">
                    {word}
                    <button
                      type="button"
                      onClick={() => removeKeyword(word)}
                      aria-label={`Remove keyword ${word}`}
                      disabled={submitting}
                      className="inline-flex size-5 items-center justify-center rounded-full transition-colors hover:bg-background/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                    >
                      <XIcon aria-hidden="true" className="size-3" />
                    </button>
                  </Badge>
                ))}
              </div>
            )}
            <div className="flex items-center gap-2">
              <Input
                id="team-keyword-input"
                value={keywordInput}
                onChange={(event) => setKeywordInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === ",") {
                    event.preventDefault();
                    addKeywords(keywordInput);
                  }
                }}
                placeholder="Add a keyword and press Enter"
                disabled={submitting}
                className="h-11"
              />
              <Button
                type="button"
                variant="outline"
                className="h-11"
                onClick={() => addKeywords(keywordInput)}
                disabled={submitting || !keywordInput.trim()}
              >
                Add
              </Button>
            </div>
            <FieldDescription>
              Words or short phrases that strongly indicate this team. Press
              Enter after each one.
            </FieldDescription>
          </Field>

          <div className="flex min-h-11 items-center gap-3">
            <Switch
              id="team-active"
              checked={active}
              onCheckedChange={setActive}
              disabled={submitting}
            />
            <label htmlFor="team-active" className="text-sm font-medium">
              Active for routing
            </label>
          </div>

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
              {team ? "Save changes" : "Add team"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function TeamRowActions({
  team,
  onEdit,
  onToggleActive,
}: {
  team: Team;
  onEdit: () => void;
  onToggleActive: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label={`Actions for ${team.name}`}
          className="h-11 w-11"
        >
          <MoreHorizontalIcon aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-52 p-1">
        <div role="menu" aria-label={`Actions for ${team.name}`}>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onEdit();
            }}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <PencilIcon aria-hidden="true" className="size-4" />
            Edit
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onToggleActive();
            }}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            {team.active ? (
              <ArchiveIcon aria-hidden="true" className="size-4" />
            ) : (
              <ArchiveRestoreIcon aria-hidden="true" className="size-4" />
            )}
            {team.active ? "Archive" : "Restore"}
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function RoutingTeams() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [teams, setTeams] = useState<Team[]>([]);
  const [departments, setDepartments] = useState<DepartmentNode[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingTeam, setEditingTeam] = useState<Team | null>(null);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);
    Promise.all([listAdminTeams(true), listAdminDepartments()])
      .then(([teamRows, departmentTree]) => {
        if (!active) return;
        setTeams(teamRows);
        setDepartments(departmentTree);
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
            : "Could not load routing teams. Try refreshing.",
        );
        setState("error");
      });
    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const departmentNames = useMemo(() => {
    const map = new Map<string, string>();
    for (const entry of flattenDepartments(departments)) {
      map.set(entry.id, entry.name);
    }
    return map;
  }, [departments]);

  const ready = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  function openCreate() {
    setEditingTeam(null);
    setDialogOpen(true);
  }

  function openEdit(team: Team) {
    setEditingTeam(team);
    setDialogOpen(true);
  }

  async function handleToggleActive(team: Team) {
    try {
      await updateTeam(team.id, { active: !team.active });
      toast.success(team.active ? "Team archived" : "Team restored");
      ready();
    } catch (cause) {
      toast.error(
        cause instanceof ApiError
          ? cause.message
          : "Could not update this team. Try again.",
      );
    }
  }

  const activeCount = teams.filter((team) => team.active).length;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Routing
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            Teams
          </h2>
          <p className="text-sm text-muted-foreground">
            The Decision model routes each ticket to one of these teams and
            returns a probability per team.
          </p>
        </div>
        <Button type="button" className="h-11" onClick={openCreate}>
          <PlusIcon data-icon="inline-start" />
          Add team
        </Button>
      </div>

      <div
        role="note"
        className="flex items-start gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-sm"
      >
        <TriangleAlertIcon
          aria-hidden="true"
          className="mt-0.5 size-4 shrink-0 text-amber-700 dark:text-amber-300"
        />
        <div className="flex flex-col gap-1">
          <p className="font-medium">
            Changes affect routing accuracy; re-run the benchmark after editing
            descriptions.
          </p>
          <p className="text-muted-foreground">
            How routing uses this: the Decision model reads each team&apos;s
            name, description, and keywords together with the ticket text, then
            picks the best match. Clear, distinct descriptions matter more than
            long keyword lists.
          </p>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Routing taxonomy</CardTitle>
          <CardDescription>
            {state === "ready"
              ? `${teams.length} ${teams.length === 1 ? "team" : "teams"} (${activeCount} active)`
              : "The team list used by the Decision call."}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {state === "loading" && <TeamSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={loadError ?? "Could not load routing teams."}
              onRetry={() => setReloadToken((token) => token + 1)}
            />
          )}

          {state === "ready" && teams.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <TagsIcon />
                </EmptyMedia>
                <EmptyTitle>No teams yet</EmptyTitle>
                <EmptyDescription>
                  Add the first team so tickets have somewhere to route.
                </EmptyDescription>
              </EmptyHeader>
              <EmptyContent>
                <Button
                  type="button"
                  className="h-11"
                  onClick={openCreate}
                >
                  <PlusIcon data-icon="inline-start" />
                  Add team
                </Button>
              </EmptyContent>
            </Empty>
          )}

          {state === "ready" && teams.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Team</TableHead>
                  <TableHead>Department</TableHead>
                  <TableHead>Keywords</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="w-12">
                    <span className="sr-only">Actions</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {teams.map((team) => {
                  const departmentName = team.department_id
                    ? (departmentNames.get(team.department_id) ?? "Unknown")
                    : null;
                  const visibleKeywords = team.keywords.slice(0, 3);
                  const restKeywords = team.keywords.length - visibleKeywords.length;
                  return (
                    <TableRow
                      key={team.id}
                      className={cn(!team.active && "text-muted-foreground")}
                    >
                      <TableCell className="min-w-56 py-3 whitespace-normal">
                        <div className="flex flex-col gap-0.5">
                          <span className="text-sm font-medium">
                            {team.name}
                          </span>
                          {team.description && (
                            <span className="line-clamp-2 text-xs text-muted-foreground">
                              {team.description}
                            </span>
                          )}
                        </div>
                      </TableCell>
                      <TableCell className="text-sm whitespace-normal">
                        {departmentName ?? (
                          <span className="text-muted-foreground">
                            No department
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="max-w-64 whitespace-normal">
                        {team.keywords.length === 0 ? (
                          <span className="text-sm text-muted-foreground">
                            —
                          </span>
                        ) : (
                          <div className="flex flex-wrap items-center gap-1">
                            {visibleKeywords.map((word) => (
                              <Badge key={word} variant="outline">
                                {word}
                              </Badge>
                            ))}
                            {restKeywords > 0 && (
                              <Badge
                                variant="secondary"
                                title={team.keywords.slice(3).join(", ")}
                              >
                                +{restKeywords}
                              </Badge>
                            )}
                          </div>
                        )}
                      </TableCell>
                      <TableCell>
                        <StatusDot
                          tone={team.active ? "success" : "muted"}
                          label={team.active ? "Active" : "Archived"}
                        />
                      </TableCell>
                      <TableCell className="text-right">
                        <TeamRowActions
                          team={team}
                          onEdit={() => openEdit(team)}
                          onToggleActive={() => void handleToggleActive(team)}
                        />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <TeamDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        team={editingTeam}
        departments={departments}
        onSaved={ready}
      />
    </div>
  );
}
