// k6 load test for the agent-facing read paths (PLAN §9.3 / §14 Week 7).
//
// Target: ~50 requests/second in total, split between the ticket list and KB
// retrieval, with the PLAN §2.2 p95 targets as thresholds:
//   ticket list  p95 < 500 ms
//   retrieval    p95 < 200 ms
//
// Run against a local API started with the rate limiter off, otherwise the
// per-user model-spend limit (30/min) throttles the retrieval scenario and the
// numbers measure the limiter, not the service:
//   $env:RATE_LIMIT_ENABLED = "false"
//   backend\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
//   k6 run -e BASE_URL=http://localhost:8000 -e LOAD_EMAIL=agent@acme.test `
//          -e LOAD_PASSWORD=... backend/loadtest/tickets.k6.js
//
// Credentials come from the environment and are never written to this file.
// The demo tenant from `scripts/seed_demo.py` is the intended target: never a
// production tenant with real customer data.

import http from 'k6/http';
import { check, fail } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const EMAIL = __ENV.LOAD_EMAIL;
const PASSWORD = __ENV.LOAD_PASSWORD;
const ORG_SLUG = __ENV.LOAD_ORG_SLUG || '';

if (!EMAIL || !PASSWORD) {
  fail('set LOAD_EMAIL and LOAD_PASSWORD (demo tenant only)');
}

export const options = {
  scenarios: {
    ticket_list: {
      executor: 'constant-arrival-rate',
      rate: 35,
      timeUnit: '1s',
      duration: '2m',
      preAllocatedVUs: 20,
      maxVUs: 100,
      exec: 'ticketList',
    },
    kb_retrieval: {
      executor: 'constant-arrival-rate',
      rate: 15,
      timeUnit: '1s',
      duration: '2m',
      preAllocatedVUs: 10,
      maxVUs: 60,
      exec: 'kbRetrieval',
    },
  },
  thresholds: {
    'http_req_failed{scenario:ticket_list}': ['rate<0.01'],
    'http_req_failed{scenario:kb_retrieval}': ['rate<0.01'],
    'http_req_duration{scenario:ticket_list}': ['p(95)<500'],
    'http_req_duration{scenario:kb_retrieval}': ['p(95)<200'],
  },
};

// Each virtual user keeps its own cookie jar, so it logs in once on its first
// iteration and reuses the httpOnly session cookie afterwards.
function ensureLoggedIn() {
  if (__ITER > 0) return;
  const body = { email: EMAIL, password: PASSWORD };
  if (ORG_SLUG) body.org_slug = ORG_SLUG;
  const res = http.post(`${BASE_URL}/api/v1/auth/login`, JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json' },
    tags: { name: 'login' },
  });
  check(res, { 'login 200': (r) => r.status === 200 }) || fail(`login failed: ${res.status}`);
}

export function ticketList() {
  ensureLoggedIn();
  const res = http.get(`${BASE_URL}/api/v1/tickets?limit=25`, {
    tags: { name: 'tickets_list' },
  });
  check(res, { 'list 200': (r) => r.status === 200 });
}

export function kbRetrieval() {
  ensureLoggedIn();
  const res = http.post(
    `${BASE_URL}/api/v1/kb/search`,
    JSON.stringify({ query: 'how do I get a refund for a duplicate charge', top_k: 6 }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'kb_search' } },
  );
  check(res, { 'search 200': (r) => r.status === 200 });
}
