"use client";

import { DepartmentTree } from "@/components/department-tree";

/**
 * Department administration (plan §10.2). The admin layout already guards this
 * route with `admin:org`.
 */
export default function AdminDepartmentsPage() {
  return <DepartmentTree />;
}
