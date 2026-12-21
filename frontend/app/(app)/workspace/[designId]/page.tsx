"use client";

import { Suspense, use } from "react";
import { WorkspaceSkeleton } from "@/components/skeletons";
import { Workspace } from "@/components/workspace/workspace";

export default function WorkspacePage({ params }: { params: Promise<{ designId: string }> }) {
  const { designId } = use(params);
  return (
    <Suspense fallback={<WorkspaceSkeleton />}>
      <Workspace key={designId} designId={designId} />
    </Suspense>
  );
}
