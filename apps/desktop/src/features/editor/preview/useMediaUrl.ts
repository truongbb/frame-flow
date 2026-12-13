import { useCallback, useEffect, useState } from "react";
import { useNative } from "@/app/providers";
export function useMediaUrl(projectId:string,artifactId:string|null):{url:string|null;error:Error|null;renew:()=>Promise<string|null>} {
  const native=useNative(); const [url,setUrl]=useState<string|null>(null); const [error,setError]=useState<Error|null>(null);
  const renew=useCallback(async()=>{if(!artifactId){setUrl(null);return null;}try{const next=await native.requestMediaUrl(projectId,artifactId);setUrl(next);setError(null);return next;}catch(e){const err=e instanceof Error?e:new Error(String(e));setError(err);return null;}},[native,projectId,artifactId]);
  // This effect deliberately hydrates an external media URL when its artifact key changes.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(()=>{void renew();},[renew]); return {url,error,renew};
}
