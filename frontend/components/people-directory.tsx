"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ChevronRightIcon, PlusIcon, UsersIcon } from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  createAdminUser,
  getRoles,
  listAdminDepartments,
  listAdminUsers,
  type AdminUser,
  type AgentProfile,
  type RolesResponse,
  type UserRole,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextField } from "@/components/form-fields";
import {
  flattenDepartments,
  ProfileSheet,
  ROLE_LABELS,
  type FlatDepartment,
} from "@/components/profile-sheet";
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

type LoadState = "loading" | "ready" | "error";

const ROLE_OPTIONS = [
  { value: "owner", label: "Owner" },
  { value: "agent", label: "Agent" },
  { value: "requester", label: "Requester" },
] as const;

const ROLE_BADGE_VARIANT: Record<UserRole, "default" | "secondary" | "outline"> =
  {
    owner: "default",
    agent: "secondary",
    requester: "outline",
  };

function scopeLabel(user: AdminUser): string {
  if (user.role === "owner") return "All departments";
  if (user.role === "requester") return "Own tickets";
  if (user.profile.all_departments) return "All departments";
  const count = user.departments.length;
  if (count === 0) return "No departments";
  return `${count} ${count === 1 ? "department" : "departments"}`;
}

function DepartmentChips({
  departments,
}: {
  departments: AdminUser["departments"];
}) {
  if (departments.length === 0) {
    return <span className="text-muted-foreground">—</span>;
  }
  const visible = departments.slice(0, 2);
  const rest = departments.slice(2);
  return (
    <div className="flex flex-wrap items-center gap-1">
      {visible.map((department) => (
        <Badge key={department.id} variant="outline">
          {department.name}
          {department.is_lead ? " · Lead" : ""}
        </Badge>
      ))}
      {rest.length > 0 && (
        <Badge
          variant="secondary"
          title={rest.map((department) => department.name).join(", ")}
        >
          +{rest.length}
        </Badge>
      )}
    </div>
  );
}

function PeopleTableSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2">
      <span role="status" className="sr-only">
        Loading people
      </span>
      {Array.from({ length: 5 }, (_, index) => (
        <div
          key={index}
          className="flex items-center gap-4 rounded-lg border p-3"
          aria-hidden="true"
        >
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-40 max-w-full" />
            <Skeleton className="h-3 w-56 max-w-full" />
          </div>
          <Skeleton className="hidden h-6 w-16 rounded-full sm:block" />
          <Skeleton className="hidden h-6 w-24 rounded-full md:block" />
          <Skeleton className="hidden h-4 w-24 md:block" />
          <Skeleton className="h-4 w-16" />
        </div>
      ))}
    </div>
  );
}

function AddPersonDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (user: AdminUser) => void;
}) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<UserRole>("requester");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function reset() {
    setName("");
    setEmail("");
    setPassword("");
    setRole("requester");
    setError(null);
  }

  function handleOpenChange(next: boolean) {
    if (submitting) return;
    if (!next) reset();
    onOpenChange(next);
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setError("Enter a valid email address.");
      return;
    }
    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await createAdminUser({
        email: trimmedEmail,
        password,
        name: name.trim(),
        role,
      });
      reset();
      toast.success("Person added");
      onCreated(created);
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not add this person. Try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add person</DialogTitle>
          <DialogDescription>
            Create an account in this organization. You can refine their scope
            and permissions after they appear in People.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="flex flex-col gap-4"
        >
          <TextField
            id="add-person-name"
            label="Name"
            optional
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={120}
            autoComplete="name"
            disabled={submitting}
            className="h-11"
          />
          <TextField
            id="add-person-email"
            label="Email"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            autoComplete="off"
            disabled={submitting}
            className="h-11"
          />
          <TextField
            id="add-person-password"
            label="Temporary password"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            minLength={8}
            maxLength={128}
            description="At least 8 characters. Share it with the person directly."
            disabled={submitting}
            className="h-11"
          />
          <SelectField
            id="add-person-role"
            label="Role"
            options={ROLE_OPTIONS}
            value={role}
            onValueChange={(value) => setRole(value as UserRole)}
            disabled={submitting}
            triggerClassName="h-11"
          />
          {error && <ErrorAlert description={error} />}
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
              {submitting ? "Adding…" : "Add person"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/**
 * People directory (plan §10.2): a table of everyone in the org that opens the
 * merged profile sheet. The admin layout already guards `/admin` with
 * `admin:org`; the API re-checks every request.
 */
export function PeopleDirectory() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [users, setUsers] = useState<AdminUser[]>([]);
  const [departments, setDepartments] = useState<FlatDepartment[]>([]);
  const [roles, setRoles] = useState<RolesResponse | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);

    Promise.all([listAdminUsers(), listAdminDepartments(), getRoles()])
      .then(([userResponse, departmentTree, rolesResponse]) => {
        if (!active) return;
        setUsers(userResponse.items);
        setDepartments(flattenDepartments(departmentTree));
        setRoles(rolesResponse);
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
            : "Could not load people. Try refreshing.",
        );
        setState("error");
      });

    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const handleCreated = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  const handleSaved = useCallback((saved: AgentProfile) => {
    setUsers((current) =>
      current.map((person) =>
        person.id === saved.user_id
          ? {
              ...person,
              name: saved.name,
              role: saved.role,
              active: saved.active,
              departments: saved.departments,
              profile: {
                all_departments: saved.all_departments,
                knowledge_mode: saved.knowledge_mode,
                suggestion_accept_threshold:
                  saved.suggestion_accept_threshold,
                max_daily_suggestions: saved.max_daily_suggestions,
              },
            }
          : person,
      ),
    );
  }, []);

  const selectedUser =
    selectedUserId === null
      ? null
      : (users.find((person) => person.id === selectedUserId) ?? null);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Access
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            People
          </h2>
          <p className="text-sm text-muted-foreground">
            Roles set the baseline. Open a person to adjust their department
            scope, knowledge access, and per-person overrides.
          </p>
        </div>
        <Button
          type="button"
          className="h-11"
          onClick={() => setAddOpen(true)}
        >
          <PlusIcon data-icon="inline-start" />
          Add person
        </Button>
      </div>

      <Card>
        <CardHeader>
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 flex-col gap-1">
              <CardTitle>Directory</CardTitle>
              <CardDescription>
                {state === "ready"
                  ? `${users.length} ${users.length === 1 ? "person" : "people"} in this organization`
                  : "Everyone in this organization and what they can reach."}
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {state === "loading" && <PeopleTableSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={loadError ?? "Could not load people."}
              onRetry={() => setReloadToken((token) => token + 1)}
            />
          )}

          {state === "ready" && users.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <UsersIcon />
                </EmptyMedia>
                <EmptyTitle>No people yet</EmptyTitle>
                <EmptyDescription>
                  Add the first person to this organization and they will appear
                  here.
                </EmptyDescription>
              </EmptyHeader>
              <EmptyContent>
                <Button
                  type="button"
                  className="h-11"
                  onClick={() => setAddOpen(true)}
                >
                  <PlusIcon data-icon="inline-start" />
                  Add person
                </Button>
              </EmptyContent>
            </Empty>
          )}

          {state === "ready" && users.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Name</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Departments</TableHead>
                  <TableHead>Scope</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="w-8">
                    <span className="sr-only">Open profile</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users.map((user) => (
                  <TableRow
                    key={user.id}
                    className="cursor-pointer"
                    onClick={() => setSelectedUserId(user.id)}
                  >
                    <TableCell className="min-w-48 py-3 whitespace-normal">
                      <button
                        type="button"
                        aria-haspopup="dialog"
                        onClick={(event) => {
                          event.stopPropagation();
                          setSelectedUserId(user.id);
                        }}
                        className="flex min-h-11 flex-col justify-center gap-0.5 rounded-md py-1 text-left transition-colors focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                      >
                        <span className="text-sm font-medium">
                          {user.name || user.email}
                        </span>
                        <span className="text-xs text-muted-foreground">
                          {user.email}
                        </span>
                      </button>
                    </TableCell>
                    <TableCell>
                      <Badge variant={ROLE_BADGE_VARIANT[user.role]}>
                        {ROLE_LABELS[user.role]}
                      </Badge>
                    </TableCell>
                    <TableCell className="max-w-64 whitespace-normal">
                      <DepartmentChips departments={user.departments} />
                    </TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {scopeLabel(user)}
                    </TableCell>
                    <TableCell>
                      <StatusDot
                        tone={user.active ? "success" : "muted"}
                        label={user.active ? "Active" : "Inactive"}
                      />
                    </TableCell>
                    <TableCell className="text-right">
                      <ChevronRightIcon
                        aria-hidden="true"
                        className="size-4 text-muted-foreground"
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <AddPersonDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        onCreated={handleCreated}
      />

      {selectedUser && roles && (
        <ProfileSheet
          key={selectedUser.id}
          userId={selectedUser.id}
          users={users}
          departments={departments}
          roles={roles}
          onClose={() => setSelectedUserId(null)}
          onSaved={handleSaved}
        />
      )}
    </div>
  );
}
