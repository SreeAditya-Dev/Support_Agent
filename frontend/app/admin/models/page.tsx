"use client";

import { AdminModels } from "@/components/admin-models";

/**
 * AI model administration (plan §10.2): bindings, provider credentials, and
 * monthly usage. The admin layout already guards this route with `admin:org`.
 */
export default function AdminModelsPage() {
  return <AdminModels />;
}
