"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff, Layers, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { errorText } from "@/lib/api/client";
import type { Reservation } from "@/lib/api/data";
import { outlineApi, type AiLayer, type AiLayersState, type Machine } from "@/lib/api/outline";
import { useBusy } from "@/lib/jobs";
import { keys, type KeptLayers } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { Button, Label, Segmented } from "../ui/primitives";

const MACHINES: { value: Machine; label: string }[] = [
  { value: "embroidery", label: "Embroidery" },
  { value: "print", label: "Print" },
  { value: "cad", label: "CAD" },
];

/**
 * AI layers: the AI checks the design (cheap), then the server finds every shape in the photo itself and makes one
 * layer per colour (so the layers always line up), each in its own colour and with no fill. Only a line design
 * (plan.ai_picture) is traced by the AI in one picture. The background colour is one more layer. The cost is shown before anything is made.
 */
export function AiLayersPanel({
  designId,
  job,
  withSession,
  sid,
  savedVersionId,
  disabled,
  reserve,
  hidden,
  setHidden,
  loading,
  onLoaded,
  onPreview,
  onToggle,
  onMade,
}: {
  designId: string;
  /** Where the running job is kept (lib/jobs.ts), so it goes on when another page is opened. */
  job: { key: string; title: string; href: string };
  withSession: <T>(fn: (sid: string) => Promise<T>) => Promise<T>;
  sid: string | null;
  /** The newest saved version of this photo that has layers: shown until the design is checked and made again. */
  savedVersionId: string | null;
  disabled: boolean;
  reserve: (count: number) => Promise<Reservation>;
  /** The ids of the hidden layers. The page stacks the layers' pictures itself, so hiding one is instant. */
  hidden: number[];
  setHidden: (ids: number[]) => void;
  /** The layers made before are on their way. */
  loading: boolean;
  /** The first look for them has ended, found or not. */
  onLoaded: () => void;
  onPreview: (layers: AiLayer[] | null, copy: string | null, jump: boolean) => void;
  /** A layer was hidden or shown: make sure a picture that shows it is open. */
  onToggle?: () => void;
  /** The layers were made (all, or some of them): save them as a version of the design. */
  onMade?: (s: AiLayersState, credits: number) => void | Promise<void>;
}) {
  const [machine, setMachine] = useState<Machine>("embroidery");
  const qc = useQueryClient();
  const keptKey = keys.keptLayers(designId);
  const [state, setState] = useState<AiLayersState | null>(() => qc.getQueryData<KeptLayers>(keptKey)?.state ?? null);
  const [busy, setBusy] = useBusy(job.key, job.title, job.href);

  // opened again (or a job started before ended): show what was already made for this photo, free
  useEffect(() => {
    if (busy) return;
    const kept = qc.getQueryData<KeptLayers>(keptKey);
    // loaded before and nothing new since (sid is empty for a moment when the page opens)
    if (kept && savedVersionId && kept.savedId === savedVersionId && (!sid || kept.sid === sid)) {
      show(kept.state);
      onLoaded();
      return;
    }
    let live = true;
    load()
      .then((s) => {
        if (!live) return;
        if (s) return show(s);
        hide([]);
        if (state) {
          setState(null); // another photo, nothing made for it yet
          onPreview(null, null, false);
        }
      })
      .catch(() => {}) // the server cannot be reached: keep what is shown
      .finally(() => live && onLoaded());
    return () => {
      live = false;
    };
  }, [sid, busy, savedVersionId]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The layers from the image session; when it has none (it ended, the server was restarted), the saved ones. */
  async function load(): Promise<AiLayersState | null> {
    const s = sid ? await outlineApi.aiLayers(sid, true).catch(() => null) : null;
    if (s?.made || !savedVersionId) return s?.plan ? s : null;
    const saved = await outlineApi.savedAiLayers(savedVersionId);
    return { ...saved, plan: s?.plan ?? null, runs: s?.runs ?? saved.runs };
  }

  const plan = state?.plan ?? null;
  const n = plan?.layers.length ?? 0;
  const left = state ? state.runs.limit - state.runs.used : 0;

  /** jump: open the result tab next to the photo (only when new layers were just made). */
  function show(s: AiLayersState, jump = false) {
    setState(s);
    keep(s);
    onPreview(s.made ? (s.layers ?? null) : null, s.made ? (s.drawing ?? null) : null, jump);
  }

  /** Kept outside the page: also when the job ends while another page is open. */
  function keep(s: AiLayersState) {
    if (!s.made) return;
    qc.setQueryData<KeptLayers>(keptKey, (old) => ({
      savedId: savedVersionId,
      sid: sid ?? (old?.savedId === savedVersionId ? old.sid : null),
      state: s,
      hidden: old?.hidden ?? [],
    }));
  }

  function hide(ids: number[]) {
    setHidden(ids);
    qc.setQueryData<KeptLayers>(keptKey, (old) => old && { ...old, hidden: ids });
  }

  async function analyse() {
    setBusy("analyse");
    try {
      const s = await withSession((id) => outlineApi.aiAnalyse(id, machine));
      // the layers made before stay until new ones are made
      if (s.made || !state?.made) show(s);
      else {
        const next = { ...state, plan: s.plan, runs: s.runs };
        setState(next);
        keep(next);
      }
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  async function make() {
    setBusy("make");
    let reservation: Reservation;
    try {
      reservation = await reserve(1); // ONE AI picture for all the layers; 402 when there are not enough credits
    } catch (e) {
      toast.error(errorText(e));
      setBusy(null);
      return;
    }
    try {
      const s = await withSession((id) => outlineApi.aiMake(id));
      show(s, true);
      hide([]);
      await reservation.settle(true);
      await onMade?.(s, reservation.cost);
      toast.success(`${s.layers?.length ?? n} colour layers are ready.`);
    } catch (e) {
      toast.error(errorText(e));
      // some layers may have been made: show them; credits are only kept when something was made
      try {
        const s = await withSession((id) => outlineApi.aiLayers(id));
        show(s);
        await reservation.settle(s.made);
        if (s.made) await onMade?.(s, reservation.cost);
      } catch {
        await reservation.settle(false);
      }
    } finally {
      setBusy(null);
    }
  }

  function applyHidden(next: number[]) {
    hide(next);
    onToggle?.();
  }

  const toggle = (id: number) => applyHidden(hidden.includes(id) ? hidden.filter((x) => x !== id) : [...hidden, id]);

  async function downloadPsd() {
    const saved = state?.version;
    if (!sid && !saved) return;
    setBusy("psd");
    try {
      if (saved) await outlineApi.savedLayersPsd(saved);
      else await outlineApi.download(sid!, "ai-layers-psd");
    } catch (e) {
      toast.error(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <div>
          <Label className="text-xs text-muted">Made for</Label>
          <Segmented className="w-full" value={machine} onChange={setMachine} options={MACHINES} />
        </div>

        <Button
          variant={plan ? "secondary" : "primary"}
          className="w-full"
          onClick={analyse}
          loading={busy === "analyse"}
          disabled={disabled || !!busy || loading}
        >
          {plan || state?.made ? "Check again" : "Check my design"}
        </Button>

        {loading && (
          <p className="flex items-center justify-center gap-2 rounded-lg bg-canvas p-3 text-[13px] text-muted">
            <Loader2 className="h-4 w-4 animate-spin text-accent" /> Loading your saved layers…
          </p>
        )}

        {plan && (
          <div className="space-y-3 rounded-lg bg-canvas p-3 text-[13px]">
            <ul className="space-y-1">
              <li>
                <b>Design:</b> {plan.image_type === "color" ? "with colour" : "line only"}
              </li>
              <li className="flex items-center gap-1.5">
                <b>Background:</b> <Swatch hex={plan.background_color} /> one solid layer, free
              </li>
            </ul>
            <ul className="grid grid-cols-2 gap-x-3 gap-y-1.5 border-t border-line pt-3">
              {plan.layers.map((l) => (
                <li key={l.name} className="flex min-w-0 items-center gap-2" title={l.name}>
                  <Swatch hex={l.border_color} />
                  <span className="truncate">{l.name}</span>
                </li>
              ))}
            </ul>
            {left <= 0 && <p className="text-muted">No more runs for this photo.</p>}
            <Button variant="primary" className="w-full" onClick={make} loading={busy === "make"} disabled={disabled || !!busy || left <= 0}>
              <Layers className="h-4 w-4" /> {busy === "make" ? "Making the layers… (up to a minute)" : "Make the layers"}
            </Button>
          </div>
        )}

        {state?.made && state.layers && (
          <>
            <div className="flex items-center justify-between">
              <p className="text-[13px] font-semibold">{state.layers.length} layers</p>
              {hidden.length > 0 && (
                <button className="text-xs text-muted underline hover:text-ink" onClick={() => applyHidden([])} disabled={!!busy}>
                  Show all ({hidden.length} hidden)
                </button>
              )}
            </div>
            {typeof state.found === "number" && (
              <p className={cn("text-[11px]", state.found < 85 ? "text-warn" : "text-muted")}>
                {state.found < 85
                  ? `Only ${Math.round(state.found)}% of the visible edges were found. Please check the result, or try a sharper picture.`
                  : `Quality check: ${Math.round(state.found)}% of the visible edges were found.`}
              </p>
            )}
            <ul className="space-y-1.5">
              {state.layers.map((l) => (
                <li key={l.id} className={cn("flex items-center gap-2 rounded-lg border border-line px-2 py-1.5", hidden.includes(l.id) && "opacity-50")}>
                  {l.color && <Swatch hex={l.color} />}
                  <span className="flex-1 truncate text-[13px]">{l.name}</span>
                  <button
                    className="rounded p-1 text-muted hover:bg-canvas hover:text-ink"
                    aria-label={hidden.includes(l.id) ? "Show layer" : "Hide layer"}
                    onClick={() => toggle(l.id)}
                    disabled={!!busy}
                  >
                    {hidden.includes(l.id) ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </li>
              ))}
            </ul>
            <Button size="sm" className="w-full" onClick={() => downloadPsd()} loading={busy === "psd"} disabled={!sid && !state.version}>
              Photoshop PSD · one layer each
            </Button>
          </>
        )}
        {!sid && !state?.made && <p className="text-xs text-muted">Upload a raw image first.</p>}
      </div>
    </div>
  );
}

function Swatch({ hex }: { hex: string }) {
  return <span title={hex} className="inline-block h-3 w-3 shrink-0 rounded-sm border border-line align-middle" style={{ background: hex }} />;
}
