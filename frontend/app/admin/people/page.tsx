"use client";

import { PeopleDirectory } from "@/components/people-directory";

/**
 * People administration (plan §10.2). The admin layout already guards this
 * route with `admin:org` and provides the shell + tab bar.
 */
export default function AdminPeoplePage() {
  return <PeopleDirectory />;
}
