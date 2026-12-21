/**
 * Typed client for the TriageDesk API (Week 1 + Week 2 surface).
 *
 * Every call sends `credentials: "include"` because the session lives in an
 * httpOnly `td_session` cookie set by the API origin. Tokens are never read or
 * stored by JavaScript; there is nothing in localStorage/sessionStorage.
 *
 * `request()` also accepts a `FormData` body (KB file upload): the browser must
 * own the `Content-Type` header so it can append the multipart boundary.
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export const API_BASE_URL = API_URL;

// --------------------------------------------------------------------------- //
// types (mirror backend/app/domain/schemas.py)
// --------------------------------------------------------------------------- //
export type UserRole = "owner" | "agent" | "requester";

/**
 * Capability keys, mirrored from `backend/app/services/policy.py` (the single source
 * of truth). Owners toggle grants; this union never invents names the API can reject.
 */
export type Capability =
  | "ticket:view"
  | "ticket:view_own"
  | "ticket:create"
  | "ticket:reply"
  | "ticket:internal_note"
  | "ticket:update"
  | "ticket:assign"
  | "ticket:reroute"
  | "ticket:close"
  | "suggestion:generate"
  | "suggestion:accept"
  | "suggestion:reject"
  | "escalation:create"
  | "escalation:manage"
  | "kb:read"
  | "kb:read_restricted"
  | "kb:ingest"
  | "kb:delete"
  | "analytics:view"
  | "analytics:view_org"
  | "admin:org"
  | "admin:users"
  | "admin:departments"
  | "admin:routing"
  | "admin:models"
  | "admin:access"
  | "admin:audit";

/** ABAC scope of the current session; `null` fields mean "not resolved yet". */
export type Scope = {
  all_departments: boolean;
  department_ids: string[];
  lead_department_ids: string[];
  knowledge_mode: "all" | "departments";
  knowledge_department_ids: string[];
};

export type TicketStatus =
  | "new"
  | "open"
  | "pending"
  | "resolved"
  | "closed"
  | "escalated";

export type TicketPriority = "low" | "normal" | "high" | "urgent";

export type TicketChannel = "web" | "email" | "api";

export type Organization = {
  id: string;
  name: string;
  slug: string;
  plan: string;
};

export type User = {
  id: string;
  org_id: string;
  email: string;
  name: string;
  locale: string;
  role: UserRole;
  active: boolean;
  created_at: string;
};

export type Session = {
  user: User;
  org: Organization;
  capabilities: Capability[];
  scope: Scope;
};

/** Row shape returned by `GET /tickets`. */
export type Ticket = {
  id: string;
  subject: string;
  body: string;
  status: TicketStatus;
  channel: TicketChannel;
  team: string | null;
  confidence: number | null;
  created_at: string;
};

export type Message = {
  id: string;
  ticket_id: string;
  author_id: string | null;
  role: UserRole;
  body: string;
  is_internal: boolean;
  created_at: string;
};

export type RoutingInfo = {
  model: string;
  predicted_team: string | null;
  confidence: number | null;
  created_at: string;
};

/** `GET /tickets/{id}` — messages are already visibility-filtered by the API. */
export type TicketDetail = Ticket & {
  priority: TicketPriority | null;
  requester_id: string | null;
  assignee_id: string | null;
  team_id: string | null;
  language: string | null;
  resolved_at: string | null;
  messages: Message[];
  routing: RoutingInfo | null;
  /** Week 4: drafts for this ticket, newest first. */
  suggestions: Suggestion[];
  /** Week 5: accept/edit/reject events, newest first. */
  feedback: FeedbackEntry[];
};

export type Team = {
  id: string;
  org_id: string;
  name: string;
  description: string;
  keywords: string[];
  active: boolean;
  department_id: string | null;
};

export type RegisterInput = {
  orgName: string;
  email: string;
  password: string;
  name?: string;
};

export type LoginInput = {
  email: string;
  password: string;
  /** Only needed when one email belongs to several organizations. */
  orgSlug?: string;
};

export type TicketListParams = {
  status?: TicketStatus;
  teamId?: string;
  assigneeId?: string;
  unassigned?: boolean;
  limit?: number;
};

export type TicketCreateInput = {
  subject: string;
  body: string;
  channel?: TicketChannel;
};

export type TicketPatch = {
  status?: TicketStatus;
  priority?: TicketPriority | null;
  team_id?: string | null;
  assignee_id?: string | null;
};

export type MessageCreateInput = {
  body: string;
  is_internal?: boolean;
};

// --------------------------------------------------------------------------- //
// knowledge base (mirror backend/app/domain/schemas.py "knowledge base")
// --------------------------------------------------------------------------- //
export type KbSourceType = "text" | "markdown" | "pdf" | "html";

export type KbDocumentStatus = "pending" | "ready" | "failed";

/** Row shape returned by `GET /kb/documents`. */
export type KbDocument = {
  id: string;
  title: string;
  /** Backend stores this as a plain string; known values are `KbSourceType`. */
  source_type: string;
  source_url: string | null;
  product: string | null;
  version: string | null;
  locale: string;
  status: KbDocumentStatus;
  content_hash: string | null;
  updated_at: string;
  chunk_count: number;
};

