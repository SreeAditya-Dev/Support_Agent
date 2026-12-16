"use client";

import { AdminNav } from "@/components/admin-nav";
import { AppShell } from "@/components/app-shell";
import { RequireCapability } from "@/components/capability-gate";

/**
 * Chrome for every `/admin/*` screen. The capability guard is UX only; the API
 * re-checks every admin request. The sidebar, header and tab bar live here so
 * the individual admin pages only render their content.
 */
export default function AdminLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <RequireCapability
      cap="admin:org"
      title="Administration is for owners"
      description="Only an organization owner can manage people, roles, and settings."
    >
      <AppShell
        title="Administration"
        description="Manage who can do what and how the desk is configured."
      >
        <AdminNav />
        {children}
      </AppShell>
    </RequireCapability>
  );
}
