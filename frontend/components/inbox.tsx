"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import {
  ApiError,
  listTeams,
  listTickets,
  type Team,
  type Ticket,
  type TicketStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { buttonGhost } from "@/lib/classes";

import { TicketComposer } from "@/components/ticket-composer";
import { TicketDetailPanel } from "@/components/ticket-detail-panel";
import { TicketList, type ListState } from "@/components/ticket-list";

export function Inbox() {
  const { user, org, signOut, refresh } = useAuth();
  const router = useRouter();

  const [statusFilter, setStatusFilter] = useState<TicketStatus | "all">("all");
  const [limit, setLimit] = useState(25);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [listState, setListState] = useState<ListState>("loading");
  const [listError, setListError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [teams, setTeams] = useState<Team[]>([]);
  const [signingOut, setSigningOut] = useState(false);

  const isInternal = user?.role === "owner" || user?.role === "agent";

  // Team taxonomy only drives the agent/owner controls; requesters never fetch it.
  useEffect(() => {
    if (!isInternal) {
      setTeams([]);
      return;
    }
    let active = true;
    listTeams()
      .then((rows) => {
        if (active) setTeams(rows);
      })
      .catch(() => {
        // Non-fatal: the picker just stays empty.
      });
    return () => {
      active = false;
    };
  }, [isInternal]);

  useEffect(() => {
    let active = true;
    setListState("loading");
    setListError(null);

    listTickets({
      status: statusFilter === "all" ? undefined : statusFilter,
      limit,
    })
      .then((rows) => {
        if (!active) return;
        setTickets(rows);
        setListState("ready");
        setSelectedId((previous) =>
          previous && rows.some((row) => row.id === previous)
            ? previous
            : (rows[0]?.id ?? null),
        );
      })
      .catch(async (cause) => {
        if (!active) return;
        if (cause instanceof ApiError && cause.isUnauthenticated) {
          // Flips the provider to `unauthenticated` so /login does not bounce back.
          await refresh();
          router.replace("/login");
          return;
        }
        setListError(
          cause instanceof ApiError
            ? cause.message
            : "Could not load tickets. Try refreshing.",
        );
        setListState("error");
      });

    return () => {
      active = false;
    };
  }, [statusFilter, limit, reloadToken, router, refresh]);

  const reloadList = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  function handleCreated(ticketId: string) {
    setStatusFilter("all");
    setSelectedId(ticketId);
    reloadList();
  }

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
    router.replace("/login");
  }

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:py-10">
      <header className="mb-8 flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
            TriageDesk
          </p>
          <h1 className="text-2xl font-semibold tracking-tight">Inbox</h1>
          <p className="mt-1 text-sm text-ink-soft">
            {org ? (
              <>
                <span className="text-ink">{org.name}</span>
                <span className="mx-1.5" aria-hidden="true">
                  ·
                </span>
                {user?.name || user?.email}
                <span className="mx-1.5" aria-hidden="true">
                  ·
                </span>
                <span className="capitalize">{user?.role}</span>
              </>
            ) : (
              "Loading workspace…"
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* KB + analytics are internal-only; requesters never see them. */}
          {isInternal && (
            <>
              <Link href="/kb" className={buttonGhost}>
                Knowledge base
              </Link>
              <Link href="/analytics" className={buttonGhost}>
                Analytics
              </Link>
            </>
          )}

          <button
            type="button"
            className={buttonGhost}
            onClick={() => void handleSignOut()}
            disabled={signingOut}
          >
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,21rem)_minmax(0,1fr)] lg:items-start">
        <div className="space-y-6">
          <TicketComposer onCreated={handleCreated} />

          <TicketList
            tickets={tickets}
            state={listState}
            error={listError}
            statusFilter={statusFilter}
            limit={limit}
            selectedId={selectedId}
            onStatusFilterChange={setStatusFilter}
            onLimitChange={setLimit}
            onSelect={setSelectedId}
            onRefresh={reloadList}
          />
        </div>

        <TicketDetailPanel
          key={selectedId ?? "empty"}
          ticketId={selectedId}
          teams={isInternal ? teams : []}
          isInternal={Boolean(isInternal)}
          onChanged={reloadList}
          onOpenTicket={setSelectedId}
        />
      </div>
    </main>
  );
}
