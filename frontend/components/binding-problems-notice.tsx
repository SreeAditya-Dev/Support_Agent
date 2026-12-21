"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { listBindingProblems } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

const SEEN_KEY = "triagedesk.binding-problems-notified";

/**
 * Tells whoever can manage models, once per login, that a configured model is broken.
 * Tickets never fall back to another provider, so a broken binding means failed answers
 * until someone fixes it.
 */
export function BindingProblemsNotice() {
  const { can, user } = useAuth();
  const router = useRouter();
  const allowed = can("admin:models");
  const userId = user?.id;

  useEffect(() => {
    if (!allowed || !userId || sessionStorage.getItem(SEEN_KEY) === userId) return;
    sessionStorage.setItem(SEEN_KEY, userId);
    listBindingProblems()
      .then((problems) => {
        if (problems.length === 0) return;
        toast.error(
          problems.length === 1
            ? "A configured model is not working"
            : `${problems.length} configured models are not working`,
          {
            description: problems
              .map((p) => `${p.purpose}: ${p.model_id} - ${p.reason}`)
              .join("\n"),
            duration: Infinity,
            action: { label: "Fix in Models", onClick: () => router.push("/admin/models") },
          },
        );
      })
      .catch(() => sessionStorage.removeItem(SEEN_KEY)); // retry on the next page if the API was down
  }, [allowed, userId, router]);

  return null;
}
