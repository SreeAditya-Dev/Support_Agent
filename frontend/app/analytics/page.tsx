"use client";

import { InternalGuard } from "@/components/internal-guard";
import { InternalShell } from "@/components/internal-shell";
import { RoutingAnalyticsPanel } from "@/components/routing-analytics";

/**
 * `/analytics` — routing health for the org. Client-guarded because the session
 * cookie only observable through `GET /me` (see `InternalGuard`).
 */
export default function AnalyticsPage() {
  return (
    <InternalGuard>
      <InternalShell title="Analytics">
        <RoutingAnalyticsPanel />
      </InternalShell>
    </InternalGuard>
  );
}
