import { useContext } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Icons } from "@/components/app/icons";
import { paths } from "@/app/paths";
import { useT } from "@/i18n";
import { useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { BreadcrumbSlot, NavigationSlot } from "@/lib/ui/navigation-slot";
import { getBatch } from "@/features/jobs/api";
import { useStudio, useStudioContext } from "./StudioContext";
import { VideoInfoButton } from "./VideoInfo";

/**
 * The studio's part of the shell breadcrumb: a back link to the batch or project in the
 * navigation slot, marked `breadcrumb-parent` so the shell hides its own, then the batch and the video title.
 */
export function StudioCrumbs() {
  const t = useT();
  const { api, projectId } = useStudioContext();
  const generation = useGeneration();
  const source = useStudio((s) => s.detail?.source ?? null);
  const batchId = source?.batch_id ?? null;
  const batch = useResource(() => batchId ? getBatch(api, projectId, batchId) : Promise.resolve(null), [api, generation, projectId, batchId]);
  const navigationSlot = useContext(NavigationSlot);
  const breadcrumbSlot = useContext(BreadcrumbSlot);
  const backLabel = t(batchId ? "studio.topbar.backToBatch" : "studio.topbar.backToProject");
  const batchName = batch.data?.batch.name || t("shell.batch");
  const back = (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link className="breadcrumb-parent inline-flex size-8 shrink-0 items-center justify-center rounded-md text-muted-strong hover:bg-accent-tint hover:text-accent-strong"
          aria-label={backLabel} to={batchId ? paths.batch(projectId, batchId) : paths.project(projectId)}>
          <Icons.back aria-hidden="true" className="size-4" />
        </Link>
      </TooltipTrigger>
      <TooltipContent>{backLabel}</TooltipContent>
    </Tooltip>
  );
  return (
    <>
      {navigationSlot && createPortal(back, navigationSlot)}
      {breadcrumbSlot && createPortal(
        <>
          {batchId && <><span aria-hidden="true">/</span><Link to={paths.batch(projectId, batchId)}>{batchName}</Link></>}
          {source && <><span aria-hidden="true">/</span><strong aria-current="page" className="min-w-0 truncate font-semibold text-text-strong">{source.title || t("shell.video")}</strong><VideoInfoButton /></>}
        </>,
        breadcrumbSlot,
      )}
    </>
  );
}
