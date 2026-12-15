"use client";

import { RequireCapability } from "@/components/capability-gate";

/**
 * Guard for the internal (owner/agent) screens. A thin, named wrapper over
 * `RequireCapability` so there is exactly one guard implementation; the three pages
 * that use it (`/kb`, `/escalations`, `/analytics`) did not have to change when role
 * checks became capability checks.
 */
export function InternalGuard({ children }: { children: React.ReactNode }) {
  return (
    <RequireCapability
      cap="ticket:view"
      title="Available to agents"
      description="Your account is a requester. Ask an owner or agent on your team to handle this for you."
    >
      {children}
    </RequireCapability>
  );
}
