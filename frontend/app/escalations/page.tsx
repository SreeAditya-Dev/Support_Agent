"use client";

import { EscalationQueue } from "@/components/escalation-queue";
import { InternalGuard } from "@/components/internal-guard";
import { InternalShell } from "@/components/internal-shell";

/**
 * `/escalations` — the human-resolution queue. Client-guarded like the other
 * internal screens because the session cookie is only observable via `GET /me`.
 */
export default function EscalationsPage() {
  return (
    <InternalGuard>
      <InternalShell
        title="Escalations"
        description="Tickets handed to a person. Read the handoff note, reply, and mark resolved."
      >
        <EscalationQueue />
      </InternalShell>
    </InternalGuard>
  );
}
