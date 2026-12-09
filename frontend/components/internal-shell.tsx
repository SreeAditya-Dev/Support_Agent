"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { useAuth } from "@/lib/auth-context";
import { buttonGhost } from "@/lib/classes";

const INTERNAL_NAV: Array<{ href: string; label: string }> = [
  { href: "/", label: "Inbox" },
  { href: "/kb", label: "Knowledge base" },
  { href: "/analytics", label: "Analytics" },
];

/**
 * Chrome shared by the internal (owner/agent) screens: workspace identity, the
 * cross-screen nav, and sign out. Route guards stay in `app/{kb,analytics}`.
 */
export function InternalShell({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  const { user, org, signOut } = useAuth();
  const router = useRouter();
  const [signingOut, setSigningOut] = useState(false);

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
    router.replace("/login");
  }

  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:py-10">
      <header className="mb-8 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
            TriageDesk
          </p>
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          <p className="mt-1 text-sm text-ink-soft">
            {org ? (
              <>
                <span className="text-ink">{org.name}</span>
                <span className="mx-1.5" aria-hidden="true">
                  ·
                </span>
                {user?.name || user?.email}
                <span className="mx-1.5" aria-hidden="true">
                  ·
                </span>
                <span className="capitalize">{user?.role}</span>
              </>
            ) : (
              "Loading workspace…"
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <nav aria-label="Internal sections" className="flex flex-wrap gap-2">
            {INTERNAL_NAV.map((item) => (
              <Link key={item.href} href={item.href} className={buttonGhost}>
                {item.label}
              </Link>
            ))}
          </nav>

          <button
            type="button"
            className={buttonGhost}
            onClick={() => void handleSignOut()}
            disabled={signingOut}
          >
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </header>

      {children}
    </main>
  );
}
