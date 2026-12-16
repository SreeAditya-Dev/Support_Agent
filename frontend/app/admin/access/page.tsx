"use client";

import { PermissionMatrix } from "@/components/permission-matrix";

/**
 * Access administration (plan §10.2): role presets × capabilities only.
 * The admin layout already guards this route with `admin:org`.
 */
export default function AdminAccessPage() {
  return <PermissionMatrix />;
}
