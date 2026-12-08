"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { ApiError, login, register } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { buttonPrimary, card, input, label } from "@/lib/classes";
import { cn } from "@/lib/utils";

type Mode = "login" | "register";

const MODES: Array<{ value: Mode; label: string }> = [
  { value: "login", label: "Sign in" },
  { value: "register", label: "Create organization" },
];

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

  const registering = mode === "register";

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-16">
      <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
        TriageDesk
      </p>
      <h1 className="mb-2 text-2xl font-semibold tracking-tight">
        {registering ? "Create your organization" : "Sign in to your desk"}
      </h1>
      <p className="mb-8 text-sm text-ink-soft">
        {registering
          ? "The first account becomes the owner and seeds the default team taxonomy."
          : "Your session lives in an httpOnly cookie — no tokens are stored in the browser."}
      </p>

      <div
        className={`${card} mb-5 grid grid-cols-2 gap-1 p-1`}
        role="group"
        aria-label="Authentication mode"
      >
        {MODES.map((option) => (
          <button
            key={option.value}
            type="button"
            aria-pressed={mode === option.value}
            onClick={() => switchMode(option.value)}
            className={cn(
              "rounded-lg px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
              mode === option.value
                ? "bg-primary text-surface"
                : "text-ink-soft hover:text-ink",
            )}
          >
            {option.label}
          </button>
        ))}
      </div>

      <form onSubmit={onSubmit} className="space-y-4">
        {registering && (
          <>
            <div>
              <label className={label} htmlFor="org-name">
                Organization name
              </label>
              <input
                id="org-name"
                className={input}
                value={orgName}
                onChange={(event) => setOrgName(event.target.value)}
                required
                maxLength={120}
                autoComplete="organization"
                placeholder="Acme Support"
              />
            </div>

            <div>
              <label className={label} htmlFor="user-name">
                Your name
              </label>
              <input
                id="user-name"
                className={input}
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={120}
                autoComplete="name"
                placeholder="Ada Lovelace"
              />
            </div>
          </>
        )}

        <div>
          <label className={label} htmlFor="email">
            Email
          </label>
          <input
            id="email"
            className={input}
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
            autoComplete="email"
            placeholder="you@company.com"
          />
        </div>

        <div>
          <label className={label} htmlFor="password">
            Password
          </label>
          <input
            id="password"
            className={input}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            minLength={registering ? 8 : undefined}
            maxLength={128}
            autoComplete={registering ? "new-password" : "current-password"}
            placeholder={registering ? "At least 8 characters" : "Your password"}
          />
        </div>

        {!registering && (
          <div>
            <label className={label} htmlFor="org-slug">
              Organization slug{" "}
              <span className="font-normal text-ink-soft/70">(optional)</span>
            </label>
            <input
              id="org-slug"
              className={input}
              value={orgSlug}
              onChange={(event) => setOrgSlug(event.target.value)}
              maxLength={64}
              autoComplete="organization"
              placeholder="acme-support"
            />
            <p className="mt-1 text-xs text-ink-soft/70">
              Only needed when the same email belongs to more than one
              organization.
            </p>
          </div>
        )}

        <button type="submit" className={`${buttonPrimary} w-full`} disabled={pending}>
          {pending
            ? registering
              ? "Creating organization…"
              : "Signing in…"
            : registering
              ? "Create organization"
              : "Sign in"}
        </button>

        {error && (
          <p
            role="alert"
            className="rounded-lg border border-red-400/40 bg-red-400/10 px-3 py-2 text-xs text-red-400"
          >
            {error}
          </p>
        )}
      </form>

      <p className="mt-8 text-xs text-ink-soft/70">
        No account yet? Choose <span className="text-ink-soft">Create organization</span>{" "}
        — open signup is a self-hosted default and gets gated before hosted
        multi-tenant use.
      </p>
    </main>
  );
}
