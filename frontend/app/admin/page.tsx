"use client";

import { AdminOverview } from "@/components/admin-overview";

/**
 * Administration overview (plan §10.2). The admin layout already guards this
 * route with `admin:org` and provides the shell + tab bar.
 */
export default function AdminIndexPage() {
  return <AdminOverview />;
}