/** `POST /kb/documents`, `/kb/documents/upload`, `/kb/sources`. */
export type KbIngestResult = {
  document_id: string;
  chunk_count: number;
  embedding_model: string;
  dimensions: number;
  status: KbDocumentStatus;
  source_type: KbSourceType;
  /** True when an identical document already existed and nothing was written. */
  reused: boolean;
};

/** `POST /kb/documents/{id}/reindex`. */
export type KbReindexResult = {
  document_id: string;
  chunk_count: number;
  embedding_model: string;
  dimensions: number;
};

/** One fused retrieval result from `POST /kb/search`. */
export type KbSearchHit = {
  chunk_id: string;
  /** Reciprocal Rank Fusion score — small numbers, not a probability. */
  score: number;
  text: string;
  document_id: string | null;
  document_title: string | null;
  section_path: string | null;
  chunk_index: number | null;
  vector_score: number | null;
  text_score: number | null;
};

export type KbDocumentListParams = {
  status?: KbDocumentStatus;
  limit?: number;
};

export type KbTextIngestInput = {
  title: string;
  content: string;
  sourceUrl?: string | null;
  product?: string | null;
  version?: string | null;
  locale?: string;
};

export type KbUploadInput = {
  file: File;
  title?: string | null;
  product?: string | null;
  version?: string | null;
  locale?: string;
};

export type KbUrlIngestInput = {
  url: string;
  title?: string | null;
  product?: string | null;
  version?: string | null;
  locale?: string;
};

export type KbSearchInput = {
  query: string;
  topK?: number;
  maxPerDocument?: number;
  product?: string | null;
  version?: string | null;
  locale?: string | null;
};

// --------------------------------------------------------------------------- //
// errors
// --------------------------------------------------------------------------- //
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }

  /** True only for `401`. A dead API is status 0 and surfaces as an error. */
  get isUnauthenticated(): boolean {
    return this.status === 401;
  }
}

type ApiFieldError = { msg?: unknown; loc?: unknown };

function extractDetail(payload: unknown): string | null {
  if (payload === null || typeof payload !== "object") return null;

  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === "string") return detail;

  // Structured errors (e.g. unknown department ids) carry `{ message, ... }`.
  if (detail !== null && typeof detail === "object" && !Array.isArray(detail)) {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === "string") return message;
  }

  // FastAPI validation errors: [{ type, loc, msg, input }]
  if (Array.isArray(detail)) {
    const messages = (detail as ApiFieldError[])
      .map((item) => (typeof item.msg === "string" ? item.msg : null))
      .filter((msg): msg is string => Boolean(msg));
    if (messages.length > 0) return messages.join(" · ");
  }

  return null;
}

// --------------------------------------------------------------------------- //
// transport
// --------------------------------------------------------------------------- //
type ApiRequestInit = Omit<RequestInit, "body"> & { body?: unknown };

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

async function request<T>(path: string, init: ApiRequestInit = {}): Promise<T> {
  const { body, headers, ...rest } = init;
  const finalHeaders = new Headers(headers);
  let payload: BodyInit | undefined;

  if (body !== undefined) {
    if (typeof FormData !== "undefined" && body instanceof FormData) {
      // Never set Content-Type here: the browser appends the multipart boundary.
      payload = body;
    } else {
      finalHeaders.set("Content-Type", "application/json");
      payload = JSON.stringify(body);
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...rest,
      body: payload,
      headers: finalHeaders,
      credentials: "include",
      cache: "no-store",
    });
  } catch {
    throw new ApiError(
      `Cannot reach the TriageDesk API at ${API_URL}. Is the backend running?`,
      0,
    );
  }

  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!response.ok) {
    const message =
      extractDetail(data) ?? `Request failed with status ${response.status}`;
    throw new ApiError(message, response.status, data);
  }

  return (data ?? undefined) as T;
}

// --------------------------------------------------------------------------- //
// auth
// --------------------------------------------------------------------------- //
export function register(input: RegisterInput) {
  return request<Session>("/api/v1/auth/register", {
    method: "POST",
    body: {
      org_name: input.orgName,
      email: input.email,
      password: input.password,
      name: input.name ?? "",
    },
  });
}

export function login(input: LoginInput) {
  return request<Session>("/api/v1/auth/login", {
    method: "POST",
    body: {
      email: input.email,
      password: input.password,
      org_slug: input.orgSlug ?? null,
    },
  });
}

export function logout() {
  return request<void>("/api/v1/auth/logout", { method: "POST" });
}

export function me() {
  return request<Session>("/api/v1/me");
}

// --------------------------------------------------------------------------- //
// tickets
// --------------------------------------------------------------------------- //
export function listTickets(params: TicketListParams = {}) {
  const query = buildQuery({
    status: params.status,
    team_id: params.teamId,
    assignee_id: params.assigneeId,
    unassigned: params.unassigned ? "true" : undefined,
    limit: params.limit,
  });
  return request<Ticket[]>(`/api/v1/tickets${query}`);
}

export function createTicket(input: TicketCreateInput) {
  return request<TicketDetail>("/api/v1/tickets", {
    method: "POST",
    body: {
      subject: input.subject,
      body: input.body,
      channel: input.channel ?? "web",
    },
  });
}

