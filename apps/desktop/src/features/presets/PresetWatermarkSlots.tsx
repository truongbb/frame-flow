import { useEffect, useId, useMemo, useState } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { Watermark, WatermarkLibraryItem, WatermarkSlot } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { cn } from "@/lib/utils";
import { usePlacementInputs } from "@/features/editor/preview/watermark-measure";
import { resolveWatermarkRect } from "@/features/editor/preview/watermark-placement";
import { WatermarkContent } from "@/features/editor/preview/WatermarkContent";
import { fetchWatermarkContent, listWatermarkItems } from "@/features/watermark-library/api";
import { usePresetAssetUrl } from "./api";
import { libraryAdded, libraryWatermark, moveSlot, slotEnabled } from "./preset-form";

/** The fixed sample frames of the library pages (design 7.6), in output pixels. */
const FRAMES = [
  { key: "portrait", width: 1080, height: 1920, label: "presetLibrary.preview.portrait", box: "h-60" },
  { key: "landscape", width: 1920, height: 1080, label: "presetLibrary.preview.landscape", box: "w-72" },
] as const;

/** Object URL for a library item's image or font file; revoked on change/unmount. Null while loading, on error, or without an id. */
function useLibraryContentUrl(itemId: string | null, part: "image" | "font"): string | null {
  const api = useApi();
  const [state, setState] = useState<{ key: string; url: string } | null>(null);
  const key = itemId ? `${itemId}/${part}` : null;
  useEffect(() => {
    if (!itemId) return;
    let live = true;
    let url: string | null = null;
    fetchWatermarkContent(api, itemId, part).then((blob) => {
      if (!live) return;
      url = URL.createObjectURL(blob);
      setState({ key: `${itemId}/${part}`, url });
    }, () => undefined);
    // Drop the URL from state as it is revoked, so a re-run never hands a dead blob: URL to <img>.
    return () => { live = false; if (url) { const dead = url; URL.revokeObjectURL(dead); setState((s) => (s?.url === dead ? null : s)); } };
  }, [api, itemId, part]);
  return key && state?.key === key ? state.url : null;
}

/** The slot's watermark, or null for a library slot whose item is gone or not loaded yet. */
function slotWatermark(slot: WatermarkSlot, items: Map<string, WatermarkLibraryItem>): Watermark | null {
  if (slot.source === "inline") return slot.inline ?? null;
  const item = slot.library_id ? items.get(slot.library_id) : undefined;
  return item ? libraryWatermark(item, slot.slot_id, slotEnabled(slot)) : null;
}

/** One watermark on a sample frame, at the rect `resolveWatermarkRect` gives (the engine's formula). Its content reports the image size
 *  or text metrics the formula needs; until they are known an anchored watermark has no rect and shows nothing. */
function FrameWatermark({ presetId, slot, watermark: w, item, frameW, frameH }: {
  presetId: string | null; slot: WatermarkSlot; watermark: Watermark; item: WatermarkLibraryItem | undefined; frameW: number; frameH: number;
}) {
  const fromLibrary = slot.source === "library";
  const libImage = useLibraryContentUrl(fromLibrary && item?.kind === "image" ? item.id : null, "image");
  const libFont = useLibraryContentUrl(fromLibrary && item?.kind === "text" && item.font_sha256 ? item.id : null, "font");
  const presetImage = usePresetAssetUrl(!fromLibrary && w.kind === "image" ? presetId : null, w.image_artifact_id ?? null);
  const presetFont = usePresetAssetUrl(!fromLibrary && w.kind === "text" ? presetId : null, w.font_artifact_id ?? null);
  const imageSrc = fromLibrary ? libImage : presetImage;
  const fontSrc = fromLibrary ? libFont : presetFont;
  const inputs = usePlacementInputs(w.id);
  const rect = resolveWatermarkRect(w, frameW, frameH, inputs);
  const placed = rect.width > 0 && rect.height > 0;
  return <div data-slot-id={slot.slot_id} data-testid={`preview-${slot.slot_id}-${frameW}`} className="absolute"
    // The rect is data, so it stays an inline style.
    style={{ left: `${rect.x * 100}%`, top: `${rect.y * 100}%`, width: `${rect.width * 100}%`, height: `${rect.height * 100}%`, visibility: placed ? "visible" : "hidden" }}>
    <WatermarkContent projectId="" watermark={{ ...w, rect }} outputHeight={frameH} imageSrc={imageSrc ?? undefined} fontSrc={fontSrc ?? undefined} />
  </div>;
}

