"use client";

import { RoutingTeams } from "@/components/routing-teams";

/**
 * Routing taxonomy administration (plan §10.2). The admin layout already
 * guards this route with `admin:org`.
 */
export default function AdminRoutingPage() {
  return <RoutingTeams />;
}
