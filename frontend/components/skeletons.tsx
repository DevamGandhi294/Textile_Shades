import { Skeleton } from "./ui/primitives";

// Grey shapes in the place of a page's real parts, shown the first time it loads. Afterwards the page comes from the
// cache (components/providers.tsx) and these are not seen again.

const times = (n: number) => Array.from({ length: n }, (_, i) => i);

/** Rows of a list on the left: a name with a date, and one or two lines under it. */
export function RowsSkeleton({ count = 5, lines = 1 }: { count?: number; lines?: 1 | 2 }) {
  return (
    <div aria-hidden>
      {times(count).map((i) => (
        <div key={i} className="space-y-2 px-4 py-3">
          <div className="flex justify-between gap-6">
            <Skeleton className="h-4 w-36" />
            <Skeleton className="h-3 w-10" />
          </div>
          {times(lines).map((l) => (
            <Skeleton key={l} className={l ? "h-3 w-24" : "h-3 w-48 max-w-full"} />
          ))}
        </div>
      ))}
    </div>
  );
}

/** One card of DesignCard: raw and result side by side, name, details. */
export function DesignCardSkeleton() {
  return (
    <div className="rounded-[var(--radius-card)] border border-line bg-surface p-3" aria-hidden>
      <div className="grid grid-cols-2 gap-2">
        <Skeleton className="aspect-[4/3]" />
        <Skeleton className="aspect-[4/3]" />
      </div>
      <Skeleton className="mt-3 h-4 w-32" />
      <Skeleton className="mt-2 h-3 w-48 max-w-full" />
    </div>
  );
}

export function DesignCardsSkeleton({ count = 4 }: { count?: number }) {
  return times(count).map((i) => <DesignCardSkeleton key={i} />);
}

/** The right side of the Parties page. */
export function PartyProfileSkeleton() {
  return (
    <div className="p-4 sm:p-6" aria-hidden>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2.5">
          <Skeleton className="h-7 w-52" />
          <Skeleton className="h-4 w-72 max-w-full" />
          <Skeleton className="h-5 w-60 max-w-full" />
        </div>
        <div className="flex gap-6">
          {times(3).map((i) => (
            <Skeleton key={i} className="h-11 w-14" />
          ))}
        </div>
      </div>
      <div className="mt-5 flex flex-wrap gap-2">
        <Skeleton className="h-9 w-48" />
        <Skeleton className="h-9 w-28" />
        <Skeleton className="h-9 w-36" />
      </div>
      <Skeleton className="mt-6 h-9 w-80 max-w-full" />
      <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <DesignCardsSkeleton count={3} />
      </div>
    </div>
  );
}

/** An open chat: its title bar and some messages. */
export function ChatSkeleton() {
  return (
    <section className="flex min-w-0 flex-1 flex-col" aria-hidden>
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface px-4 py-3 sm:px-6">
        <div className="space-y-2">
          <Skeleton className="h-5 w-44" />
          <Skeleton className="h-3.5 w-56" />
        </div>
        <Skeleton className="h-8 w-36" />
      </div>
      <div className="space-y-4 px-4 py-6 sm:px-6">
        <Skeleton className="ml-auto h-10 w-2/5 rounded-2xl" />
        <Skeleton className="h-20 w-3/5 rounded-2xl" />
        <Skeleton className="ml-auto h-10 w-1/3 rounded-2xl" />
        <Skeleton className="h-32 w-1/2 rounded-2xl" />
      </div>
    </section>
  );
}

/** The Chats page before its list is known. */
export function ChatsPageSkeleton() {
  return (
    <div className="flex min-h-[calc(100vh-48px)] flex-col lg:h-screen lg:min-h-0 lg:flex-row" aria-hidden>
      <section className="w-full shrink-0 border-b border-line bg-surface lg:w-80 lg:border-b-0 lg:border-r">
        <div className="space-y-3 p-4">
          <Skeleton className="h-6 w-20" />
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
        <RowsSkeleton lines={2} />
      </section>
      <ChatSkeleton />
    </div>
  );
}

/** One design: the chain of images, the comparison and the chats. */
export function DesignPageSkeleton() {
  return (
    <div aria-hidden>
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface px-4 py-3 sm:px-6">
        <Skeleton className="h-4 w-44" />
        <Skeleton className="h-9 w-64 max-w-[50%]" />
      </div>
      <div className="space-y-6 p-4 sm:p-6">
        <div className="rounded-[var(--radius-card)] border border-line bg-surface p-5">
          <Skeleton className="h-5 w-32" />
          <div className="mt-4 flex gap-6 overflow-hidden">
            {times(5).map((i) => (
              <Skeleton key={i} className="h-28 w-32 shrink-0" />
            ))}
          </div>
        </div>
        <div className="grid gap-6 xl:grid-cols-[1fr_360px] [&>*]:min-w-0">
          <div className="rounded-[var(--radius-card)] border border-line bg-surface p-5">
            <Skeleton className="mb-3 h-5 w-40" />
            <Skeleton className="aspect-[4/3]" />
          </div>
          <div className="h-fit space-y-4 rounded-[var(--radius-card)] border border-line bg-surface p-5">
            <Skeleton className="h-5 w-40" />
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
          </div>
        </div>
      </div>
    </div>
  );
}

/** The workspace: chat on the left, two pictures in the middle, settings on the right. */
export function WorkspaceSkeleton() {
  return (
    <div className="flex h-[calc(100vh-48px)] flex-col lg:h-screen" aria-hidden>
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface px-4 py-2.5">
        <Skeleton className="h-4 w-40" />
        <div className="flex gap-2">
          <Skeleton className="h-9 w-40" />
          <Skeleton className="hidden h-9 w-40 sm:block" />
        </div>
      </div>
      <div className="flex min-h-0 flex-1">
        <div className="hidden w-80 shrink-0 flex-col justify-between border-r border-line bg-surface p-3 lg:flex">
          <div className="space-y-4">
            <Skeleton className="h-9" />
            <Skeleton className="h-28" />
          </div>
          <div className="space-y-2">
            <Skeleton className="h-20" />
            <Skeleton className="ml-auto h-9 w-28" />
          </div>
        </div>
        <div className="flex min-w-0 flex-1 flex-col p-4">
          <Skeleton className="mb-3 h-9 w-80 max-w-full" />
          <div className="grid flex-1 gap-3 md:grid-cols-2">
            <Skeleton className="min-h-[280px]" />
            <Skeleton className="min-h-[280px]" />
          </div>
        </div>
        <div className="hidden w-80 shrink-0 space-y-5 border-l border-line bg-surface p-4 lg:block">
          <Skeleton className="h-8 w-48" />
          {times(4).map((i) => (
            <div key={i} className="space-y-2">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-10" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** One plan on the billing page. */
export function PlanSkeleton() {
  return (
    <div className="space-y-4 rounded-[var(--radius-card)] border border-line bg-surface p-5" aria-hidden>
      <Skeleton className="h-6 w-24" />
      <Skeleton className="h-8 w-36" />
      <div className="space-y-2">
        {times(4).map((i) => (
          <Skeleton key={i} className="h-4" />
        ))}
      </div>
      <Skeleton className="h-9" />
    </div>
  );
}