export function getTicket(ticketId: string) {
  return request<TicketDetail>(`/api/v1/tickets/${ticketId}`);
}

export function patchTicket(ticketId: string, patch: TicketPatch) {
  return request<TicketDetail>(`/api/v1/tickets/${ticketId}`, {
    method: "PATCH",
    body: patch,
  });
}

/** Take an unassigned ticket. Rejects with a 409 `ApiError` when someone else got it first. */
export function claimTicket(ticketId: string) {
  return request<TicketDetail>(`/api/v1/tickets/${ticketId}/claim`, {
    method: "POST",
  });
}

export function addMessage(ticketId: string, input: MessageCreateInput) {
  return request<Message>(`/api/v1/tickets/${ticketId}/messages`, {
    method: "POST",
    body: {
      body: input.body,
      is_internal: input.is_internal ?? false,
    },
  });
}

// --------------------------------------------------------------------------- //
// reference data
// --------------------------------------------------------------------------- //
export function listTeams() {
  return request<Team[]>("/api/v1/teams");
}

// --------------------------------------------------------------------------- //
// knowledge base — owner/agent only on the API (requester -> 403)
// --------------------------------------------------------------------------- //
export function listKbDocuments(params: KbDocumentListParams = {}) {
  const query = buildQuery({ status: params.status, limit: params.limit });
  return request<KbDocument[]>(`/api/v1/kb/documents${query}`);
}

/** JSON paste path: Markdown/plain text body with client-supplied metadata. */
export function ingestKbText(input: KbTextIngestInput) {
  return request<KbIngestResult>("/api/v1/kb/documents", {
    method: "POST",
    body: {
      title: input.title,
      content: input.content,
      source_url: input.sourceUrl ?? null,
      product: input.product ?? null,
      version: input.version ?? null,
      locale: input.locale ?? "en",
    },
  });
}

/** Multipart upload (PDF/MD/TXT/HTML); the API caps bodies at 20 MB. */
export function uploadKbDocument(input: KbUploadInput) {
  const form = new FormData();
  form.set("file", input.file);
  if (input.title) form.set("title", input.title);
  if (input.product) form.set("product", input.product);
  if (input.version) form.set("version", input.version);
  form.set("locale", input.locale ?? "en");

  return request<KbIngestResult>("/api/v1/kb/documents/upload", {
    method: "POST",
    body: form,
  });
}

/** Single public `http(s)` documentation page. No crawling, no JS rendering. */
export function ingestKbUrl(input: KbUrlIngestInput) {
  return request<KbIngestResult>("/api/v1/kb/sources", {
    method: "POST",
    body: {
      url: input.url,
      title: input.title || null,
      product: input.product || null,
      version: input.version || null,
      locale: input.locale ?? "en",
    },
  });
}

export function reindexKbDocument(documentId: string) {
  return request<KbReindexResult>(`/api/v1/kb/documents/${documentId}/reindex`, {
    method: "POST",
  });
}

/** `POST /kb/documents/reindex-all` — owner-only (§8.5). */
export type KbReindexAllResult = {
  documents: number;
  chunks: number;
  embedding_model: string | null;
  failed: number;
};

export function reindexAllKb() {
  return request<KbReindexAllResult>("/api/v1/kb/documents/reindex-all", {
    method: "POST",
  });
}

/** Hybrid retrieval debug surface: pgvector + FTS → RRF, filters in SQL. */
export function searchKb(input: KbSearchInput) {
  return request<KbSearchHit[]>("/api/v1/kb/search", {
    method: "POST",
    body: {
      query: input.query,
      top_k: input.topK ?? 8,
      max_per_document: input.maxPerDocument ?? 3,
      product: input.product || null,
      version: input.version || null,
      locale: input.locale || null,
    },
  });
}

// --------------------------------------------------------------------------- //
// AI suggestions (Week 4) — owner/agent only on the API
// --------------------------------------------------------------------------- //
export type SuggestionStatus = "pending" | "accepted" | "rejected" | "escalated";

/** Progress stages the SSE stream emits before the final suggestion. */
export type SuggestionStage = "retrieving" | "generating" | "validating";

export type RejectReason =
  | "inaccurate"
  | "unsupported"
  | "too_vague"
  | "wrong_tone"
  | "wrong_team"
  | "missing_context"
  | "policy_risk"
  | "other";

export type FeedbackAction = "accept" | "edit" | "reject";

/** A recorded agent decision about a draft — the feedback loop's raw signal. */
export type FeedbackEntry = {
  id: string;
  ticket_id: string;
  suggestion_id: string | null;
  actor_id: string | null;
  action: FeedbackAction;
  reason_code: string | null;
  comment: string | null;
  created_at: string;
};

export type Suggestion = {
  id: string;
  status: SuggestionStatus;
  /** Null when the gate refused: insufficient context or unsupported claims. */
  answer: string | null;
  edited_answer: string | null;
  /** Chunk ids the answer cites; empty when the gate refused. */
  citations: string[];
  confidence: number | null;
  /**
   * Probability the answer is supported by the retrieved context (0–1).
   * Null on a refusal means nothing was retrieved; set on a refusal means the
   * draft existed but failed the groundedness gate.
   */
  groundedness: number | null;
  model: string | null;
  accepted_by: string | null;
  created_at: string;
};

