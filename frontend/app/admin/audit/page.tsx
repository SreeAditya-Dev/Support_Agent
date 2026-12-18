"use client";

import { AuditTable } from "@/components/audit-table";

/**
 * Audit log administration (plan §10.2). The admin layout already guards this
 * route with `admin:org`.
 */
export default function AdminAuditPage() {
  return <AuditTable />;
}
