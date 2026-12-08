import type { Metadata } from "next";

import { LoginForm } from "@/components/login-form";

export const metadata: Metadata = {
  title: "Sign in · TriageDesk",
};

export default function LoginPage() {
  return <LoginForm />;
}