export type SuggestionAcceptInput = {
  /** Agent's edited answer; omit to accept verbatim. */
  answer?: string;
};

export type SuggestionRejectInput = {
  reasonCode: RejectReason;
  comment?: string;
};

/** Non-streaming generation. Prefer `streamSuggestion` for the UI. */
export function generateSuggestion(ticketId: string) {
  return request<Suggestion>(`/api/v1/tickets/${ticketId}/suggestions`, {
    method: "POST",
    body: {},
  });
}

export function acceptSuggestion(
  suggestionId: string,
  input: SuggestionAcceptInput = {},
) {
  return request<Suggestion>(`/api/v1/suggestions/${suggestionId}/accept`, {
    method: "POST",
    body: { answer: input.answer ?? null },
  });
}

export function rejectSuggestion(
  suggestionId: string,
  input: SuggestionRejectInput,
) {
  return request<Suggestion>(`/api/v1/suggestions/${suggestionId}/reject`, {
    method: "POST",
    body: {
      reason_code: input.reasonCode,
      comment: input.comment || null,
    },
  });
}

/**
 * Streaming generation over Server-Sent Events.
 *
 * `request()` cannot be reused: it JSON-parses the body, while this endpoint
 * sends `text/event-stream`. `onStage` fires for each progress event so the UI
 * can show "retrieving / generating / validating" instead of a blank wait.
 */
export async function streamSuggestion(
  ticketId: string,
  options: {
    onStage?: (stage: SuggestionStage) => void;
    signal?: AbortSignal;
  } = {},
): Promise<Suggestion> {
  const response = await fetch(
    `${API_URL}/api/v1/tickets/${ticketId}/suggestions?stream=true`,
    {
      method: "POST",
      credentials: "include",
      headers: { Accept: "text/event-stream" },
      signal: options.signal,
    },
  );

  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new ApiError(detail || response.statusText, response.status);
  }
  if (!response.body) {
    throw new ApiError("The stream could not be opened.", 0);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final: Suggestion | null = null;

  // Parse `event:`/`data:` frames as they arrive; a frame ends at a blank line.
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let split: number;
    while ((split = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);

      let event = "message";
      const dataLines: string[] = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length === 0) continue;

      const payloadText = dataLines.join("\n");
      if (event === "status") {
        const stage = parseStage(payloadText);
        if (stage) options.onStage?.(stage);
      } else if (event === "suggestion") {
        final = JSON.parse(payloadText) as Suggestion;
      } else if (event === "error") {
        throw new ApiError(payloadText, 0);
      }
    }
  }

  if (!final) {
    throw new ApiError("The stream ended without a suggestion.", 0);
  }
  return final;
}

function parseStage(raw: string): SuggestionStage | null {
  try {
    const parsed: unknown = JSON.parse(raw);
    const stage =
      typeof parsed === "string"
        ? parsed
        : typeof parsed === "object" && parsed !== null && "stage" in parsed
          ? String((parsed as { stage: unknown }).stage)
          : null;
    return stage === "retrieving" ||
      stage === "generating" ||
      stage === "validating"
      ? stage
      : null;
  } catch {
    // Some servers send the stage as a bare string rather than JSON.
    const bare = raw.replace(/^"|"$/g, "");
    return bare === "retrieving" || bare === "generating" || bare === "validating"
      ? bare
      : null;
  }
}

// --------------------------------------------------------------------------- //
// analytics — routing health (PLAN.md §5.3, §12)
// --------------------------------------------------------------------------- //
/**
 * Which threshold band a prediction landed in:
 * `auto` (confident), `review` (route but flag), `human` (triage queue).
 */
export type RoutingBand = "auto" | "review" | "human";

export type RoutingAnalyticsByTeam = {
  team: string;
  count: number;
  avg_confidence: number | null;
};

export type RoutingAnalytics = {
  total: number;
  /** Counts per band; the three sum to `total`. */
  bands: Record<RoutingBand, number>;
  /** Share of decisions that did not auto-route (0–1). */
  low_confidence_rate: number;
  /** Null when no decision in the window carried a confidence. */
  avg_confidence: number | null;
  p95_latency_ms: number | null;
  total_cost_usd: number;
  cost_per_1k: number;
  by_team: RoutingAnalyticsByTeam[];
  window: { from: string | null; to: string | null };
};

export type RoutingAnalyticsParams = {
  /** ISO timestamp; omit for no lower bound. */
  from?: string;
  /** ISO timestamp; omit for no upper bound. */
  to?: string;
};

/** Owner/agent only on the API (requester -> 403). */
export function getRoutingAnalytics(params: RoutingAnalyticsParams = {}) {
  const query = buildQuery({ from: params.from, to: params.to });
  return request<RoutingAnalytics>(`/api/v1/analytics/routing${query}`);
}

// --------------------------------------------------------------------------- //
// Week 5 — related tickets, escalation handoff, cost ledger
// --------------------------------------------------------------------------- //

