"use client";

import { useCallback, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { KbDocuments } from "@/components/kb-documents";
import { KbIngest } from "@/components/kb-ingest";
import { KbSearch } from "@/components/kb-search";
import { useAuth } from "@/lib/auth-context";
import { buttonGhost } from "@/lib/classes";

/**
 * Week 2 knowledge-base admin screen: one page with ingest, the document
 * inventory, and the retrieval debug search. Route guard lives in `app/kb`.
 */
export function KbAdmin() {
  const { user, org, signOut } = useAuth();
  const router = useRouter();

  // Bumped after a successful ingest so the document list reloads.
  const [documentsToken, setDocumentsToken] = useState(0);
  const [signingOut, setSigningOut] = useState(false);

  const handleIngested = useCallback(() => {
    setDocumentsToken((token) => token + 1);
  }, []);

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
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight">
              Knowledge base
            </h1>
            <Link href="/" className={buttonGhost}>
              <span aria-hidden="true">←</span> Back to inbox
            </Link>
          </div>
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

        <button
          type="button"
          className={buttonGhost}
          onClick={() => void handleSignOut()}
          disabled={signingOut}
        >
          {signingOut ? "Signing out…" : "Sign out"}
        </button>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:items-start">
        <KbIngest onIngested={handleIngested} />
        <KbDocuments refreshToken={documentsToken} />
      </div>

      <div className="mt-6">
        <KbSearch />
      </div>
    </main>
  );
}
