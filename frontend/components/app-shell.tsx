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
  MenuIcon,
  UserRoundCheckIcon,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";

type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  internalOnly?: boolean;
};

const NAV_ITEMS: NavItem[] = [
  { href: "/", label: "Inbox", icon: InboxIcon },
  { href: "/escalations", label: "Escalations", icon: UserRoundCheckIcon, internalOnly: true },
  { href: "/kb", label: "Knowledge base", icon: BookOpenIcon, internalOnly: true },
  { href: "/analytics", label: "Analytics", icon: BarChart3Icon, internalOnly: true },
];

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

/**
 * Shared chrome for every authenticated screen: sticky brand bar, section
 * nav (pill row on desktop, sheet on mobile), workspace identity, and sign
 * out. Route guards stay in `InternalGuard` / the home page.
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
  const { user, org, signOut } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  const isInternal = user?.role === "owner" || user?.role === "agent";
  const navItems = NAV_ITEMS.filter((item) => !item.internalOnly || isInternal);

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
    router.replace("/login");
  }

  const identity = org ? (
    <div className="flex min-w-0 flex-col items-end leading-tight">
      <span className="max-w-52 truncate text-sm font-medium">
        {user?.name || user?.email}
      </span>
      <span className="max-w-52 truncate text-xs text-muted-foreground">
        {org.name}
        {user?.role ? ` · ${user.role}` : ""}
      </span>
    </div>
  ) : (
    <div aria-hidden="true" className="hidden flex-col items-end gap-1.5 sm:flex">
      <Skeleton className="h-4 w-36" />
      <Skeleton className="h-3 w-24" />
    </div>
  );

  return (
    <div className="min-h-dvh">
      <header className="sticky top-0 z-40 border-b bg-background/90 backdrop-blur">
        <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
          <Link href="/" className="flex shrink-0 items-center gap-2.5" aria-label="TriageDesk home">
            <span className="grid size-9 place-items-center rounded-xl bg-primary text-primary-foreground">
              <LifeBuoyIcon className="size-5" />
            </span>
            <span className="text-base font-semibold tracking-tight">TriageDesk</span>
          </Link>

          <nav aria-label="Primary" className="hidden items-center gap-1 md:flex">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = isActive(pathname, item.href);
              return (
                <Button
                  key={item.href}
                  asChild
                  variant={active ? "secondary" : "ghost"}
                  size="sm"
                  aria-current={active ? "page" : undefined}
                >
                  <Link href={item.href}>
                    <Icon data-icon="inline-start" />
                    {item.label}
                  </Link>
                </Button>
              );
            })}
          </nav>

          <div className="flex items-center gap-2">
            {identity}
            {user?.role && (
              <Badge variant="secondary" className="hidden capitalize lg:inline-flex">
                {user.role}
              </Badge>
            )}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="hidden sm:inline-flex"
              onClick={() => void handleSignOut()}
              disabled={signingOut}
            >
              {signingOut ? (
                <Spinner data-icon="inline-start" />
              ) : (
                <LogOutIcon data-icon="inline-start" />
              )}
              Sign out
            </Button>

            <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
              <SheetTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="md:hidden"
                  aria-label="Open navigation"
                >
                  <MenuIcon />
                </Button>
              </SheetTrigger>
              <SheetContent side="right" className="w-[85vw] max-w-xs">
                <SheetHeader>
                  <SheetTitle>Navigation</SheetTitle>
                  <SheetDescription>
                    {org ? `${org.name} workspace` : "TriageDesk workspace"}
                  </SheetDescription>
                </SheetHeader>

                <nav aria-label="Primary" className="flex flex-col gap-1 px-4">
                  {navItems.map((item) => {
                    const Icon = item.icon;
                    const active = isActive(pathname, item.href);
                    return (
                      <Button
                        key={item.href}
                        asChild
                        variant={active ? "secondary" : "ghost"}
                        className="justify-start"
                        aria-current={active ? "page" : undefined}
                        onClick={() => setMenuOpen(false)}
                      >
                        <Link href={item.href}>
                          <Icon data-icon="inline-start" />
                          {item.label}
                        </Link>
                      </Button>
                    );
                  })}
                </nav>

                <div className="mt-auto flex flex-col gap-3 border-t p-4">
                  {user && (
                    <div className="flex min-w-0 flex-col">
                      <span className="truncate text-sm font-medium">
                        {user.name || user.email}
                      </span>
                      <span className="truncate text-xs text-muted-foreground capitalize">
                        {user.role}
                        {org ? ` · ${org.name}` : ""}
                      </span>
                    </div>
                  )}
                  <Button
                    type="button"
                    variant="outline"
                    className="justify-start"
                    onClick={() => void handleSignOut()}
                    disabled={signingOut}
                  >
                    {signingOut ? (
                      <Spinner data-icon="inline-start" />
                    ) : (
                      <LogOutIcon data-icon="inline-start" />
                    )}
                    Sign out
                  </Button>
                </div>
              </SheetContent>
            </Sheet>
          </div>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex min-w-0 max-w-2xl flex-col gap-1.5">
            <p className="text-xs font-semibold tracking-[0.18em] text-primary uppercase">
              TriageDesk
            </p>
            <h1 className="text-3xl font-semibold tracking-tight text-balance">
              {title}
            </h1>
            {description && (
              <div className="text-sm text-muted-foreground">{description}</div>
            )}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>

        <div className={cn("flex min-w-0 flex-col gap-6")}>{children}</div>
      </main>
    </div>
  );
}
