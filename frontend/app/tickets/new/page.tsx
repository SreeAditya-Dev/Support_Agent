"use client";

import { RequireCapability } from "@/components/capability-gate";
import { TicketNew } from "@/components/ticket-new";

/** `/tickets/new` — the requester's dedicated "open a ticket" page. */
export default function NewTicketPage() {
  return (
    <RequireCapability
      cap="ticket:create"
      title="You cannot open tickets"
      description="Ask an owner to enable ticket creation for your account."
    >
      <TicketNew />
    </RequireCapability>
  );
}
