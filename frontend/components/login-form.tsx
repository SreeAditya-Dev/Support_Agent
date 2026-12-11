"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { LifeBuoyIcon } from "lucide-react";

import { ApiError, login, register } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

import { ErrorAlert } from "@/components/error-alert";
import { TextField } from "@/components/form-fields";
import { AuthSkeleton } from "@/components/skeletons";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { FieldGroup } from "@/components/ui/field";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

type Mode = "login" | "register";

export function LoginForm() {
  const { status, setSession } = useAuth();
  const router = useRouter();

  const [mode, setMode] = useState<Mode>("login");
  const [orgName, setOrgName] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [orgSlug, setOrgSlug] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (status === "authenticated") {
      router.replace("/");
    }
  }, [status, router]);

  function switchMode(next: Mode) {
    if (next === mode) return;
    setMode(next);
    setError(null);
  }

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;

    setPending(true);
    setError(null);
    try {
      const session =
        mode === "register"
          ? await register({
              orgName: orgName.trim(),
              name: name.trim(),
              email: email.trim(),
              password,
            })
          : await login({
              email: email.trim(),
              password,
              orgSlug: orgSlug.trim() || undefined,
            });

      setSession(session);
      router.replace("/");
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.message
          : "Something went wrong. Check the API is running and try again.",
      );
    } finally {
      setPending(false);
    }
  }

  if (status === "loading" || status === "authenticated") {
    return <AuthSkeleton />;
  }

  const registering = mode === "register";

  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-md flex-col gap-6">
        <div className="flex flex-col gap-4">
          <div className="flex items-center gap-2.5">
            <span className="grid size-9 place-items-center rounded-xl bg-primary text-primary-foreground">
              <LifeBuoyIcon className="size-5" />
            </span>
            <span className="text-base font-semibold tracking-tight">TriageDesk</span>
          </div>
          <div className="flex flex-col gap-1.5">
            <h1 className="text-2xl font-semibold tracking-tight text-balance">
              {registering ? "Create your organization" : "Sign in to your desk"}
            </h1>
            <p className="text-sm text-muted-foreground">
              {registering
                ? "The first account becomes the owner and seeds the default team taxonomy."
                : "Your session lives in an httpOnly cookie — no tokens are stored in the browser."}
            </p>
          </div>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>{registering ? "Create organization" : "Welcome back"}</CardTitle>
            <CardDescription>
              {registering
                ? "Set up the workspace your agents will work from."
                : "Use the account for your organization."}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <Tabs
              value={mode}
              onValueChange={(value) => switchMode(value as Mode)}
            >
              <TabsList className="grid w-full grid-cols-2">
                <TabsTrigger value="login">Sign in</TabsTrigger>
                <TabsTrigger value="register">Create organization</TabsTrigger>
              </TabsList>
            </Tabs>

            <form onSubmit={onSubmit} className="flex flex-col gap-4">
              <FieldGroup className="gap-4">
                {registering && (
                  <>
                    <TextField
                      id="org-name"
                      label="Organization name"
                      value={orgName}
                      onChange={(event) => setOrgName(event.target.value)}
                      required
                      maxLength={120}
                      autoComplete="organization"
                      placeholder="Acme Support"
                    />
                    <TextField
                      id="user-name"
                      label="Your name"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      maxLength={120}
                      autoComplete="name"
                      placeholder="Ada Lovelace"
                    />
                  </>
                )}

                <TextField
                  id="email"
                  label="Email"
                  type="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  autoComplete="email"
                  placeholder="you@company.com"
                />

                <TextField
                  id="password"
                  label="Password"
                  type="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  minLength={registering ? 8 : undefined}
                  maxLength={128}
                  autoComplete={registering ? "new-password" : "current-password"}
                  placeholder={registering ? "At least 8 characters" : "Your password"}
                  description={
                    registering ? "At least 8 characters." : undefined
                  }
                />

                {!registering && (
                  <TextField
                    id="org-slug"
                    label="Organization slug"
                    optional
                    value={orgSlug}
                    onChange={(event) => setOrgSlug(event.target.value)}
                    maxLength={64}
                    autoComplete="organization"
                    placeholder="acme-support"
                    description="Only needed when the same email belongs to more than one organization."
                  />
                )}
              </FieldGroup>

              {error && <ErrorAlert description={error} />}

              <Button type="submit" className="w-full" disabled={pending}>
                {pending && <Spinner data-icon="inline-start" />}
                {pending
                  ? registering
                    ? "Creating organization…"
                    : "Signing in…"
                  : registering
                    ? "Create organization"
                    : "Sign in"}
              </Button>
            </form>
          </CardContent>
        </Card>

        <p className="text-xs text-muted-foreground">
          No account yet? Choose{" "}
          <span className="font-medium text-foreground">Create organization</span>{" "}
          — open signup is a self-hosted default and gets gated before hosted
          multi-tenant use.
        </p>
      </div>
    </main>
  );
}
