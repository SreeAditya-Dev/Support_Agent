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

/**
 * Client-side guard for owner/agent screens. The session cookie lives on the
 * API origin, so the only way to know the role is `GET /me` — hence
 * client-side rather than middleware. Requesters get a plain explanation,
 * not a redirect loop.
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
      <main className="flex min-h-dvh items-center justify-center px-4 py-10">
        <Empty className="w-full max-w-md">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <ShieldAlertIcon />
            </EmptyMedia>
            <EmptyTitle>Available to agents</EmptyTitle>
            <EmptyDescription>
              Your account is a requester. Ask an owner or agent on your team
              to handle this for you.
            </EmptyDescription>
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
