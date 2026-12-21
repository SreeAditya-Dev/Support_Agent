"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart3Icon,
  BookOpenIcon,
  InboxIcon,
  LifeBuoyIcon,
  LogOutIcon,
  SettingsIcon,
  SquarePenIcon,
  TicketIcon,
  UserRoundCheckIcon,
  type LucideIcon,
} from "lucide-react";

import { BindingProblemsNotice } from "@/components/binding-problems-notice";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarRail,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { useAuth } from "@/lib/auth-context";
import type { Capability } from "@/lib/api";

type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Omitted for items every authenticated user can see. */
  capability?: Capability;
  /** Extra rule when one capability is not enough (e.g. requester-only items). */
  visible?: (can: (capability: Capability) => boolean) => boolean;
};

// Agents hold `ticket:create` too, but they triage rather than file, so the
// requester entries key off "can create but cannot view the internal queue".
const isInternalUser = (can: (c: Capability) => boolean) => can("ticket:view");

const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Inbox", icon: InboxIcon, visible: isInternalUser },
  { href: "/", label: "My tickets", icon: TicketIcon, visible: (can) => !isInternalUser(can) },
  {
    href: "/tickets/new",
    label: "New ticket",
    icon: SquarePenIcon,
    capability: "ticket:create",
    visible: (can) => !isInternalUser(can),
  },
  { href: "/escalations", label: "Escalations", icon: UserRoundCheckIcon, capability: "ticket:view" },
  { href: "/kb", label: "Knowledge base", icon: BookOpenIcon, capability: "kb:read" },
  { href: "/analytics", label: "Analytics", icon: BarChart3Icon, capability: "analytics:view" },
  { href: "/admin", label: "Administration", icon: SettingsIcon, capability: "admin:org" },
];

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

/**
 * Shared chrome for every authenticated screen: collapsible sidebar (brand,
 * role-filtered section nav, workspace identity, sign out) that becomes a
 * sheet below md, plus a slim inset header row. Route guards stay in
 * `InternalGuard` / the home page.
 */
export function AppShell({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const { user, org, can, signOut } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);

  const navItems = NAV_ITEMS.filter(
    (item) =>
      (item.capability === undefined || can(item.capability)) &&
      (item.visible?.(can) ?? true),
  );

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
    router.replace("/login");
  }

  return (
    <SidebarProvider>
      <BindingProblemsNotice />
      <Sidebar collapsible="icon">
        <SidebarHeader>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" asChild tooltip="TriageDesk home">
                <Link href="/" aria-label="TriageDesk home">
                  <span className="flex aspect-square size-8 shrink-0 items-center justify-center rounded-lg bg-sidebar-primary text-sidebar-primary-foreground">
                    <LifeBuoyIcon />
                  </span>
                  <span className="grid flex-1 text-left text-sm leading-tight">
                    <span className="truncate font-semibold">TriageDesk</span>
                    <span className="truncate text-xs text-sidebar-foreground/70">
                      {org ? org.name : "Support desk"}
                    </span>
                  </span>
                </Link>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>

        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Workspace</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {navItems.map((item) => {
                  const Icon = item.icon;
                  const active = isActive(pathname, item.href);
                  return (
                    <SidebarMenuItem key={`${item.href}:${item.label}`}>
                      <SidebarMenuButton
                        asChild
                        isActive={active}
                        tooltip={item.label}
                      >
                        <Link
                          href={item.href}
                          aria-current={active ? "page" : undefined}
                        >
                          <Icon />
                          <span>{item.label}</span>
                        </Link>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  );
                })}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </SidebarContent>

        <SidebarFooter>
          {user ? (
            <>
              <div className="flex min-w-0 flex-col px-2 leading-tight group-data-[collapsible=icon]:hidden">
                <span className="truncate text-sm font-medium">
                  {user.name || user.email}
                </span>
                <span className="truncate text-xs text-muted-foreground">
                  {org ? `${org.name}` : ""}
                  {user.role ? ` · ${user.role}` : ""}
                </span>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="w-full justify-start"
                onClick={() => void handleSignOut()}
                disabled={signingOut}
                title="Sign out"
              >
                {signingOut ? (
                  <Spinner data-icon="inline-start" />
                ) : (
                  <LogOutIcon data-icon="inline-start" />
                )}
                <span className="group-data-[collapsible=icon]:hidden">Sign out</span>
              </Button>
            </>
          ) : (
            <div
              aria-hidden="true"
              className="flex flex-col gap-1.5 px-2 group-data-[collapsible=icon]:hidden"
            >
              <Skeleton className="h-4 w-36 max-w-full" />
              <Skeleton className="h-3 w-24 max-w-full" />
            </div>
          )}
        </SidebarFooter>
        <SidebarRail />
      </Sidebar>

      <SidebarInset className="min-w-0">
        <header className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-2 border-b bg-background px-4 lg:px-6">
          <SidebarTrigger className="-ml-1 size-11" />
          <Separator orientation="vertical" className="mx-1 h-4 md:hidden" />
          <span className="truncate text-sm font-medium md:hidden">TriageDesk</span>
          {org && (
            <span className="truncate text-sm text-muted-foreground md:hidden">
              {org.name}
            </span>
          )}
        </header>

        <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="flex min-w-0 max-w-2xl flex-col gap-1.5">
              <h1 className="text-3xl font-semibold tracking-tight text-balance">
                {title}
              </h1>
              {description && (
                <div className="text-sm text-muted-foreground">{description}</div>
              )}
            </div>
            {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
          </div>

          <div className="flex min-w-0 flex-col gap-6">{children}</div>
        </div>
      </SidebarInset>
    </SidebarProvider>
  );
}
