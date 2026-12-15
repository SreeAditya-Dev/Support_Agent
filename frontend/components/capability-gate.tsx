"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ShieldAlertIcon } from "lucide-react";

import { SessionState } from "@/components/session-state";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { useAuth } from "@/lib/auth-context";
import type { Capability } from "@/lib/api";

/**
 * UI authorization. These gates are UX only — the API is the authority and re-checks
 * every request. Hiding a control here never substitutes for a server-side check.
 */

/** Render `children` only when the caller holds `cap`. */
export function Can({
  cap,
  children,
  fallback = null,
}: {
  cap: Capability;
  children: React.ReactNode;
  fallback?: React.ReactNode;
}) {
  const { can } = useAuth();
  return can(cap) ? <>{children}</> : <>{fallback}</>;
}

/**
 * Client route guard for capability-scoped screens. The session cookie lives on the
 * API origin, so the only way to know the grants is `GET /me` — hence client-side
 * rather than middleware. A missing capability renders an explanation, never a
 * redirect loop.
 */
export function RequireCapability({
  cap,
  title = "You do not have access to this area",
  description = "Ask an owner to grant you access if you think this is a mistake.",
  children,
}: {
  cap: Capability;
  title?: string;
  description?: string;
  children: React.ReactNode;
}) {
  const { status, can, error, refresh } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [status, router]);

  if (status === "authenticated" && can(cap)) {
    return <>{children}</>;
  }

  if (status === "authenticated") {
    return (
      <main className="flex min-h-dvh items-center justify-center px-4 py-10">
        <Empty className="w-full max-w-md">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <ShieldAlertIcon />
            </EmptyMedia>
            <EmptyTitle>{title}</EmptyTitle>
            <EmptyDescription>{description}</EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button asChild>
              <Link href="/">Back to inbox</Link>
            </Button>
          </EmptyContent>
        </Empty>
      </main>
    );
  }

  return (
    <SessionState
      status={status === "error" ? "error" : status === "unauthenticated" ? "unauthenticated" : "loading"}
      error={error}
      onRetry={() => void refresh()}
    />
  );
}
