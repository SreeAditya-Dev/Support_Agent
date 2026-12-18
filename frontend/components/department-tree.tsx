"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  MoreHorizontalIcon,
  NetworkIcon,
  PencilIcon,
  PlusIcon,
  Trash2Icon,
  UserPlusIcon,
  UsersIcon,
  ArchiveIcon,
  ArchiveRestoreIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiError,
  listAdminDepartments,
  updateDepartment,
  type DepartmentNode,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";

import {
  ArchiveDepartmentDialog,
  DeleteDepartmentDialog,
  DepartmentFormDialog,
} from "@/components/department-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { MemberPicker } from "@/components/member-picker";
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
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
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

type FlatNode = { node: DepartmentNode; depth: number };

function flattenTree(nodes: DepartmentNode[]): FlatNode[] {
  const out: FlatNode[] = [];
  const walk = (list: DepartmentNode[], depth: number) => {
    for (const node of list) {
      out.push({ node, depth });
      walk(node.children, depth + 1);
    }
  };
  walk(nodes, 0);
  return out;
}

function countTree(nodes: DepartmentNode[]): number {
  let total = 0;
  for (const node of nodes) total += 1 + countTree(node.children);
  return total;
}

function TreeSkeleton() {
  return (
    <div aria-busy="true" className="flex flex-col gap-2">
      <span role="status" className="sr-only">
        Loading departments
      </span>
      {Array.from({ length: 4 }, (_, index) => (
        <div
          key={index}
          className="flex items-center gap-4 rounded-lg border p-3"
          aria-hidden="true"
        >
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Skeleton className="h-4 w-40 max-w-full" />
            <Skeleton className="h-3 w-64 max-w-full" />
          </div>
          <Skeleton className="hidden h-4 w-10 sm:block" />
          <Skeleton className="hidden h-4 w-10 sm:block" />
          <Skeleton className="hidden h-4 w-10 md:block" />
          <Skeleton className="h-8 w-8" />
        </div>
      ))}
    </div>
  );
}

