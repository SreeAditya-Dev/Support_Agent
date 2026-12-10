import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend, Counter } from 'k6/metrics';

// --------------------------------------------------------------------------- //
// Custom metrics
// --------------------------------------------------------------------------- //
export const errorRate = new Rate('errors');
export const ticketListLatency = new Trend('ticket_list_latency');
export const kbSearchLatency = new Trend('kb_search_latency');
export const suggestionLatency = new Trend('suggestion_latency');
export const httpErrors = new Counter('http_errors');

// --------------------------------------------------------------------------- //
// Configuration
// --------------------------------------------------------------------------- //
const BASE_URL = __ENV.API_BASE_URL || 'http://localhost:8000';
const LOAD_TEST_EMAIL = __ENV.LOAD_TEST_EMAIL || 'agent@acme.test';
const LOAD_TEST_PASSWORD = __ENV.LOAD_TEST_PASSWORD || 'password';

// p95 latency targets (from PLAN.md §2.2)
const TARGETS = {
  TICKET_LIST_P95_MS: 500,    // routing band p95 < 500 ms
  KB_SEARCH_P95_MS: 200,      // retrieval p95 < 200 ms
  SUGGESTION_P95_MS: 5000,    // first AI draft p95 < 5 s
};

// --------------------------------------------------------------------------- //
// Options: 50 RPS on ticket list + 50 RPS on KB search
// --------------------------------------------------------------------------- //
export const options = {
  scenarios: {
    ticket_list: {
      executor: 'constant-arrival-rate',
      rate: 50,               // 50 iterations per second
      duration: '3m',
      preAllocatedVUs: 25,
      maxVUs: 100,
      tags: { endpoint: 'ticket_list' },
    },
    kb_search: {
      executor: 'constant-arrival-rate',
      rate: 50,               // 50 iterations per second
      duration: '3m',
      preAllocatedVUs: 25,
      maxVUs: 100,
      tags: { endpoint: 'kb_search' },
    },
    suggestion: {
      executor: 'constant-arrival-rate',
      rate: 1,                // ~1 RPS — graceful-degradation probe only
      duration: '3m',
      preAllocatedVUs: 2,
      maxVUs: 10,
      tags: { endpoint: 'suggestion' },
    },
  },
  thresholds: {
    // Ticket list p95 < 500 ms
    'ticket_list_latency{endpoint:ticket_list}:p(95)': [`< ${TARGETS.TICKET_LIST_P95_MS}`],
    // KB search p95 < 200 ms
    'kb_search_latency{endpoint:kb_search}:p(95)': [`< ${TARGETS.KB_SEARCH_P95_MS}`],
    // Error rate under 5 %
    errors: ['rate < 0.05'],
    // No hard failures (5xx) above 1 %
    http_errors: ['count < 50'],
  },
};

// --------------------------------------------------------------------------- //
// Setup: login as agent, create seed tickets so the list isn't empty
// --------------------------------------------------------------------------- //
export function setup() {
  // 1) Login as agent -> httpOnly td_session cookie
  const loginRes = http.post(`${BASE_URL}/auth/login`, JSON.stringify({
    email: LOAD_TEST_EMAIL,
    password: LOAD_TEST_PASSWORD,
  }), {
    headers: { 'Content-Type': 'application/json' },
  });

  const loginOk = check(loginRes, {
    'login status 200': (r) => r.status === 200,
    'login returns session cookie': (r) => r.headers['Set-Cookie'] != null,
  });

  if (!loginOk) {
    // Still return so VUs can attempt; individual checks will catch failures.
  }

  // Extract td_session cookie from Set-Cookie header(s)
  let sessionCookie = '';
  const setCookie = loginRes.headers['Set-Cookie'] || [];
  const cookieArray = Array.isArray(setCookie) ? setCookie : [setCookie];
  for (const c of cookieArray) {
    const match = c.match(/td_session=([^;]+)/);
    if (match) {
      sessionCookie = match[1];
      break;
    }
  }

  // 2) Create a few seed tickets via the API (agent role allowed)
  const seedBodies = [
    { subject: 'Load test seed: refund inquiry', body: 'I was charged twice for my October invoice and need a refund.', language: 'en' },
    { subject: 'Load test seed: login issue', body: 'I cannot log in after resetting my password. The reset link expired.', language: 'en' },
    { subject: 'Load test seed: API error', body: 'Our integration receives intermittent 500 errors from your REST API.', language: 'en' },
  ];

  const ticketIds = [];
  for (const b of seedBodies) {
    const createRes = http.post(`${BASE_URL}/api/v1/tickets`, JSON.stringify(b), {
      headers: {
        'Content-Type': 'application/json',
        Cookie: `td_session=${sessionCookie}`,
      },
    });
    const ok = check(createRes, {
      'seed ticket created': (r) => r.status === 201,
    });
    if (ok) {
      try {
        const body = JSON.parse(createRes.body);
        ticketIds.push(body.id);
      } catch (_) { /* ignore parse errors */ }
    }
  }

  // 3) Seed one KB document so search returns results (agent-only endpoint)
  const kbRes = http.post(`${BASE_URL}/api/v1/kb/documents`, JSON.stringify({
    title: 'Load test seed: Refund Policy',
    content: '# Refund Policy\n\nRefunds are processed within 5 business days. Duplicate charges are eligible for a full refund to the original payment method.',
    product: 'triagedesk',
    version: '1.0',
    tags: ['billing', 'refund'],
  }), {
    headers: {
      'Content-Type': 'application/json',
      Cookie: `td_session=${sessionCookie}`,
    },
  });
  check(kbRes, { 'seed KB document created': (r) => r.status === 201 || r.status === 200 });

  return {
    baseUrl: BASE_URL,
    cookie: `td_session=${sessionCookie}`,
    ticketIds,
  };
}

