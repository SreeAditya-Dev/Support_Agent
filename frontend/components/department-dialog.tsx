"use client";

import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import {
  ApiError,
  createDepartment,
  deleteDepartment,
  updateDepartment,
  type DepartmentNode,
} from "@/lib/api";

import { ErrorAlert } from "@/components/error-alert";
import { SelectField, TextareaField, TextField } from "@/components/form-fields";
import { flattenDepartments } from "@/components/profile-sheet";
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
import { FieldError } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";

export const DEPARTMENT_COUNT_LABELS: Record<string, [string, string]> = {
  children: ["sub-department", "sub-departments"],
  teams: ["team", "teams"],
  tickets: ["ticket", "tickets"],
  documents: ["document", "documents"],
  members: ["member", "members"],
};

export type DepartmentCountsMap = Record<string, number>;

export function countEntries(
  counts: DepartmentCountsMap,
): Array<{ key: string; label: string; count: number }> {
  const order = ["children", "members", "teams", "tickets", "documents"];
  return order
    .map((key) => {
      const count = counts[key] ?? 0;
      const labels = DEPARTMENT_COUNT_LABELS[key] ?? [key, key];
      const label = count === 1 ? labels[0] : labels[1];
      return { key, label, count };
    })
    .filter((entry) => entry.count > 0);
}

/** Pulls the backend's structured 409 counts out of an ApiError when present. */
export function blockingCountsFromError(
  cause: unknown,
): { message: string; counts: DepartmentCountsMap } | null {
  if (!(cause instanceof ApiError) || cause.status !== 409) return null;
  const payload = cause.detail as { detail?: unknown } | null;
  const detail = payload?.detail;
  if (
    detail !== null &&
    typeof detail === "object" &&
    "counts" in detail &&
    typeof (detail as { counts?: unknown }).counts === "object"
  ) {
    const raw = (detail as { counts: unknown }).counts;
    const counts: DepartmentCountsMap = {};
    if (raw !== null && typeof raw === "object") {
      for (const [key, value] of Object.entries(raw)) {
        if (typeof value === "number") counts[key] = value;
      }
    }
    return { message: cause.message, counts };
  }
  return null;
}

function collectSubtreeIds(node: DepartmentNode): Set<string> {
  const ids = new Set<string>([node.id]);
  for (const child of node.children) {
    for (const id of collectSubtreeIds(child)) ids.add(id);
  }
  return ids;
}

function findDepartment(
  nodes: DepartmentNode[],
  id: string | null | undefined,
): DepartmentNode | null {
  if (!id) return null;
  for (const node of nodes) {
    if (node.id === id) return node;
    const found = findDepartment(node.children, id);
    if (found) return found;
  }
  return null;
}

