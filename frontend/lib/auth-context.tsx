"use client";

/**
 * Session state for the whole app.
 *
 * The token is an httpOnly cookie owned by the API origin, so the only way to
 * know who you are is to ask `GET /me`. `refresh()` does that; a 401 means
 * "unauthenticated" (not an error), anything else is surfaced as `error`.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import {
  ApiError,
  logout as logoutRequest,
  me as fetchMe,
  type Capability,
  type Organization,
  type Scope,
  type Session,
  type User,
} from "@/lib/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "error";

export type AuthContextValue = {
  status: AuthStatus;
  user: User | null;
  org: Organization | null;
  /** Capabilities granted to the caller by the API. Empty when unauthenticated. */
  capabilities: Capability[];
  /** ABAC scope; `null` until a session resolves. */
  scope: Scope | null;
  /** True when the caller holds `capability`. Never the only authorization check. */
  can: (capability: Capability) => boolean;
  error: string | null;
  /** Re-read the session; returns the payload when authenticated. */
  refresh: () => Promise<Session | null>;
  /** Seed the provider after login/register (already sets the cookie). */
  setSession: (session: Session) => void;
  /** Clear the cookie and local state. Never throws. */
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function messageFor(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Could not reach the TriageDesk API.";
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [org, setOrg] = useState<Organization | null>(null);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [scope, setScope] = useState<Scope | null>(null);
  const [error, setError] = useState<string | null>(null);

  const setSession = useCallback((session: Session) => {
    setUser(session.user);
    setOrg(session.org);
    setCapabilities(session.capabilities);
    setScope(session.scope);
    setError(null);
    setStatus("authenticated");
  }, []);

  const clearSession = useCallback(() => {
    setUser(null);
    setOrg(null);
    setCapabilities([]);
    setScope(null);
    setError(null);
    setStatus("unauthenticated");
  }, []);

  const can = useCallback(
    (capability: Capability) => capabilities.includes(capability),
    [capabilities],
  );

  const refresh = useCallback(async (): Promise<Session | null> => {
    try {
      const session = await fetchMe();
      setSession(session);
      return session;
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        clearSession();
        return null;
      }
      setError(messageFor(cause));
      setStatus("error");
      return null;
    }
  }, [clearSession, setSession]);

  const signOut = useCallback(async () => {
    try {
      await logoutRequest();
    } catch {
      // The cookie may already be gone or the API may be down. Either way the
      // local view must stop claiming a session.
    } finally {
      clearSession();
    }
  }, [clearSession]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      org,
      capabilities,
      scope,
      can,
      error,
      refresh,
      setSession,
      signOut,
    }),
    [status, user, org, capabilities, scope, can, error, refresh, setSession, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (context === null) {
    throw new Error("useAuth must be used inside <AuthProvider>");
  }
  return context;
}

/** Convenience hook: true when the caller holds `capability`. UX only. */
export function useCan(capability: Capability): boolean {
  const { can } = useAuth();
  return can(capability);
}

/** The caller's effective ABAC scope, or `null` until the session resolves. */
export function useScope(): Scope | null {
  const { scope } = useAuth();
  return scope;
}
