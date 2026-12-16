"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

type AdminTab = {
  href: string;
  label: string;
  available: boolean;
};

/**
 * Sticky section tabs for the Administration area (plan §10.1). Phase 2 ships
 * People and Access; the remaining tabs arrive in Phase 4 and render as muted
 * labels instead of dead links.
 */
const ADMIN_TABS: AdminTab[] = [
  { href: "/admin", label: "Overview", available: false },
  { href: "/admin/people", label: "People", available: true },
  { href: "/admin/departments", label: "Departments", available: false },
  { href: "/admin/routing", label: "Routing", available: false },
  { href: "/admin/models", label: "AI models", available: false },
  { href: "/admin/access", label: "Access", available: true },
  { href: "/admin/audit", label: "Audit", available: false },
];

export function AdminNav() {
  const pathname = usePathname();

  return (
    <nav
      aria-label="Administration sections"
      className="sticky top-14 z-30 -mx-4 border-y bg-background/95 px-4 backdrop-blur sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8"
    >
      <ul className="flex items-center gap-1 overflow-x-auto py-1">
        {ADMIN_TABS.map((tab) => {
          if (!tab.available) {
            return (
              <li key={tab.label}>
                <span
                  aria-disabled="true"
                  title="Available in a later release"
                  className="inline-flex h-11 items-center rounded-md px-3 text-sm font-medium whitespace-nowrap text-muted-foreground/60"
                >
                  {tab.label}
                </span>
              </li>
            );
          }
          const active =
            tab.href === "/admin"
              ? pathname === "/admin"
              : pathname === tab.href || pathname.startsWith(`${tab.href}/`);
          return (
            <li key={tab.href}>
              <Link
                href={tab.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "inline-flex h-11 items-center rounded-md px-3 text-sm font-medium whitespace-nowrap transition-colors",
                  active
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:bg-muted/60 hover:text-foreground",
                )}
              >
                {tab.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