/** The enabled watermarks of a preset, in the preset's order, on a portrait and a landscape sample frame. */
export function PresetWatermarkPreview({ presetId, slots, items }: { presetId: string | null; slots: WatermarkSlot[]; items: WatermarkLibraryItem[] | undefined }) {
  const t = useT();
  const byId = useMemo(() => new Map((items ?? []).map((i) => [i.id, i])), [items]);
  const drawn = slots.filter(slotEnabled).map((slot) => ({ slot, watermark: slotWatermark(slot, byId) })).filter((x): x is { slot: WatermarkSlot; watermark: Watermark } => x.watermark !== null);
  return <div data-slot="preset-watermark-preview" className="flex flex-col gap-2">
    <h3 className="text-base font-medium text-text-strong">{t("presetLibrary.preview.title")}</h3>
    <p className="text-sm text-muted">{t("presetLibrary.preview.help")}</p>
    <div className="flex flex-wrap items-end gap-4">
      {FRAMES.map((f) => <figure key={f.key} className="m-0 flex flex-col gap-1">
        <div role="img" aria-label={t(f.label)} className={cn("relative overflow-hidden rounded-md border border-border bg-neutral-800", f.box)}
          // The frame's shape is data, so it stays an inline style.
          style={{ aspectRatio: `${f.width} / ${f.height}` }}>
          {drawn.map(({ slot, watermark }) => <FrameWatermark key={slot.slot_id} presetId={presetId} slot={slot} watermark={watermark}
            item={slot.library_id ? byId.get(slot.library_id) : undefined} frameW={f.width} frameH={f.height} />)}
        </div>
        <figcaption className="text-xs text-muted">{t(f.label)}</figcaption>
      </figure>)}
    </div>
  </div>;
}

/**
 * The preset's ordered watermark list (design 7.7): library items and the preset's own watermarks, each with an on/off switch,
 * in the order the render draws them. Drawing the preset's own watermarks happens on the region editor of the preset editor.
 */
