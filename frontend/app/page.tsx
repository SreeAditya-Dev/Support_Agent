"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { Inbox } from "@/components/inbox";
import { useAuth } from "@/lib/auth-context";
import { buttonGhost, buttonPrimary } from "@/lib/classes";

export default function Home() {
  const { status, error, refresh } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [status, router]);

  if (status === "authenticated") {
    return <Inbox />;
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-16">
      <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
        TriageDesk
      </p>

      {status === "error" ? (
        <>
          <h1 className="mb-3 text-2xl font-semibold tracking-tight">
            The API is unreachable
          </h1>
          <p role="alert" className="mb-6 text-sm text-ink-soft">
            {error ?? "Could not check your session."}
          </p>
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              className={buttonPrimary}
              onClick={() => void refresh()}
            >
              Retry
            </button>
            <Link href="/login" className={buttonGhost}>
              Go to sign in
            </Link>
          </div>
        </>
      ) : (
        <>
          <h1 className="mb-3 text-2xl font-semibold tracking-tight">
            {status === "loading"
              ? "Loading your workspace"
              : "Redirecting to sign in"}
          </h1>
          <p className="text-sm text-ink-soft" role="status" aria-live="polite">
            {status === "loading"
              ? "Checking your session…"
              : "You need a session to open the inbox."}
          </p>
        </>
      )}
    </main>
  );
}
