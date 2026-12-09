"use client";

import { InternalGuard } from "@/components/internal-guard";
import { InternalShell } from "@/components/internal-shell";
import { KbAdmin } from "@/components/kb-admin";

/**
 * `/kb` is internal-only (owner/agent). Client-guarded because the session cookie
 * lives on the API origin and is only observable via `GET /me`.
 */
export default function KnowledgeBasePage() {
  return (
    <InternalGuard>
      <InternalShell title="Knowledge base">
        <KbAdmin />
      </InternalShell>
    </InternalGuard>
  );
}