/**
 * A ticket the current one resembles. `verified` distinguishes "the Decision
 * model agreed this is the same underlying problem" from "the embedding is
 * merely close" — lexical neighbours like "payment failed" and "payment
 * refunded" look alike but are operationally different.
 */
export type RelatedTicket = {
  ticket_id: string;
  subject: string;
  status: string;
  /** Cosine similarity against the current ticket (0–1). */
  similarity: number;
  verified: boolean;
  /** How the earlier ticket was resolved; resolved tickets only. */
  prior_resolution: string | null;
  citations: string[];
  resolved_at: string | null;
};

export type RelatedTicketsParams = {
  limit?: number;
  /** `all` searches open and resolved; the API defaults to both. */
  status?: "open" | "resolved" | "all";
};

/** Owner/agent only. Never auto-closes or merges — it only informs. */
export function getRelatedTickets(
  ticketId: string,
  params: RelatedTicketsParams = {},
) {
  const query = buildQuery({ limit: params.limit, status: params.status });
  return request<RelatedTicket[]>(`/api/v1/tickets/${ticketId}/related${query}`);
}

export type EscalationReason =
  | "insufficient_context"
  | "low_confidence"
  | "policy_risk"
  | "customer_request"
  | "complex_case"
  | "other";

export type EscalationInput = {
  reason: EscalationReason;
  /** Extra context for the handoff summary. */
  note?: string;
};

export type Escalation = {
  id: string;
  ticket_id: string;
  reason: EscalationReason;
  /** Latest routing confidence for the ticket; null when unrouted. */
  confidence: number | null;
  assigned_to: string | null;
  sla_due_at: string | null;
  created_at: string;
  /** Agent-facing handoff, also persisted as an internal message. */
  summary: string;
};

/** Wire shape: the row nests under `escalation`, the summary sits beside it. */
type EscalateWire = {
  escalation: Omit<Escalation, "summary">;
  summary: string;
};

/** Owner/agent only. Sets the ticket status to `escalated`. */
export function escalateTicket(
  ticketId: string,
  input: EscalationInput,
): Promise<Escalation> {
  return request<EscalateWire>(`/api/v1/tickets/${ticketId}/escalate`, {
    method: "POST",
    body: { reason: input.reason, note: input.note || null },
  }).then((wire) => ({ ...wire.escalation, summary: wire.summary }));
}

/** Escalation row without the summary (which is an internal ticket message). */
export type EscalationRecord = Omit<Escalation, "summary">;

/** Owner/agent only. Latest escalation for a ticket (reason, SLA, confidence). */
export function getEscalation(ticketId: string) {
  return request<EscalationRecord>(`/api/v1/tickets/${ticketId}/escalation`);
}

/** One row of a cost breakdown, keyed by `purpose` or by `model`. */
export type CostBreakdownRow = {
  /** Purpose tag or model id, as recorded in `model_calls`. */
  label: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
};

export type CostAnalytics = {
  total_cost_usd: number;
  total_calls: number;
  tickets_with_calls: number;
  /** Null, not 0, when the window has no model calls. */
  cost_per_ticket: number | null;
  by_purpose: CostBreakdownRow[];
  by_model: CostBreakdownRow[];
  window: { from: string | null; to: string | null };
};

/** Owner/agent only on the API (requester -> 403). */
export function getCostAnalytics(params: RoutingAnalyticsParams = {}) {
  const query = buildQuery({ from: params.from, to: params.to });
  return request<CostAnalytics>(`/api/v1/analytics/costs${query}`);
}

export type FeedbackBreakdownRow = { label: string; count: number };

export type FeedbackWeekRow = {
  week: string;
  accept: number;
  edit: number;
  reject: number;
};

export type FeedbackAnalytics = {
  total: number;
  accept: number;
  edit: number;
  reject: number;
  /** Null when total == 0. */
  accept_rate: number | null;
  /** Null when total == 0. */
  edit_rate: number | null;
  /** Null when total == 0. */
  reject_rate: number | null;
  /** Rejects only, count desc. */
  by_reason_code: FeedbackBreakdownRow[];
  /** Week = ISO Monday date, ascending. */
  weekly: FeedbackWeekRow[];
  window: { from: string | null; to: string | null };
};

/** Owner/agent only on the API (requester -> 403). */
export function getFeedbackAnalytics(params: RoutingAnalyticsParams = {}) {
  const query = buildQuery({ from: params.from, to: params.to });
  return request<FeedbackAnalytics>(`/api/v1/analytics/feedback${query}`);
}

export type AnalyticsSummary = {
  total_tickets: number;
  ai_tickets: number;
  /** 0–1; null when the window holds no tickets. */
  deflection_rate: number | null;
  /** 0–1; null when no ticket was AI-touched. */
  containment_rate: number | null;
  human_touch_rate: number | null;
  /** Median seconds to the first public agent reply; null when none. */
  time_to_first_response: number | null;
  /** Not tracked yet: always null until a CSAT model exists. */
  csat: number | null;
  /** Not tracked yet: always null until reopen tracking exists. */
  reopen_rate: number | null;
  window: { from: string | null; to: string | null };
};

