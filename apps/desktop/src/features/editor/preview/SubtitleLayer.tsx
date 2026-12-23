import { useEffect, useRef, useState } from "react";
import { translate, useT } from "@/i18n";
import type { Box } from "./geometry";
import JASSUB from "jassub";
import workerUrl from "jassub/dist/worker/worker.js?worker&url";
import wasmUrl from "jassub/dist/wasm/jassub-worker.wasm?url";
import modernWasmUrl from "jassub/dist/wasm/jassub-worker-modern.wasm?url";
import wasmWorkerUrl from "jassub/dist/wasm/jassub-worker.js?url";
import modernWasmWorkerUrl from "jassub/dist/wasm/jassub-worker-modern.js?url";

export interface SubtitleRenderer {
  setTrack(ass: string): void;
  setTime(paused: boolean, timeS: number, rate: number): void;
  resize(w: number, h: number): void;
  destroy(): void;
}
export type CreateSubtitleRenderer = (
  canvas: HTMLCanvasElement,
  opts: { ass: string; fonts: Record<string, string>; fallbackFont: string },
) => SubtitleRenderer;
export const createJassubRenderer: CreateSubtitleRenderer = (canvas, opts) => {
  const jassub = new JASSUB({
    canvas,
    subContent: opts.ass,
    workerUrl,
    wasmUrl,
    modernWasmUrl,
    wasmWorkerUrl,
    modernWasmWorkerUrl,
    availableFonts: opts.fonts,
    defaultFont: opts.fallbackFont.toLowerCase(),
    queryFonts: false,
  });
  const run = (fn: () => unknown) => {
    void jassub.ready.then(fn).catch(() => undefined);
  };
  return {
    setTrack: (ass) => run(() => jassub.renderer.setTrack(ass)),
    setTime: (_paused, timeS, rate) => {
      void rate;
      run(() =>
        jassub.manualRender(
          {
            expectedDisplayTime: performance.now(),
            width: canvas.width,
            height: canvas.height,
            mediaTime: timeS,
          },
          true,
        ),
      );
    },
    resize: (w, h) => run(() => jassub.resize(true, w, h)),
    destroy: () => {
      void jassub.destroy().catch(() => undefined);
    },
  };
};
export function SubtitleLayer({
  ass,
  fonts,
  fallbackFont,
  video,
  box,
  createRenderer = createJassubRenderer,
}: {
  ass: string | null;
  fonts: Record<string, string>;
  fallbackFont: string;
  video: HTMLVideoElement | null;
  box: Box;
  createRenderer?: CreateSubtitleRenderer;
}) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null),
    canvas = useRef<HTMLCanvasElement | null>(null),
    renderer = useRef<SubtitleRenderer | null>(null);
  const latestAss = useRef(ass);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    latestAss.current = ass;
    renderer.current?.setTrack(ass ?? "");
  }, [ass]);
  const fontKey = JSON.stringify(fonts);
  useEffect(() => {
    if (!host.current) return;
    // A canvas hands its control to the renderer's worker only once, so every renderer gets a fresh canvas
    // (re-created fonts, Strict Mode re-runs and remounts would otherwise fail on the old one).
    const el = document.createElement("canvas");
    el.setAttribute("aria-hidden", "true");
    el.className = "pointer-events-none absolute inset-0 size-full";
    el.width = Math.max(1, Math.round(box.width));
    el.height = Math.max(1, Math.round(box.height));
    host.current.appendChild(el);
    canvas.current = el;
    try {
      const r = createRenderer(el, {
        ass: latestAss.current ?? "",
        fonts,
        fallbackFont,
      });
      renderer.current = r;
      queueMicrotask(() => setError(null));
      return () => {
        try { r.destroy(); } catch { /* A renderer that failed to start has nothing to release. */ }
        renderer.current = null;
        el.remove();
      };
    } catch (e) {
      el.remove();
      queueMicrotask(() =>
        setError(
          e instanceof Error && e.message ? e.message : translate("studio.stage.subtitlesUnsupported"),
        ),
      );
    }
  }, [createRenderer, fontKey, fallbackFont]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    renderer.current?.resize(
      Math.max(1, Math.round(box.width)),
      Math.max(1, Math.round(box.height)),
    );
  }, [box.width, box.height, createRenderer, fontKey, fallbackFont]);
  useEffect(() => {
    if (!video) return;
    let live = true,
      id = 0;
    const frame = () => {
      if (!live) return;
      renderer.current?.setTime(
        video.paused,
        video.currentTime,
        video.playbackRate,
      );
      id = requestAnimationFrame(frame);
    };
    id = requestAnimationFrame(frame);
    return () => {
      live = false;
      cancelAnimationFrame(id);
    };
  }, [video]);
  return (
    <>
      <div
        ref={host}
        className="pointer-events-none absolute"
        style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
        aria-label={t("studio.stage.subtitles")}
      />
      {error && (
        <span role="status" className="absolute bottom-1 left-1 rounded-sm bg-warn-bg px-2 py-0.5 text-xs text-warn" title={error}>{t("studio.stage.subtitlesUnavailable")}</span>
      )}
    </>
  );
}
