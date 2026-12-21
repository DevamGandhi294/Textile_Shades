"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ImagePlus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { NewDesignDialog } from "@/components/new-design-dialog";
import { WorkspaceSkeleton } from "@/components/skeletons";
import { Button } from "@/components/ui/primitives";
import { keys, useDesigns } from "@/lib/queries";

/** Opens the design that was open last, else the most recent one, or offers to start the first one. */
export default function WorkspaceIndex() {
  const router = useRouter();
  const designs = useDesigns();
  const [open, setOpen] = useState(false);
  const last = useQueryClient().getQueryData<string>(keys.lastDesign);
  const first = last ?? designs.data?.[0]?.id;

  useEffect(() => {
    if (first) router.replace(`/workspace/${first}`);
  }, [first, router]);

  if (designs.isLoading || first) return <WorkspaceSkeleton />;
  return (
    <div className="grid min-h-[80vh] place-items-center p-6">
      <div className="max-w-md text-center">
        <ImagePlus className="mx-auto h-10 w-10 text-accent" />
        <h1 className="mt-4 text-xl font-semibold">Make your first outline</h1>
        <p className="mt-1 text-sm text-muted">Upload a sketch or phone photo and get a clean, closed outline you can open in Wilcom or CorelDRAW.</p>
        <Button variant="primary" size="lg" className="mt-6" onClick={() => setOpen(true)}>
          New design
        </Button>
      </div>
      <NewDesignDialog open={open} onOpenChange={setOpen} />
    </div>
  );
}