/** Owner/agent only on the API (requester -> 403). */
export function getAnalyticsSummary(params: RoutingAnalyticsParams = {}) {
  const query = buildQuery({ from: params.from, to: params.to });
  return request<AnalyticsSummary>(`/api/v1/analytics/summary${query}`);
}

export function getHealth() {
  return request<{ status: string; app: string; version: string; env: string }>(
    "/api/v1/health",
  );
}

// --------------------------------------------------------------------------- //
// access model — People + Access admin (Phase 2)
// --------------------------------------------------------------------------- //
export type AdminUserDepartment = {
  id: string;
  name: string;
  is_lead: boolean;
};

export type AdminUserProfileSummary = {
  all_departments: boolean;
  knowledge_mode: "all" | "departments";
  suggestion_accept_threshold: number;
  max_daily_suggestions: number | null;
};

export type AdminUser = User & {
  departments: AdminUserDepartment[];
  profile: AdminUserProfileSummary;
};

export type AdminUserCreateInput = {
  email: string;
  password: string;
  name?: string;
  role?: UserRole;
};

export type AdminUserUpdate = {
  name?: string;
  role?: UserRole;
  active?: boolean;
};

export type AgentProfileDepartment = {
  id: string;
  name: string;
  is_lead: boolean;
};

export type CapabilityEffect = "grant" | "deny";

/** `GET /admin/users/{id}/profile` — merged role, scope, overrides, guards. */
export type AgentProfile = {
  user_id: string;
  org_id: string;
  email: string;
  name: string;
  role: UserRole;
  active: boolean;
  departments: AgentProfileDepartment[];
  all_departments: boolean;
  knowledge_mode: "all" | "departments";
  knowledge_department_ids: string[];
  overrides: Record<string, CapabilityEffect>;
  suggestion_accept_threshold: number;
  max_daily_suggestions: number | null;
  notes: string;
  /** Capabilities the role grants before per-user overrides. */
  role_capabilities: string[];
};

export type AgentProfileUpdateInput = {
  role?: UserRole;
  departments: Array<{ department_id: string; is_lead: boolean }>;
  all_departments: boolean;
  knowledge_mode: "all" | "departments";
  knowledge_department_ids: string[];
  overrides: Record<string, CapabilityEffect>;
  suggestion_accept_threshold: number;
  max_daily_suggestions: number | null;
  notes: string;
};

export type UserPreview = {
  tickets_visible: number;
  documents_visible: number;
  capabilities: string[];
};

export type CapabilityRead = {
  key: string;
  label: string;
  group: string;
};

export type RolePreset = {
  role: string;
  capabilities: Capability[];
  updated_at: string | null;
  updated_by: string | null;
};

export type RolesResponse = {
  presets: RolePreset[];
  defaults: Record<string, Capability[]>;
  catalog: CapabilityRead[];
};

export type DepartmentCounts = {
  children: number;
  teams: number;
  tickets: number;
  documents: number;
  members: number;
};

export type DepartmentNode = {
  id: string;
  org_id: string;
  parent_id: string | null;
  name: string;
  slug: string;
  description: string;
  active: boolean;
  created_at: string;
  counts: DepartmentCounts;
  children: DepartmentNode[];
};

/** Owner-only (`admin:users`). */
export function listAdminUsers() {
  return request<{ items: AdminUser[] }>("/api/v1/admin/users");
}

export function createAdminUser(input: AdminUserCreateInput) {
  return request<AdminUser>("/api/v1/admin/users", {
    method: "POST",
    body: {
      email: input.email,
      password: input.password,
      name: input.name ?? "",
      role: input.role ?? "requester",
    },
  });
}

export function updateAdminUser(userId: string, patch: AdminUserUpdate) {
  return request<AdminUser>(`/api/v1/admin/users/${userId}`, {
    method: "PATCH",
    body: patch,
  });
}

export function getAgentProfile(userId: string) {
  return request<AgentProfile>(`/api/v1/admin/users/${userId}/profile`);
}

export function updateAgentProfile(
  userId: string,
  input: AgentProfileUpdateInput,
) {
  return request<AgentProfile>(`/api/v1/admin/users/${userId}/profile`, {
    method: "PUT",
    body: {
      role: input.role,
      departments: input.departments.map((row) => ({
        department_id: row.department_id,
        is_lead: row.is_lead,
      })),
      all_departments: input.all_departments,
      knowledge_mode: input.knowledge_mode,
      knowledge_department_ids: input.knowledge_department_ids,
      overrides: input.overrides,
      suggestion_accept_threshold: input.suggestion_accept_threshold,
      max_daily_suggestions: input.max_daily_suggestions,
      notes: input.notes,
    },
  });
}

export function getUserPreview(userId: string) {
  return request<UserPreview>(`/api/v1/admin/users/${userId}/preview`);
}

/** Owner-only (`admin:access`). */
export function getRoles() {
  return request<RolesResponse>("/api/v1/admin/roles");
}

export function updateRolePreset(role: string, capabilities: Capability[]) {
  return request<RolePreset>(`/api/v1/admin/roles/${role}`, {
    method: "PATCH",
    body: { capabilities },
  });
}

