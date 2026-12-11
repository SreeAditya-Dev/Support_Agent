"use client";

import { AppShell } from "@/components/app-shell";

/**
 * Chrome for the internal (owner/agent) screens. The shell owns the brand
 * bar, nav, identity, and sign out; route guards stay in `InternalGuard`.
 */
export function InternalShell({
  title,
  description,
  children,
}: {
  title: string;
  description?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <AppShell title={title} description={description}>
      {children}
    </AppShell>
  );
}
