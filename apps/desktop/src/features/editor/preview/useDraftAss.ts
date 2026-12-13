import { useEffect, useRef, useState } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import type { EditorDraft } from "../model";
import type { PreviewAssResponse, PreviewGeometry } from "@/lib/api/types";
export const DRAFT_ASS_DEBOUNCE_MS=300;
export function useDraftAss(api:ApiLike,projectId:string,sourceId:string,draft:EditorDraft|null,initial:{ass:string|null;geometry:PreviewGeometry|null}) {
  const [state,setState]=useState({...initial,outdated:false}); const seq=useRef(0);
  useEffect(()=>{if(!draft)return;const id=++seq.current;const timer=setTimeout(()=>{void api.post<PreviewAssResponse>(`/sources/${sourceId}/preview/ass`,{segments:draft.segments.map(s=>({id:s.id,start_ms:s.start_ms,end_ms:s.end_ms,source_text:s.source_text,translated_text:s.translated_text,voice_enabled:s.voice_enabled})),subtitle_style:draft.render_spec.subtitle_style,transform:draft.render_spec.transform},{projectId}).then(r=>{if(id===seq.current)setState({ass:r.ass,geometry:r.geometry,outdated:false});}).catch(()=>{if(id===seq.current)setState(s=>({...s,outdated:true}));});},DRAFT_ASS_DEBOUNCE_MS);return()=>clearTimeout(timer);},[api,projectId,sourceId,draft]);
  return state;
}
