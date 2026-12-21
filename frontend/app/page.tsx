"use client";

import { Suspense, useEffect } from "react";
import { useRouter } from "next/navigation";

import { Inbox } from "@/components/inbox";
import { SessionState } from "@/components/session-state";
import { useAuth } from "@/lib/auth-context";

export default function Home() {
  const { status, error, refresh } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [status, router]);

  if (status === "authenticated") {
    // Inbox reads `?ticket=`; Next requires a Suspense boundary around useSearchParams.
    return (
      <Suspense fallback={<SessionState status="loading" error={null} onRetry={() => void refresh()} />}>
        <Inbox />
      </Suspense>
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
