"use client";

import { InternalGuard } from "@/components/internal-guard";
import { AnalyticsSummaryPanel } from "@/components/analytics-summary";
import { InternalShell } from "@/components/internal-shell";
import { RoutingAnalyticsPanel } from "@/components/routing-analytics";

/**
 * `/analytics` — outcome summary and routing health for the org. Client-guarded
 * because the session cookie only observable through `GET /me` (see `InternalGuard`).
 */
export default function AnalyticsPage() {
  return (
    <InternalGuard>
      <InternalShell title="Analytics">
        <AnalyticsSummaryPanel />
        <RoutingAnalyticsPanel />
      </InternalShell>
    </InternalGuard>
  );
}
