import { useEffect, useRef } from "react";
import type { Box } from "./geometry";
import JASSUB from "jassub";
import workerUrl from "jassub/dist/worker/worker.js?worker&url";
import wasmUrl from "jassub/dist/wasm/jassub-worker.wasm?url";
import modernWasmUrl from "jassub/dist/wasm/jassub-worker-modern.wasm?url";
import wasmWorkerUrl from "jassub/dist/wasm/jassub-worker.js?url";
import modernWasmWorkerUrl from "jassub/dist/wasm/jassub-worker-modern.js?url";
export interface SubtitleRenderer { setTrack(ass:string):void;setTime(paused:boolean,timeS:number,rate:number):void;resize(w:number,h:number):void;destroy():void }
export type CreateSubtitleRenderer=(canvas:HTMLCanvasElement,opts:{ass:string;fonts:Record<string,string>;fallbackFont:string})=>SubtitleRenderer;
export const createJassubRenderer:CreateSubtitleRenderer=(canvas,opts)=>{
  const jassub = new JASSUB({ canvas, subContent: opts.ass, workerUrl, wasmUrl, modernWasmUrl, wasmWorkerUrl, modernWasmWorkerUrl, availableFonts: opts.fonts, defaultFont: opts.fallbackFont, queryFonts: false });
  return {
    setTrack: (ass:string) => { void jassub.ready.then(() => jassub.renderer.setTrack(ass)); },
    setTime: (paused:boolean, timeS:number, rate:number) => { void jassub.ready.then(() => jassub.manualRender({ expectedDisplayTime: performance.now(), width: canvas.width, height: canvas.height, mediaTime: timeS }, !paused)); void rate; },
    resize: (w:number,h:number) => { canvas.width=w; canvas.height=h; void jassub.resize(true,w,h); },
    destroy: () => { void jassub.destroy(); },
  };
};
export function SubtitleLayer({ass,fonts,fallbackFont,video,box,createRenderer=createJassubRenderer}:{ass:string|null;fonts:Record<string,string>;fallbackFont:string;video:HTMLVideoElement|null;box:Box;createRenderer?:CreateSubtitleRenderer}) {
  const ref=useRef<HTMLCanvasElement>(null); const renderer=useRef<SubtitleRenderer|null>(null);
  useEffect(()=>{if(!ref.current||!ass)return;renderer.current=createRenderer(ref.current,{ass,fonts,fallbackFont});return()=>{renderer.current?.destroy();renderer.current=null;};},[ass,createRenderer,fonts,fallbackFont]);
  useEffect(()=>{renderer.current?.resize(Math.max(1,box.width),Math.max(1,box.height));},[box]);
  useEffect(()=>{if(!video||!renderer.current)return;const tick=()=>renderer.current?.setTime(video.paused,video.currentTime,video.playbackRate);video.addEventListener("timeupdate",tick);video.addEventListener("seeked",tick);video.addEventListener("ratechange",tick);const id=window.setInterval(tick,250);return()=>{video.removeEventListener("timeupdate",tick);video.removeEventListener("seeked",tick);video.removeEventListener("ratechange",tick);window.clearInterval(id);};},[video,ass]);
  return <canvas ref={ref} style={{position:"absolute",left:box.x,top:box.y,width:box.width,height:box.height,pointerEvents:"none"}} aria-label="Subtitles"/>;
}