// --------------------------------------------------------------------------- //
// Teardown: best-effort cleanup (optional, keeps the demo tenant tidy)
// --------------------------------------------------------------------------- //
export function teardown(data) {
  // Nothing destructive: seed tickets remain as demo data.
  // In a CI ephemeral environment the org/branch is torn down separately.
}

// --------------------------------------------------------------------------- //
// VU 1: Ticket list — GET /api/v1/tickets (50 RPS)
// --------------------------------------------------------------------------- //
export function ticketList(data) {
  const res = http.get(`${data.baseUrl}/api/v1/tickets?limit=50`, {
    headers: { Cookie: data.cookie },
    tags: { endpoint: 'ticket_list' },
  });

  ticketListLatency.add(res.timings.duration, { endpoint: 'ticket_list' });

  const ok = check(res, {
    'ticket list status 200': (r) => r.status === 200,
    'ticket list returns array': (r) => {
      try { return Array.isArray(JSON.parse(r.body)); } catch (_) { return false; }
    },
    [`ticket list p95 < ${TARGETS.TICKET_LIST_P95_MS} ms`]: (r) => r.timings.duration < TARGETS.TICKET_LIST_P95_MS,
  });

  if (!ok) {
    errorRate.add(1, { endpoint: 'ticket_list' });
    httpErrors.add(1, { endpoint: 'ticket_list' });
  }
}

// --------------------------------------------------------------------------- //
// VU 2: KB search — POST /api/v1/kb/search (50 RPS)
// --------------------------------------------------------------------------- //
export function kbSearch(data) {
  const res = http.post(`${data.baseUrl}/api/v1/kb/search`, JSON.stringify({
    query: 'refund policy duplicate charge',
    top_k: 6,
  }), {
    headers: {
      'Content-Type': 'application/json',
      Cookie: data.cookie,
    },
    tags: { endpoint: 'kb_search' },
  });

  kbSearchLatency.add(res.timings.duration, { endpoint: 'kb_search' });

  const ok = check(res, {
    'kb search status 200': (r) => r.status === 200,
    'kb search returns hits': (r) => {
      try { return Array.isArray(JSON.parse(r.body)); } catch (_) { return false; }
    },
    [`kb search p95 < ${TARGETS.KB_SEARCH_P95_MS} ms`]: (r) => r.timings.duration < TARGETS.KB_SEARCH_P95_MS,
  });

  if (!ok) {
    errorRate.add(1, { endpoint: 'kb_search' });
    httpErrors.add(1, { endpoint: 'kb_search' });
  }
}

// --------------------------------------------------------------------------- //
// VU 3 (low rate): First AI draft — POST /api/v1/tickets/{id}/suggestions
// Runs at ~1 RPS to validate the < 5 s first-draft target without saturating
// the LLM providers. This is the graceful-degradation probe: if generation
// slows down or errors, ticket list + search should still serve traffic.
// --------------------------------------------------------------------------- //
export function firstDraft(data) {
  if (!data.ticketIds || data.ticketIds.length === 0) return;

  const ticketId = data.ticketIds[Math.floor(Math.random() * data.ticketIds.length)];
  const res = http.post(`${data.baseUrl}/api/v1/tickets/${ticketId}/suggestions`, JSON.stringify({}), {
    headers: {
      'Content-Type': 'application/json',
      Cookie: data.cookie,
    },
    tags: { endpoint: 'suggestion' },
  });

  suggestionLatency.add(res.timings.duration, { endpoint: 'suggestion' });

  const ok = check(res, {
    'suggestion status 200 or 202': (r) => r.status === 200 || r.status === 202,
    [`suggestion p95 < ${TARGETS.SUGGESTION_P95_MS} ms`]: (r) => r.timings.duration < TARGETS.SUGGESTION_P95_MS,
  });

  if (!ok) {
    errorRate.add(1, { endpoint: 'suggestion' });
    httpErrors.add(1, { endpoint: 'suggestion' });
  }
}
