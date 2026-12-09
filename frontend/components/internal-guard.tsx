"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { useAuth } from "@/lib/auth-context";
import { buttonGhost, buttonPrimary } from "@/lib/classes";

/**
 * Client-side guard for owner/agent screens. The session cookie lives on the API
 * origin, so the only way to know the role is `GET /me` — hence client-side
 * rather than middleware. Requesters get a plain explanation, not a redirect
 * loop.
 */
export function InternalGuard({ children }: { children: React.ReactNode }) {
  const { status, user, error, refresh } = useAuth();
  const router = useRouter();

  const isInternal = user?.role === "owner" || user?.role === "agent";

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [status, router]);

  if (status === "authenticated" && isInternal) {
    return <>{children}</>;
  }

  if (status === "authenticated" && !isInternal) {
    return (
      <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-16">
        <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
          TriageDesk
        </p>
        <h1 className="mb-3 text-2xl font-semibold tracking-tight">
          This screen is available to agents
        </h1>
        <p className="mb-6 text-sm text-ink-soft">
          Your account is a requester. Ask an owner or agent on your team to
          handle this for you.
        </p>
        <Link href="/" className={buttonPrimary}>
          Back to inbox
        </Link>
      </main>
    );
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
            {status === "loading" ? "Loading" : "Redirecting to sign in"}
          </h1>
          <p className="text-sm text-ink-soft" role="status" aria-live="polite">
            {status === "loading"
              ? "Checking your session…"
              : "You need a session to continue."}
          </p>
        </>
      )}
    </main>
  );
}
