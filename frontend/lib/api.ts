const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type RouteResult = {
  team: string;
  confidence: number;
  needs_review: boolean;
  severity: number | null;
  churn_risk: number | null;
  in_scope: number | null;
  model: string;
  latency_ms: number;
  cost_usd: number;
};

export type Ticket = {
  id: string;
  subject: string;
  body: string;
  status: string;
  channel: string;
  team: string | null;
  confidence: number | null;
  created_at: string;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`API ${response.status}: ${await response.text()}`);
  }
  return (await response.json()) as T;
}

export function previewRoute(subject: string, body: string) {
  return request<RouteResult>("/api/v1/route/preview", {
    method: "POST",
    body: JSON.stringify({ subject, body }),
  });
}

export function createTicket(subject: string, body: string) {
  return request<Ticket>("/api/v1/tickets", {
    method: "POST",
    body: JSON.stringify({ subject, body, channel: "web" }),
  });
}

export function listTickets() {
  return request<Ticket[]>("/api/v1/tickets");
}

export function getHealth() {
  return request<{ status: string; app: string; version: string; env: string }>(
    "/api/v1/health",
  );
}
