"use client";

import Link from "next/link";
import { LifeBuoyIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ErrorAlert } from "@/components/error-alert";
import { AuthSkeleton } from "@/components/skeletons";

/**
 * Full-screen session gate states (loading / unreachable / redirecting).
 * Loading renders a skeleton shaped like the sign-in card; only the error
 * state carries copy, because it needs a recovery action.
 */
export function SessionState({
  status,
  error,
  onRetry,
}: {
  status: "loading" | "unauthenticated" | "error";
  error: string | null;
  onRetry: () => void;
}) {
  if (status !== "error") {
    return <AuthSkeleton />;
  }

  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-md flex-col gap-5">
        <div className="flex items-center gap-2.5">
          <span className="grid size-9 place-items-center rounded-xl bg-primary text-primary-foreground">
            <LifeBuoyIcon className="size-5" />
          </span>
          <span className="text-base font-semibold tracking-tight">TriageDesk</span>
        </div>
        <div className="flex flex-col gap-1.5">
          <h1 className="text-2xl font-semibold tracking-tight">
            The API is unreachable
          </h1>
          <p className="text-sm text-muted-foreground">
            We could not check your session. Start the API, then try again.
          </p>
        </div>
        <ErrorAlert
          description={error ?? "Could not check your session."}
          onRetry={onRetry}
        />
        <div className="flex flex-wrap gap-2">
          <Button type="button" onClick={onRetry}>
            Retry
          </Button>
          <Button asChild variant="outline">
            <Link href="/login">Go to sign in</Link>
          </Button>
        </div>
      </div>
    </main>
  );
}
