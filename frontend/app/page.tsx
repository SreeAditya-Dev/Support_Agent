import { TicketIntake } from "@/components/ticket-intake";

export default function Home() {
  return (
    <main className="mx-auto max-w-5xl px-6 py-14">
      <header className="mb-10">
        <p className="mb-2 text-xs font-medium tracking-[0.2em] text-primary uppercase">
          TriageDesk
        </p>
        <h1 className="mb-3 text-3xl font-semibold tracking-tight">
          AI first-line support desk
        </h1>
        <p className="max-w-2xl text-sm text-ink-soft">
          Routes each ticket to the right team with a calibrated confidence score,
          answers from your knowledge base with citations, and escalates only what
          it cannot solve.
        </p>
      </header>

      <TicketIntake />

      <footer className="mt-12 text-xs text-ink-soft">
        Week 0 scaffold — routing spike live. Auth, Postgres, and KB admin land in
        Weeks 1–2.
      </footer>
    </main>
  );
}