export function PresetWatermarkSlots({ presetId, slots, onChange, selectedId, onSelect }: {
  presetId: string | null;
  slots: WatermarkSlot[];
  onChange(slots: WatermarkSlot[]): void;
  /** The inline watermark being edited (its `inline.id`). */
  selectedId: string | null;
  onSelect(inlineId: string): void;
}) {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const uid = useId();
  const library = useResource(() => listWatermarkItems(api), [api, generation]);
  const items = library.data;
  const byId = useMemo(() => new Map((items ?? []).map((i) => [i.id, i])), [items]);
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);

  const patch = (index: number, change: Partial<WatermarkSlot>) => onChange(slots.map((s, i) => (i === index ? { ...s, ...change } : s)));
  // An inline watermark has its own switch too; the slot and the watermark go on and off together, so the box shows what is drawn.
  const toggle = (index: number, on: boolean) => {
    const slot = slots[index];
    patch(index, slot.inline ? { enabled: on, inline: { ...slot.inline, enabled: on } } : { enabled: on });
  };
  const closePicker = () => { setPicking(false); setPicked([]); };
  const addPicked = () => { if (picked.length) onChange(libraryAdded(slots, picked)); closePicker(); };

  return <div data-slot="preset-watermark-slots" className="flex flex-col gap-3">
    <p className="text-sm text-muted">{t("presetLibrary.slots.help")}</p>
    <ErrorBanner error={library.error} onRetry={() => void library.reload()} />
    {slots.length === 0 ? <p className="text-sm text-muted">{t("presetLibrary.slots.empty")}</p>
      : <ol aria-label={t("presetLibrary.slots.list")} className="m-0 flex list-none flex-col gap-2 p-0">
        {slots.map((slot, i) => {
          const library_ = slot.source === "library";
          const item = library_ && slot.library_id ? byId.get(slot.library_id) : undefined;
          const missing = library_ && !item && items !== undefined;
          const name = library_ ? item?.name ?? t("presetLibrary.slots.slotName", { n: i + 1 }) : t("presetLibrary.slots.slotName", { n: i + 1 });
          const inlineId = slot.inline?.id ?? null;
          const selected = inlineId !== null && inlineId === selectedId;
          return <li key={slot.slot_id} data-slot-id={slot.slot_id} className={cn("flex flex-col gap-1 rounded-md border border-border px-3 py-2", selected && "border-accent")}>
            <div className="flex flex-wrap items-center gap-2">
              <Checkbox id={`${uid}-${slot.slot_id}`} aria-label={t("presetLibrary.slots.enable", { name })} checked={slotEnabled(slot)} onCheckedChange={(c) => toggle(i, c === true)} />
              {inlineId ? <Button type="button" variant="ghost" size="sm" aria-pressed={selected} className="min-w-0 truncate" onClick={() => onSelect(inlineId)}>{name}</Button>
                : <span className="min-w-0 truncate text-base text-text">{name}</span>}
              <span className="rounded-sm bg-surface-2 px-1.5 py-0.5 text-xs text-muted">{t(library_ ? "presetLibrary.slots.libraryBadge" : "presetLibrary.slots.inlineBadge")}</span>
              {item && <span className="text-xs text-muted">{t(item.kind === "text" ? "presetLibrary.slots.kindText" : "presetLibrary.slots.kindImage")}</span>}
              <div className="ml-auto flex items-center gap-1">
                <IconButton icon={Icons.expand} className="rotate-180" variant="ghost" size="sm" disabled={i === 0} label={t("presetLibrary.slots.moveUp", { name })} onClick={() => onChange(moveSlot(slots, i, i - 1))} />
                <IconButton icon={Icons.expand} variant="ghost" size="sm" disabled={i === slots.length - 1} label={t("presetLibrary.slots.moveDown", { name })} onClick={() => onChange(moveSlot(slots, i, i + 1))} />
                <IconButton icon={Icons.delete} variant="destructive" size="sm" label={t("presetLibrary.slots.remove", { name })} onClick={() => onChange(slots.filter((_, j) => j !== i))} />
              </div>
            </div>
            {missing && <p role="alert" className="text-sm text-danger">{t("presetLibrary.slots.missingItem")}</p>}
          </li>;
        })}
      </ol>}
    <div className="flex flex-wrap items-center gap-2">
      <Button type="button" variant="outline" size="sm" aria-expanded={picking} onClick={() => (picking ? closePicker() : setPicking(true))}>
        <Icons.add aria-hidden="true" />{t("presetLibrary.slots.addFromLibrary")}
      </Button>
      <Button asChild variant="outline" size="sm"><Link to={paths.watermarks}><Icons.watermark aria-hidden="true" />{t("presetLibrary.slots.openLibrary")}</Link></Button>
    </div>
    {picking && <div role="group" aria-label={t("presetLibrary.slots.pickerTitle")} className="flex flex-col gap-2 rounded-md border border-border p-3">
      <p className="text-sm text-muted">{t("presetLibrary.slots.pickerHelp")}</p>
      {items && items.length === 0 && <p className="text-sm text-muted">{t("presetLibrary.slots.pickerEmpty")}</p>}
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {(items ?? []).map((item) => <li key={item.id} className="flex items-center gap-2">
          <Checkbox id={`${uid}-pick-${item.id}`} aria-label={t("presetLibrary.slots.pickerItem", { name: item.name })} checked={picked.includes(item.id)}
            onCheckedChange={(c) => setPicked((p) => (c === true ? [...p, item.id] : p.filter((x) => x !== item.id)))} />
          <label htmlFor={`${uid}-pick-${item.id}`} className="text-base text-text">{item.name}</label>
          <span className="text-xs text-muted">{t(item.kind === "text" ? "presetLibrary.slots.kindText" : "presetLibrary.slots.kindImage")}</span>
        </li>)}
      </ul>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={closePicker}>{t("presetLibrary.slots.pickerCancel")}</Button>
        <Button type="button" size="sm" disabled={picked.length === 0} onClick={addPicked}>{t("presetLibrary.slots.pickerAdd")}</Button>
      </div>
    </div>}
    <PresetWatermarkPreview presetId={presetId} slots={slots} items={items} />
  </div>;
}
