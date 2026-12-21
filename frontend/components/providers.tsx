"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { Toaster } from "sonner";
import { ApiError } from "@/lib/api/client";

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 15_000,
            gcTime: 60 * 60_000, // a page opened again within the hour shows at once (and is refreshed behind the scenes)
            refetchOnWindowFocus: false,
            // do not hammer the server for answers that will not change on retry
            retry: (count, e) => !(e instanceof ApiError && [401, 402, 403, 404, 422].includes(e.status)) && count < 2,
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      {children}
      <Toaster position="bottom-right" richColors closeButton />
    </QueryClientProvider>
  );
}
