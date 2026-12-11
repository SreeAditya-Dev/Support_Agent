import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/**
 * Loading placeholders shaped like the surfaces they replace, so layouts do
 * not jump when data arrives. Visible loading copy is never rendered; each
 * root only carries a screen-reader announcement.
 */

function ScreenReaderStatus({ label }: { label: string }) {
  return (
    <span role="status" className="sr-only">
      {label}
    </span>
  );
}

export function TicketListSkeleton({
  rows = 5,
  className,
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-2", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Loading tickets" />
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className="flex flex-col gap-2 rounded-xl border bg-muted/30 p-3"
        >
          <div className="flex items-center justify-between gap-3">
            <Skeleton className="h-4 w-3/5" />
            <Skeleton className="h-5 w-16 shrink-0 rounded-full" />
          </div>
          <Skeleton className="h-3 w-2/5" />
        </div>
      ))}
    </div>
  );
}

export function TicketDetailSkeleton({ className }: { className?: string }) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-5", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Loading ticket" />
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <Skeleton className="h-6 w-2/3" />
          <Skeleton className="h-4 w-1/2" />
        </div>
        <Skeleton className="h-6 w-20 shrink-0 rounded-full" />
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
      </div>
      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-24 w-full" />
      </div>
      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-5/6" />
      </div>
      <Skeleton className="h-28 w-full" />
      <Skeleton className="h-9 w-36" />
    </div>
  );
}

export function DocumentListSkeleton({
  rows = 5,
  className,
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-2", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Loading documents" />
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className="flex flex-col gap-2 rounded-xl border bg-muted/30 p-3"
        >
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-3 w-3/5" />
        </div>
      ))}
    </div>
  );
}

export function SearchResultsSkeleton({ className }: { className?: string }) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-3", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Searching the knowledge base" />
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="flex flex-col gap-2 rounded-xl border p-4">
          <div className="flex items-center justify-between gap-3">
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="h-5 w-20 rounded-full" />
          </div>
          <Skeleton className="h-3 w-1/4" />
          <Skeleton className="h-16 w-full" />
        </div>
      ))}
    </div>
  );
}

export function RelatedTicketsSkeleton({ className }: { className?: string }) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-2", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Checking for related tickets" />
      <Skeleton className="h-20 w-full" />
      <Skeleton className="h-20 w-full" />
    </div>
  );
}

export function SuggestionSkeleton({ className }: { className?: string }) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-2 rounded-xl border p-4", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Drafting a reply" />
      <div className="flex items-center gap-2">
        <Skeleton className="h-5 w-20 rounded-full" />
        <Skeleton className="h-4 w-28" />
      </div>
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-5/6" />
      <Skeleton className="h-4 w-2/3" />
    </div>
  );
}

export function StatsSkeleton({
  count = 4,
  className,
}: {
  count?: number;
  className?: string;
}) {
  return (
    <div
      aria-busy="true"
      className={cn(
        "grid gap-3 sm:grid-cols-2 lg:grid-cols-4",
        className,
      )}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Loading analytics" />
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="flex flex-col gap-2 rounded-xl border p-4">
          <Skeleton className="h-3 w-1/2" />
          <Skeleton className="h-7 w-2/3" />
          <Skeleton className="h-3 w-3/4" />
        </div>
      ))}
    </div>
  );
}

export function TableSkeleton({
  rows = 4,
  className,
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div
      aria-busy="true"
      className={cn("flex flex-col gap-2", className)}
      aria-hidden="true"
    >
      <ScreenReaderStatus label="Loading table" />
      <Skeleton className="h-8 w-full" />
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} className="h-10 w-full" />
      ))}
    </div>
  );
}

export function AuthSkeleton({ className }: { className?: string }) {
  return (
    <main
      className={cn(
        "flex min-h-dvh items-center justify-center px-4 py-10",
        className,
      )}
    >
      <div
        aria-busy="true"
        aria-hidden="true"
        className="flex w-full max-w-md flex-col gap-4"
      >
        <ScreenReaderStatus label="Loading your workspace" />
        <Skeleton className="h-3 w-24" />
        <Skeleton className="h-8 w-3/4" />
        <Skeleton className="h-4 w-5/6" />
        <div className="flex flex-col gap-3 rounded-xl border p-4">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      </div>
    </main>
  );
}
