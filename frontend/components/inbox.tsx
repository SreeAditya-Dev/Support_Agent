"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { PlusIcon } from "lucide-react";

import {
  ApiError,
  listTeams,
  listTickets,
  type Team,
  type Ticket,
  type TicketStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { TicketDetailPanel } from "@/components/ticket-detail-panel";
import {
  inRequesterScope,
  TicketList,
  type ListState,
  type RequesterScope,
} from "@/components/ticket-list";

export function Inbox() {
  const { user, org, refresh } = useAuth();
  const router = useRouter();
  // `/tickets/new` lands here with the freshly opened ticket preselected.
  const preselected = useSearchParams().get("ticket");

  const [statusFilter, setStatusFilter] = useState<TicketStatus | "all">("all");
  const [limit, setLimit] = useState(25);
  const [unassignedOnly, setUnassignedOnly] = useState(false);
  const [scope, setScope] = useState<RequesterScope>("all");
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [listState, setListState] = useState<ListState>("loading");
  const [listError, setListError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(preselected);
  const [reloadToken, setReloadToken] = useState(0);
  const [teams, setTeams] = useState<Team[]>([]);

  const isInternal = user?.role === "owner" || user?.role === "agent";
  const isRequester = user?.role === "requester";
  // A requester has few tickets and no page-size control: load them in one request and
  // split Active/Done on the client, since the API filters by a single status.
  const effectiveLimit = isRequester ? 100 : limit;
  const visibleTickets = isRequester
    ? tickets.filter((ticket) => inRequesterScope(ticket.status, scope))
    : tickets;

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
      unassigned: isInternal && unassignedOnly,
      limit: effectiveLimit,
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
  }, [statusFilter, unassignedOnly, isInternal, effectiveLimit, reloadToken, router, refresh]);

  // Switching Active/Done can hide the open ticket; fall back to the first visible one.
  useEffect(() => {
    if (!isRequester || visibleTickets.length === 0) return;
    if (!visibleTickets.some((ticket) => ticket.id === selectedId)) {
      setSelectedId(visibleTickets[0].id);
    }
  }, [isRequester, visibleTickets, selectedId]);

  const reloadList = useCallback(() => {
    setReloadToken((token) => token + 1);
  }, []);

  // Below lg the detail card stacks under the whole list; without this a tap on a row
  // appears to do nothing because the detail is screens away.
  function handleSelect(ticketId: string) {
    setSelectedId(ticketId);
    if (window.matchMedia("(min-width: 1024px)").matches) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    document
      .getElementById("ticket-detail")
      ?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
  }

  return (
    <AppShell
      title={isRequester ? "My tickets" : "Inbox"}
      description={
        isRequester
          ? "Track replies and updates on the requests you have opened."
          : org
            ? `${org.name} · ${user?.name || user?.email || "loading"}`
            : "Tickets, replies, and AI drafts for your organization."
      }
      actions={
        isRequester ? (
          <Button asChild>
            <Link href="/tickets/new">
              <PlusIcon data-icon="inline-start" />
              New ticket
            </Link>
          </Button>
        ) : undefined
      }
    >
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-6">
          {isInternal && (
            <div className="flex items-center gap-3">
              <Switch
                id="unassigned-only"
                checked={unassignedOnly}
                onCheckedChange={setUnassignedOnly}
              />
              <Label htmlFor="unassigned-only" className="text-sm">
                Unassigned only
              </Label>
            </div>
          )}
          <TicketList
            tickets={visibleTickets}
            state={listState}
            error={listError}
            statusFilter={statusFilter}
            limit={limit}
            selectedId={selectedId}
            onStatusFilterChange={setStatusFilter}
            onLimitChange={setLimit}
            onSelect={handleSelect}
            audience={isRequester ? "requester" : "agent"}
            scope={scope}
            onScopeChange={setScope}
            onRefresh={reloadList}
            emptyAction={
              isRequester ? (
                <Button asChild>
                  <Link href="/tickets/new">
                    <PlusIcon data-icon="inline-start" />
                    New ticket
                  </Link>
                </Button>
              ) : undefined
            }
          />
        </div>

        <div id="ticket-detail" className="min-w-0 scroll-mt-20">
          <TicketDetailPanel
            key={selectedId ?? "empty"}
            ticketId={selectedId}
            teams={isInternal ? teams : []}
            isInternal={Boolean(isInternal)}
            onChanged={reloadList}
            onOpenTicket={setSelectedId}
          />
        </div>
      </div>
    </AppShell>
  );
}
