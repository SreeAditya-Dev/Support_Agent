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
  type Organization,
  type Session,
  type User,
} from "@/lib/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "error";

export type AuthContextValue = {
  status: AuthStatus;
  user: User | null;
  org: Organization | null;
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
  const [error, setError] = useState<string | null>(null);

  const setSession = useCallback((session: Session) => {
    setUser(session.user);
    setOrg(session.org);
    setError(null);
    setStatus("authenticated");
  }, []);

  const refresh = useCallback(async (): Promise<Session | null> => {
    try {
      const session = await fetchMe();
      setSession(session);
      return session;
    } catch (cause) {
      if (cause instanceof ApiError && cause.isUnauthenticated) {
        setUser(null);
        setOrg(null);
        setError(null);
        setStatus("unauthenticated");
        return null;
      }
      setError(messageFor(cause));
      setStatus("error");
      return null;
    }
  }, [setSession]);

  const signOut = useCallback(async () => {
    try {
      await logoutRequest();
    } catch {
      // The cookie may already be gone or the API may be down. Either way the
      // local view must stop claiming a session.
    } finally {
      setUser(null);
      setOrg(null);
      setError(null);
      setStatus("unauthenticated");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const value = useMemo<AuthContextValue>(
    () => ({ status, user, org, error, refresh, setSession, signOut }),
    [status, user, org, error, refresh, setSession, signOut],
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