function RowActions({
  node,
  onEdit,
  onAddChild,
  onMembers,
  onArchive,
  onRestore,
  onDelete,
}: {
  node: DepartmentNode;
  onEdit: () => void;
  onAddChild: () => void;
  onMembers: () => void;
  onArchive: () => void;
  onRestore: () => void;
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
          aria-label={`Actions for ${node.name}`}
          className="h-11 w-11"
        >
          <MoreHorizontalIcon aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-56 p-1">
        <div role="menu" aria-label={`Actions for ${node.name}`}>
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
            onClick={() => run(onAddChild)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <PlusIcon aria-hidden="true" className="size-4" />
            Add sub-department
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => run(onMembers)}
            className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
          >
            <UserPlusIcon aria-hidden="true" className="size-4" />
            Members
          </button>
          {node.active ? (
            <button
              type="button"
              role="menuitem"
              onClick={() => run(onArchive)}
              className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
            >
              <ArchiveIcon aria-hidden="true" className="size-4" />
              Archive
            </button>
          ) : (
            <button
              type="button"
              role="menuitem"
              onClick={() => run(onRestore)}
              className="flex min-h-11 w-full items-center gap-2 rounded-sm px-2 text-left text-sm transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
            >
              <ArchiveRestoreIcon aria-hidden="true" className="size-4" />
              Restore
            </button>
          )}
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

export function DepartmentTree() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [tree, setTree] = useState<DepartmentNode[]>([]);
  const [state, setState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const [form, setForm] = useState<{
    open: boolean;
    mode: "create" | "edit";
    department: DepartmentNode | null;
    parentId: string | null;
  }>({ open: false, mode: "create", department: null, parentId: null });
  const [membersDepartment, setMembersDepartment] =
    useState<DepartmentNode | null>(null);
  const [archiveDepartment, setArchiveDepartment] =
    useState<DepartmentNode | null>(null);
  const [deleteDepartment, setDeleteDepartment] =
    useState<DepartmentNode | null>(null);

  const handleSessionLost = useCallback(async () => {
    await refresh();
    router.replace("/login");
  }, [refresh, router]);

  useEffect(() => {
    let active = true;
    setState("loading");
    setLoadError(null);
    listAdminDepartments()
      .then((nodes) => {
        if (!active) return;
        setTree(nodes);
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
            : "Could not load departments. Try refreshing.",
        );
        setState("error");
      });
    return () => {
      active = false;
    };
  }, [reloadToken, handleSessionLost]);

  const rows = useMemo(() => flattenTree(tree), [tree]);
  const total = useMemo(() => countTree(tree), [tree]);
  const ready = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  async function handleRestore(node: DepartmentNode) {
    try {
      await updateDepartment(node.id, { active: true });
      toast.success("Department restored");
      ready();
    } catch (cause) {
      toast.error(
        cause instanceof ApiError
          ? cause.message
          : "Could not restore this department. Try again.",
      );
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 max-w-2xl flex-col gap-1">
          <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
            Organisation
          </p>
          <h2 className="text-2xl font-semibold tracking-tight text-balance">
            Departments
          </h2>
          <p className="text-sm text-muted-foreground">
            Keep the structure at most three levels deep. Membership and team
            assignment decide who sees what.
          </p>
        </div>
        <Button
          type="button"
          className="h-11"
          onClick={() =>
            setForm({
              open: true,
              mode: "create",
              department: null,
              parentId: null,
            })
          }
        >
          <PlusIcon data-icon="inline-start" />
          Create department
        </Button>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Department tree</CardTitle>
          <CardDescription>
            {state === "ready"
              ? `${total} ${total === 1 ? "department" : "departments"} in this organization`
              : "Structure, membership, and what each department contains."}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {state === "loading" && <TreeSkeleton />}

          {state === "error" && (
            <ErrorAlert
              description={loadError ?? "Could not load departments."}
              onRetry={() => setReloadToken((token) => token + 1)}
            />
          )}

          {state === "ready" && rows.length === 0 && (
            <Empty className="p-6 md:p-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <NetworkIcon />
                </EmptyMedia>
                <EmptyTitle>No departments yet</EmptyTitle>
                <EmptyDescription>
                  Create a department to scope tickets, knowledge, and people.
                </EmptyDescription>
              </EmptyHeader>
              <EmptyContent>
                <Button
                  type="button"
                  className="h-11"
                  onClick={() =>
                    setForm({
                      open: true,
                      mode: "create",
                      department: null,
                      parentId: null,
                    })
                  }
                >
                  <PlusIcon data-icon="inline-start" />
                  Create department
                </Button>
              </EmptyContent>
            </Empty>
          )}

          {state === "ready" && rows.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Department</TableHead>
                  <TableHead className="text-right">Members</TableHead>
                  <TableHead className="text-right">Teams</TableHead>
                  <TableHead className="text-right">Documents</TableHead>
                  <TableHead className="w-12">
                    <span className="sr-only">Actions</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map(({ node, depth }) => (
                  <TableRow
                    key={node.id}
                    className={cn(!node.active && "text-muted-foreground")}
                  >
                    <TableCell className="min-w-56 py-3 whitespace-normal">
                      <div
                        className="flex items-start gap-2"
                        style={{ paddingLeft: `${depth * 1.25}rem` }}
                      >
                        {depth > 0 && (
                          <span
                            aria-hidden="true"
                            className="mt-1 text-xs text-muted-foreground"
                          >
                            ↳
                          </span>
                        )}
                        <div className="flex min-w-0 flex-col gap-0.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={cn(
                                "text-sm font-medium",
                                !node.active &&
                                  "text-muted-foreground line-through decoration-muted-foreground/50",
                              )}
                            >
                              {node.name}
                            </span>
                            {!node.active && (
                              <Badge variant="outline">Archived</Badge>
                            )}
                          </div>
                          {node.description && (
                            <span className="text-xs text-muted-foreground">
                              {node.description}
                            </span>
                          )}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {node.counts.members}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {node.counts.teams}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {node.counts.documents}
                    </TableCell>
                    <TableCell className="text-right">
                      <RowActions
                        node={node}
                        onEdit={() =>
                          setForm({
                            open: true,
                            mode: "edit",
                            department: node,
                            parentId: null,
                          })
                        }
                        onAddChild={() =>
                          setForm({
                            open: true,
                            mode: "create",
                            department: null,
                            parentId: node.id,
                          })
                        }
                        onMembers={() => setMembersDepartment(node)}
                        onArchive={() => setArchiveDepartment(node)}
                        onRestore={() => void handleRestore(node)}
                        onDelete={() => setDeleteDepartment(node)}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}

          {state === "ready" && rows.length > 0 && (
            <div className="mt-4 flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
              <StatusDot
                tone={
                  rows.some((row) => row.node.active) ? "success" : "muted"
                }
                label={`${rows.filter((row) => row.node.active).length} active`}
              />
              <span>Archived departments stay visible here for history.</span>
            </div>
          )}
        </CardContent>
      </Card>

      <DepartmentFormDialog
        open={form.open}
        onOpenChange={(open) => setForm((current) => ({ ...current, open }))}
        mode={form.mode}
        department={form.department}
        parentId={form.parentId}
        departments={tree}
        onSaved={ready}
      />

      <MemberPicker
        open={membersDepartment !== null}
        onOpenChange={(open) => {
          if (!open) setMembersDepartment(null);
        }}
        department={membersDepartment}
        onSaved={ready}
      />

      <ArchiveDepartmentDialog
        open={archiveDepartment !== null}
        onOpenChange={(open) => {
          if (!open) setArchiveDepartment(null);
        }}
        department={archiveDepartment}
        onArchived={ready}
      />

      <DeleteDepartmentDialog
        open={deleteDepartment !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteDepartment(null);
        }}
        department={deleteDepartment}
        onDeleted={ready}
      />
    </div>
  );
}
