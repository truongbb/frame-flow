import { useNative } from "@/app/providers";
import { translate } from "@/i18n";
import { notify } from "@/lib/ui/notifications";
import { useStudioContext } from "./StudioContext";

/** Opens the video's output folder (SourceCard.tsx:236). A folder that does not exist yet is reported, not ignored. */
export function useOpenOutput(): () => void {
  const native = useNative();
  const { projectId, sourceId } = useStudioContext();
  return () => {
    void native.revealInFolder(projectId, `outputs/${sourceId}`).catch(() => notify(translate("studio.menu.openOutputFailed"), "error"));
  };
}
