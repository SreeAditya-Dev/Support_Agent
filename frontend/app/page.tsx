"use client";

import { useEffect } from "react";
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
    return <Inbox />;
  }

  return (
    <SessionState
      status={status === "error" ? "error" : status === "unauthenticated" ? "unauthenticated" : "loading"}
      error={error}
      onRetry={() => void refresh()}
    />
  );
}
