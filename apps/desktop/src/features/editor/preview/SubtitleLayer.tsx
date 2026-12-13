import { useEffect, useRef, useState } from "react";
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
  const canvas = useRef<HTMLCanvasElement>(null),
    renderer = useRef<SubtitleRenderer | null>(null);
  const latestAss = useRef(ass);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    latestAss.current = ass;
    renderer.current?.setTrack(ass ?? "");
  }, [ass]);
  const fontKey = JSON.stringify(fonts);
  useEffect(() => {
    if (!canvas.current) return;
    try {
      const r = createRenderer(canvas.current, {
        ass: latestAss.current ?? "",
        fonts,
        fallbackFont,
      });
      renderer.current = r;
      return () => {
        r.destroy();
        renderer.current = null;
      };
    } catch (e) {
      queueMicrotask(() =>
        setError(
          e instanceof Error ? e.message : "Subtitle preview unavailable",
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
      <canvas
        ref={canvas}
        style={{
          position: "absolute",
          left: box.x,
          top: box.y,
          width: box.width,
          height: box.height,
          pointerEvents: "none",
        }}
        aria-label="Subtitles"
      />
      {error && (
        <span role="status">Subtitle preview unavailable: {error}</span>
      )}
    </>
  );
}