export function resetRolePresets() {
  return request<RolesResponse>("/api/v1/admin/roles/reset", {
    method: "POST",
  });
}

/** Full department tree (including archived nodes) for admin screens. */
export function listAdminDepartments() {
  return request<DepartmentNode[]>(
    "/api/v1/admin/departments?include_inactive=true",
  );
}

export type DepartmentCreateInput = {
  name: string;
  parent_id?: string | null;
  description?: string;
  active?: boolean;
};

export type DepartmentUpdateInput = {
  name?: string;
  parent_id?: string | null;
  description?: string;
  active?: boolean;
};

export type DepartmentMember = {
  user_id: string;
  is_lead: boolean;
  name: string;
  email: string;
  role: UserRole;
};

export function createDepartment(input: DepartmentCreateInput) {
  return request<DepartmentNode>("/api/v1/admin/departments", {
    method: "POST",
    body: {
      name: input.name,
      parent_id: input.parent_id ?? null,
      description: input.description ?? "",
      active: input.active ?? true,
    },
  });
}

export function updateDepartment(
  departmentId: string,
  input: DepartmentUpdateInput,
) {
  return request<DepartmentNode>(`/api/v1/admin/departments/${departmentId}`, {
    method: "PATCH",
    body: input,
  });
}

export function deleteDepartment(departmentId: string) {
  return request<void>(`/api/v1/admin/departments/${departmentId}`, {
    method: "DELETE",
  });
}

export function listDepartmentMembers(departmentId: string) {
  return request<DepartmentMember[]>(
    `/api/v1/admin/departments/${departmentId}/members`,
  );
}

export function replaceDepartmentMembers(
  departmentId: string,
  members: Array<{ user_id: string; is_lead: boolean }>,
) {
  return request<DepartmentMember[]>(
    `/api/v1/admin/departments/${departmentId}/members`,
    {
      method: "PUT",
      body: { members },
    },
  );
}

// --------------------------------------------------------------------------- //
// Phase 4 - Routing teams (admin), Providers, Models, Bindings, Usage, Audit
// --------------------------------------------------------------------------- //

export type TeamInput = {
  name: string;
  description?: string;
  keywords?: string[];
  active?: boolean;
  department_id?: string | null;
};

export type TeamUpdateInput = Partial<TeamInput>;

export function listAdminTeams(includeInactive = true) {
  const query = includeInactive ? "?include_inactive=true" : "";
  return request<Team[]>(`/api/v1/admin/teams${query}`);
}

export function createTeam(input: TeamInput) {
  return request<Team>("/api/v1/admin/teams", {
    method: "POST",
    body: {
      name: input.name,
      description: input.description ?? "",
      keywords: input.keywords ?? [],
      active: input.active ?? true,
      department_id: input.department_id ?? null,
    },
  });
}

export function updateTeam(teamId: string, patch: TeamUpdateInput) {
  return request<Team>(`/api/v1/admin/teams/${teamId}`, {
    method: "PATCH",
    body: patch,
  });
}

export type ProviderKind =
  | "google"
  | "anthropic"
  | "openai"
  | "nvidia"
  | "azure_openai"
  | "openai_compatible"
  | "mistral";

export type ProviderStatus = "unverified" | "ok" | "error" | "disabled";