export function DepartmentFormDialog({
  open,
  onOpenChange,
  mode,
  department,
  parentId,
  departments,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: "create" | "edit";
  department?: DepartmentNode | null;
  parentId?: string | null;
  departments: DepartmentNode[];
  onSaved: () => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selectedParent, setSelectedParent] = useState<string>("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [parentError, setParentError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (mode === "edit" && department) {
      setName(department.name);
      setDescription(department.description);
      setSelectedParent(department.parent_id ?? "");
    } else {
      setName("");
      setDescription("");
      setSelectedParent(parentId ?? "");
    }
    setNameError(null);
    setParentError(null);
    setFormError(null);
    setSubmitting(false);
  }, [open, mode, department, parentId]);

  const parentOptions = useMemo(() => {
    const excluded =
      mode === "edit" && department
        ? collectSubtreeIds(department)
        : new Set<string>();
    return flattenDepartments(departments)
      .filter((entry) => !excluded.has(entry.id))
      .filter((entry) => entry.active || entry.id === selectedParent)
      .map((entry) => ({
        value: entry.id,
        label: `${"  ".repeat(entry.depth)}${entry.depth > 0 ? "↳ " : ""}${entry.name}${entry.active ? "" : " (archived)"}`,
      }));
  }, [departments, mode, department, selectedParent]);

  const parentNode = findDepartment(departments, selectedParent);

  function handleOpenChange(next: boolean) {
    if (submitting) return;
    onOpenChange(next);
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    const trimmedName = name.trim();
    if (!trimmedName) {
      setNameError("Enter a department name.");
      return;
    }
    setNameError(null);
    setParentError(null);
    setFormError(null);
    setSubmitting(true);
    try {
      if (mode === "create") {
        await createDepartment({
          name: trimmedName,
          parent_id: selectedParent || null,
          description: description.trim(),
        });
        toast.success("Department created");
      } else if (department) {
        await updateDepartment(department.id, {
          name: trimmedName,
          parent_id: selectedParent || null,
          description: description.trim(),
        });
        toast.success("Department updated");
      }
      onSaved();
      onOpenChange(false);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) {
        setNameError(cause.message);
      } else if (cause instanceof ApiError && cause.status === 400) {
        const message = cause.message;
        if (message.includes("depth") || message.includes("limit")) {
          setParentError(
            `${message}. Departments can be at most 3 levels deep.`,
          );
        } else if (message.includes("descendant")) {
          setParentError("A department cannot be moved under its own descendant.");
        } else if (message.includes("own parent")) {
          setParentError("A department cannot be its own parent.");
        } else {
          setParentError(message);
        }
      } else {
        setFormError(
          cause instanceof ApiError
            ? cause.message
            : "Could not save this department. Try again.",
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
          <DialogTitle>
            {mode === "create"
              ? parentNode
                ? `Add sub-department to ${parentNode.name}`
                : "Create department"
              : "Edit department"}
          </DialogTitle>
          <DialogDescription>
            Departments scope who can see tickets and knowledge. Teams, people,
            and documents can be assigned to one department.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5">
            <TextField
              id="department-name"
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

          <SelectField
            id="department-parent"
            label="Parent department"
            options={parentOptions}
            value={selectedParent}
            onValueChange={(value) => {
              setSelectedParent(value);
              setParentError(null);
            }}
            emptyValue=""
            unsetLabel="No parent (top level)"
            disabled={submitting}
            triggerClassName="h-11"
          />
          {parentError && <FieldError>{parentError}</FieldError>}

          <TextareaField
            id="department-description"
            label="Description"
            optional
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            maxLength={500}
            rows={3}
            disabled={submitting}
          />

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
              {mode === "create" ? "Create department" : "Save changes"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ArchiveDepartmentDialog({
  open,
  onOpenChange,
  department,
  onArchived,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  department: DepartmentNode | null;
  onArchived: () => void;
}) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setSubmitting(false);
      setError(null);
    }
  }, [open, department?.id]);

  const counts = department ? countEntries(department.counts) : [];

  async function handleArchive() {
    if (!department || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await updateDepartment(department.id, { active: false });
      toast.success("Department archived");
      onArchived();
      onOpenChange(false);
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Could not archive this department. Try again.",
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
            Archive {department ? `"${department.name}"` : "department"}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Archived departments stay in the tree for history but are hidden
            from new assignments. You can restore this department at any time.
          </AlertDialogDescription>
        </AlertDialogHeader>

        {counts.length > 0 && (
          <div className="flex flex-col gap-2 rounded-lg border bg-muted/30 p-3 text-sm">
            <p className="text-xs font-medium text-muted-foreground">
              Still referenced by
            </p>
            <ul className="grid gap-1">
              {counts.map((entry) => (
                <li
                  key={entry.key}
                  className="flex items-center justify-between gap-3"
                >
                  <span>{entry.label}</span>
                  <span className="font-medium tabular-nums">
                    {entry.count}
                  </span>
                </li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">
              Existing references keep working. Move them to another department
              before archiving if they should stop being scoped here.
            </p>
          </div>
        )}

        {error && <ErrorAlert description={error} />}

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
            className="h-11"
            onClick={() => void handleArchive()}
            disabled={submitting}
          >
            {submitting && <Spinner data-icon="inline-start" />}
            Archive department
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function DeleteDepartmentDialog({
  open,
  onOpenChange,
  department,
  onDeleted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  department: DepartmentNode | null;
  onDeleted: () => void;
}) {
  const [confirmation, setConfirmation] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [counts, setCounts] = useState<DepartmentCountsMap>({});

  useEffect(() => {
    if (open) {
      setConfirmation("");
      setSubmitting(false);
      setError(null);
      setCounts({});
    }
  }, [open, department?.id]);

  const matches =
    department !== null && confirmation.trim() === department.name;

  async function handleDelete() {
    if (!department || !matches || submitting) return;
    setSubmitting(true);
    setError(null);
    setCounts({});
    try {
      await deleteDepartment(department.id);
      toast.success("Department deleted");
      onDeleted();
      onOpenChange(false);
    } catch (cause) {
      const blocked = blockingCountsFromError(cause);
      if (blocked) {
        setCounts(blocked.counts);
        setError(blocked.message);
      } else {
        setError(
          cause instanceof ApiError
            ? cause.message
            : "Could not delete this department. Try again.",
        );
      }
    } finally {
      setSubmitting(false);
    }
  }

  const blocking = countEntries(counts);

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Delete {department ? `"${department.name}"` : "department"}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Deleting removes the department permanently. Departments that are
            still in use must be archived instead. This cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>

        {error && (
          <div className="flex flex-col gap-3">
            <ErrorAlert description={error} />
            {blocking.length > 0 && (
              <ul className="grid gap-1 rounded-lg border bg-muted/30 p-3 text-sm">
                {blocking.map((entry) => (
                  <li
                    key={entry.key}
                    className="flex items-center justify-between gap-3"
                  >
                    <span>{entry.label}</span>
                    <span className="font-medium tabular-nums">
                      {entry.count}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="department-delete-confirm"
            className="text-sm font-medium"
          >
            Type{" "}
            <span className="font-mono text-xs">
              {department?.name ?? "the name"}
            </span>{" "}
            to confirm
          </label>
          <Input
            id="department-delete-confirm"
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
            Delete department
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
