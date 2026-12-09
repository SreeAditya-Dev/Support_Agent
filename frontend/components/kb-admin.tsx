"use client";

import { useCallback, useState } from "react";

import { KbDocuments } from "@/components/kb-documents";
import { KbIngest } from "@/components/kb-ingest";
import { KbSearch } from "@/components/kb-search";

/**
 * Week 2 knowledge-base admin screen: ingest, the document inventory, and the
 * retrieval debug search. The shell and the owner/agent route guard live above
 * it in `app/kb/page.tsx`.
 */
export function KbAdmin() {
  // Bumped after a successful ingest so the document list reloads.
  const [documentsToken, setDocumentsToken] = useState(0);

  const handleIngested = useCallback(() => {
    setDocumentsToken((token) => token + 1);
  }, []);

  return (
    <>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:items-start">
        <KbIngest onIngested={handleIngested} />
        <KbDocuments refreshToken={documentsToken} />
      </div>

      <div className="mt-6">
        <KbSearch />
      </div>
    </>
  );
}