export type ProviderCredential = {
  id: string;
  org_id: string;
  kind: ProviderKind;
  label: string;
  base_url: string | null;
  has_key: boolean;
  last4: string | null;
  fingerprint: string | null;
  key_version: number;
  status: ProviderStatus;
  last_checked_at: string | null;
  last_error: string | null;
  extra: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type ModelPurpose =
  | "decision"
  | "generation"
  | "embedding"
  | "groundedness";

export type ModelOptionSource = "discovered" | "catalog" | "manual";

export type ModelOption = {
  id: string;
  label: string;
  purposes: ModelPurpose[];
  source: ModelOptionSource;
  context_window: number | null;
  dimensions: number | null;
};

export type ModelBinding = {
  purpose: ModelPurpose;
  model_id: string;
  params: Record<string, unknown>;
  fallback_purpose: string | null;
  fallback_model_id: string | null;
  input_price_per_mtok: number | null;
  output_price_per_mtok: number | null;
  active: boolean;
  credential: ProviderCredential | null;
  updated_at: string;
  /** True when an override or the code price table prices this model. */
  priced: boolean;
  /** False for decision/groundedness on chat models (§8.6). */
  calibrated: boolean;
};

export type BudgetState = {
  limit_usd: number;
  spent_usd: number;
  remaining_usd: number;
  percent_used: number;
  mode: string;
  exceeded: boolean;
  warning: boolean;
};

export type OverviewBudget = BudgetState & {
  unpriced_bindings: number;
};

export type OrgCounts = {
  people: number;
  departments: number;
  teams: number;
  documents: number;
};

export type AuditEntry = {
  id: string;
  org_id: string;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  entity: string;
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  metadata: Record<string, unknown>;
  created_at: string;
};

export type AuditPage = {
  items: AuditEntry[];
  next_cursor: string | null;
};

export type OverviewData = {
  org: Organization;
  budget: OverviewBudget;
  bindings: ModelBinding[];
  counts: OrgCounts;
  recent_audit: AuditEntry[];
  auto_triage: AutoTriageFlags;
};

export type UsageLine = {
  purpose: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  priced: boolean;
};

export type UsageData = {
  since: string;
  total_usd: number;
  unpriced_calls: number;
  lines: UsageLine[];
};

export type ProviderCredentialInput = {
  kind: ProviderKind;
  label: string;
  base_url?: string | null;
  api_key?: string | null;
};

export type ProviderCredentialUpdate = {
  label?: string;
  base_url?: string | null;
  /** Required to actually write `base_url` (including clearing it with null). */
  change_base_url?: boolean;
  /** null = unchanged, "" = clear, otherwise replace. */
  api_key?: string | null;
};

export type BindingInput = {
  credential_id: string;
  model_id: string;
  params?: Record<string, unknown>;
  fallback_credential_id?: string | null;
  fallback_model_id?: string | null;
  input_price_per_mtok?: number | null;
  output_price_per_mtok?: number | null;
};

export type ModelBindingTestResult = {
  purpose: ModelPurpose;
  model_id: string;
  provider: string;
  passed: boolean;
  latency_ms: number;
  detail: string | null;
  dimensions: number | null;
  model_id_returned: string | null;
};

export type EmbeddingImpact = {
  documents: number;
  tickets: number;
  old_model: string | null;
  active_model: string | null;
};

// Admin API functions
export function getOverview() {
  return request<OverviewData>("/api/v1/admin/overview");
}

/** Owner switches for new tickets: who routes, and who writes the draft. */
export type AutoTriageFlags = { routing: boolean; draft: boolean };

export function setAutoTriage(flags: AutoTriageFlags) {
  return request<AutoTriageFlags>("/api/v1/admin/auto-triage", {
    method: "PUT",
    body: flags,
  });
}

/** A configured model binding that cannot serve calls (`GET /admin/model-bindings/problems`). */
export type BindingProblem = {
  purpose: string;
  model_id: string;
  provider: string;
  reason: string;
};

export function listBindingProblems() {
  return request<BindingProblem[]>("/api/v1/admin/model-bindings/problems");
}

export function getUsage() {
  return request<UsageData>("/api/v1/admin/usage");
}

export function getBudget() {
  return request<BudgetState>("/api/v1/admin/budget");
}

export function listProviders() {
  return request<ProviderCredential[]>("/api/v1/admin/providers");
}

export function createProvider(input: ProviderCredentialInput) {
  return request<ProviderCredential>("/api/v1/admin/providers", {
    method: "POST",
    body: {
      kind: input.kind,
      label: input.label,
      base_url: input.base_url ?? null,
      api_key: input.api_key ?? null,
    },
  });
}

export function updateProvider(
  id: string,
  input: ProviderCredentialUpdate,
) {
  return request<ProviderCredential>(`/api/v1/admin/providers/${id}`, {
    method: "PATCH",
    body: input,
  });
}

export function deleteProvider(id: string) {
  return request<void>(`/api/v1/admin/providers/${id}`, {
    method: "DELETE",
  });
}

export function verifyProvider(id: string) {
  return request<ProviderCredential>(`/api/v1/admin/providers/${id}/verify`, {
    method: "POST",
  });
}

export function rotateProviderKeys() {
  return request<{ rotated: number }>("/api/v1/admin/providers/rotate-keys", {
    method: "POST",
  });
}

export function listModels(
  credentialId: string,
  purpose?: ModelPurpose,
  query?: string,
) {
  const qs = buildQuery({ purpose, q: query });
  return request<ModelOption[]>(
    `/api/v1/admin/providers/${credentialId}/models${qs}`,
  );
}

export function getModelCatalog(purpose?: ModelPurpose, query?: string) {
  const qs = buildQuery({ purpose, q: query });
  return request<ModelOption[]>(`/api/v1/admin/model-catalog${qs}`);
}

export function listBindings() {
  return request<ModelBinding[]>("/api/v1/admin/model-bindings");
}

export function updateBinding(purpose: ModelPurpose, input: BindingInput) {
  return request<ModelBinding>(`/api/v1/admin/model-bindings/${purpose}`, {
    method: "PUT",
    body: { purpose, ...input },
  });
}

export function deleteBinding(purpose: ModelPurpose) {
  return request<void>(`/api/v1/admin/model-bindings/${purpose}`, {
    method: "DELETE",
  });
}

export function testBinding(purpose: ModelPurpose) {
  return request<ModelBindingTestResult>(
    `/api/v1/admin/model-bindings/${purpose}/test`,
    { method: "POST" },
  );
}

export function getEmbeddingImpact() {
  return request<EmbeddingImpact>("/api/v1/admin/model-bindings/embedding/impact");
}

export function listAudit(params: {
  action?: string;
  entity?: string;
  since?: string;
  until?: string;
  cursor?: string;
  limit?: number;
} = {}) {
  const qs = buildQuery({
    action: params.action,
    entity: params.entity,
    since: params.since,
    until: params.until,
    cursor: params.cursor,
    limit: params.limit,
  });
  return request<AuditPage>(`/api/v1/admin/audit${qs}`);
}
