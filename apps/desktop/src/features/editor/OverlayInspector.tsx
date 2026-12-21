import { useState } from "react";
import { useStore } from "zustand";
import type { StoreApi } from "zustand/vanilla";
import type { ApiLike } from "@/lib/api/api-like";
import type { Mask, Watermark } from "@/lib/api/types";
import type { components } from "@/lib/api/schema";
import type { EditorStoreState } from "./store";
import {
  applySubtitleRegion,
  removeMask,
  removeWatermark,
  updateTransform,
  upsertMask,
  upsertWatermark,
} from "./model";
import { formatTimecode } from "./SubtitleTimeline";
import type { StageMode } from "./preview/geometry";
import { paths } from "@/app/paths";
import { isApiError } from "@/lib/api/errors";

export function OverlayInspector({
  store,
  api,
  projectId,
  sourceId,
  onModeChange,
}: {
  store: StoreApi<EditorStoreState>;
  api: ApiLike;
  projectId: string;
  sourceId?: string;
  onModeChange(mode: StageMode): void;
}) {
  const draft = useStore(store, (s) => s.history?.present);
  const selected = useStore(store, (s) => s.selection.overlayId);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [speedInput, setSpeedInput] = useState<string | null>(null);
  const [speedError, setSpeedError] = useState<string | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [regionError, setRegionError] = useState<string | null>(null);
  const [regionNeedsOcr, setRegionNeedsOcr] = useState(false);
  if (!draft) return null;
  const recalcRegion = async () => {
    if (!sourceId) return;
    setDetecting(true);
    setRegionError(null);
    setRegionNeedsOcr(false);
    try {
      let found: components["schemas"]["SubtitleRegionResponse"];
      try {
        found = await api.get<components["schemas"]["SubtitleRegionResponse"]>(
          `/sources/${encodeURIComponent(sourceId)}/subtitle-region`, { projectId },
        );
      } catch (e) {
        if (!(isApiError(e) && e.status === 404)) throw e;
        found = await api.post<components["schemas"]["SubtitleRegionResponse"]>(
          `/sources/${encodeURIComponent(sourceId)}/subtitle-region/detect`, {}, { projectId },
        );
      }
      store.getState().apply((d) => applySubtitleRegion(d, found.subtitle_box, found.keyframes));
    } catch (e) {
      const message = e instanceof Error ? e.message : "Could not recalculate the subtitle region.";
      const needsOcr = isApiError(e) && (e.status === 404 || e.status === 503)
        && /caption positions|visible captions|OCR|ocr library/i.test(message);
      setRegionNeedsOcr(needsOcr);
      setRegionError(needsOcr
        ? "Chưa có dữ liệu vị trí chữ gốc. Chạy OCR để tìm vùng subtitle rồi quay lại tính lại."
        : message);
    } finally {
      setDetecting(false);
    }
  };
  const mask = draft.render_spec.masks.find((m) => m.id === selected);
  const watermark = draft.render_spec.watermarks.find((w) => w.id === selected);
  const editMask = (patch: Partial<Mask>) => {
    if (mask)
      store.getState().apply((d) => upsertMask(d, { ...mask, ...patch }));
  };
  const editWatermark = (patch: Partial<Watermark>) => {
    if (watermark)
      store
        .getState()
        .apply((d) => upsertWatermark(d, { ...watermark, ...patch }));
  };
  const addWatermark = (w: Watermark) => {
    store.getState().apply((d) => upsertWatermark(d, w));
    store.getState().select({ overlayId: w.id });
  };
  const importImage = async (file: File) => {
    setUploading(true);
    setError(null);
    try {
      const body = new FormData();
      body.append("kind", "watermark");
      body.append("file", file);
      const a = await api.postForm<components["schemas"]["Artifact"]>(
        `/projects/${encodeURIComponent(projectId)}/assets`,
        body,
        { projectId },
      );
      addWatermark({
        id: crypto.randomUUID(),
        kind: "image",
        image_artifact_id: a.id,
        rect: { x: 0.75, y: 0.05, width: 0.2, height: 0.15 },
        enabled: true,
        opacity: 1,
        text: null,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Image upload failed");
    } finally {
      setUploading(false);
    }
  };
  return (
    <section aria-label="Overlays" className="editor-inspector">
      <h3>Overlays & framing</h3>
      <p className="field-help">Hide source text with a mask, or add text and image watermarks. Select a layer to edit it.</p>
      {sourceId && (
        <div className="editor-region-recalc">
          <button type="button" className="button secondary" disabled={detecting} onClick={() => void recalcRegion()}
            title="Detect again where the original captions sit most of the time, from the subtitle extraction">
            {detecting ? "Đang tính…" : "Tính lại vùng sub"}
          </button>
          <p className="field-help">Đặt vùng sub (nơi hiện sub Việt và bị làm mờ) về chỗ chữ gốc hiện lâu nhất. Bấm Save để lưu.</p>
          {regionError && <div role="alert" className="field-error">
            <p>{regionError}</p>
            {regionNeedsOcr && <a className="button secondary small" href={`#${paths.extraction(projectId, sourceId)}`}>Mở OCR extraction</a>}
          </div>}
        </div>
      )}
      <div className="section-actions editor-layer-actions">
        <button
          type="button"
          className="button secondary"
          title="Blur or cover a region of the source video"
          onClick={() => {
            const id = crypto.randomUUID();
            store.getState().apply((d) =>
              upsertMask(d, {
                id,
                rect: { x: 0.1, y: 0.8, width: 0.8, height: 0.12 },
                mode: "blur",
                fill_rgba: null,
                blur_radius: 20,
                enabled: true,
              }),
            );
            store.getState().select({ overlayId: id });
          }}
        >
          Add mask
        </button>
        <button
          type="button"
          className="button secondary"
          title="Add a text watermark over the video"
          onClick={() =>
            addWatermark({
              id: crypto.randomUUID(),
              kind: "text",
              text: "Your watermark",
              image_artifact_id: null,
              rect: { x: 0.7, y: 0.05, width: 0.25, height: 0.1 },
              enabled: true,
              opacity: 1,
            })
          }
        >
          Add text
        </button>
        <label className="button secondary" title="Import an image watermark or logo">
          Add image
          <input
            aria-label="Add image watermark"
            type="file"
            accept="image/png,image/jpeg,image/webp"
            disabled={uploading}
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void importImage(f);
              e.target.value = "";
            }}
          />
        </label>
      </div>
      <label className="editor-field">
        Overlay
        <select
          aria-label="Selected overlay"
          value={selected ?? ""}
          onChange={(e) =>
            store.getState().select({ overlayId: e.target.value || null })
          }
        >
          <option value="">Choose overlay</option>
          {draft.render_spec.masks.map((m, i) => (
            <option key={m.id} value={m.id}>
              Mask {i + 1}
            </option>
          ))}
          {draft.render_spec.watermarks.map((w, i) => (
            <option key={w.id} value={w.id}>
              Watermark {i + 1}
            </option>
          ))}
        </select>
      </label>
      {mask && (
        <fieldset className="inspector-group">
          <legend>Mask</legend>
          {!!mask.keyframes?.length && (
            <>
              <p className="field-help">Automatic subtitle cover · {mask.keyframes.length} timed areas. Scrub the video to review each position.</p>
              <button className="button" type="button" onClick={() => editMask({ keyframes: [] })}>Use static area</button>
              <p className="field-help">Dragging this cover switches it to a static area.</p>
            </>
          )}
          <label className="editor-toggle">
            Enabled
            <input
              type="checkbox"
              checked={mask.enabled}
              onChange={(e) => editMask({ enabled: e.target.checked })}
            />
          </label>
          <label>
            Mode
            <select
              value={mask.mode}
              onChange={(e) =>
                editMask(
                  e.target.value === "solid"
                    ? {
                        mode: "solid",
                        fill_rgba: mask.fill_rgba ?? "#000000FF",
                        blur_radius: null,
                      }
                    : { mode: "blur", blur_radius: 20, fill_rgba: null },
                )
              }
            >
              <option value="blur">Blur</option>
              <option value="solid">Solid</option>
            </select>
          </label>
          {mask.mode === "solid" ? (
            <label>
              Fill color
              <input
                aria-label="Mask fill"
                value={mask.fill_rgba ?? "#000000FF"}
                onChange={(e) =>
                  /^#[0-9A-Fa-f]{8}$/.test(e.target.value)
                    ? editMask({ fill_rgba: e.target.value })
                    : setError("Use #RRGGBBAA")
                }
              />
            </label>
          ) : (
            <label>
              Blur radius
              <input
                type="number"
                min="1"
                max="100"
                value={mask.blur_radius ?? 20}
                onChange={(e) => {
                  const n = Number(e.target.value);
                  if (n >= 1 && n <= 100) editMask({ blur_radius: n });
                }}
              />
            </label>
          )}
          {mask.id === draft.render_spec.subtitle_box_mask_id ? (
            <p className="field-help">
              This mask hides the original subtitles. OCR can follow their positions over time. Move or remove the subtitle box in Video setup.
            </p>
          ) : (
            <button
              className="button danger"
              type="button"
              onClick={() =>
                store.getState().apply((d) => removeMask(d, mask.id))
              }
            >
              Delete mask
            </button>
          )}
        </fieldset>
      )}
      {watermark && (
        <fieldset className="inspector-group">
          <legend>Watermark</legend>
          {watermark.kind === "text" && (
            <label>
              Watermark text
              <input
                value={watermark.text ?? ""}
                onChange={(e) => editWatermark({ text: e.target.value })}
              />
            </label>
          )}
          <label className="editor-range-field">
            Opacity
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              value={watermark.opacity}
              onChange={(e) =>
                editWatermark({ opacity: Number(e.target.value) })
              }
            />
          </label>
          <label className="editor-toggle">
            Enabled
            <input
              type="checkbox"
              checked={watermark.enabled}
              onChange={(e) => editWatermark({ enabled: e.target.checked })}
            />
          </label>
          <button
            type="button"
            className="button danger"
            onClick={() =>
              store.getState().apply((d) => removeWatermark(d, watermark.id))
            }
          >
            Delete watermark
          </button>
        </fieldset>
      )}
      <div className="inspector-group">
      <h4>Framing</h4>
      <label className="editor-field" title="Choose the output aspect ratio. Custom lets you drag or enter an exact crop.">
        Crop preset
        <select
          value={draft.render_spec.transform.crop_preset}
          onChange={(e) => {
            const preset = e.target
              .value as typeof draft.render_spec.transform.crop_preset;
            store.getState().apply((d) =>
              updateTransform(d, {
                crop_preset: preset,
                crop_rect:
                  preset === "custom"
                    ? (d.render_spec.transform.crop_rect ?? {
                        x: 0,
                        y: 0,
                        width: 1,
                        height: 1,
                      })
                    : null,
              }),
            );
            onModeChange(preset === "custom" ? "source" : "output");
          }}
        >
          {["original", "9:16", "16:9", "1:1", "4:5", "custom"].map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>
      {draft.render_spec.transform.crop_preset === "custom" && (
        <div className="editor-field-grid">
          {(["x", "y", "width", "height"] as const).map((k) => (
            <label key={k} className="editor-field">
              Crop {k}
              <input
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={
                  draft.render_spec.transform.crop_rect?.[k] ??
                  (k === "width" || k === "height" ? 1 : 0)
                }
                onChange={(e) => {
                  const rect = {
                    ...(draft.render_spec.transform.crop_rect ?? {
                      x: 0,
                      y: 0,
                      width: 1,
                      height: 1,
                    }),
                    [k]: Number(e.target.value),
                  };
                  if (
                    rect.x >= 0 &&
                    rect.y >= 0 &&
                    rect.width > 0 &&
                    rect.height > 0 &&
                    rect.x + rect.width <= 1 &&
                    rect.y + rect.height <= 1
                  )
                    store
                      .getState()
                      .apply((d) => updateTransform(d, { crop_rect: rect }));
                  else setError("Crop must stay inside the source frame");
                }}
              />
            </label>
          ))}
        </div>
      )}
      <label className="editor-toggle" title="Flip the video horizontally">
        <input
          type="checkbox"
          checked={draft.render_spec.transform.mirror}
          onChange={(e) =>
            store
              .getState()
              .apply((d) => updateTransform(d, { mirror: e.target.checked }))
          }
        />
        Mirror
      </label>
      </div>
      <div className="inspector-group editor-speed-control">
        <div className="editor-speed-header">
          <label htmlFor="editor-video-speed">Speed</label>
          <label className="editor-speed-number">
            <input
              id="editor-video-speed"
              aria-label="Video speed multiplier"
              type="number"
              min="0.5"
              max="2"
              step="0.05"
              value={speedInput ?? draft.render_spec.transform.speed}
              aria-invalid={speedError ? true : undefined}
              aria-describedby="editor-speed-help"
              onChange={(e) => {
                const value = e.target.value;
                setSpeedInput(value);
                const speed = Number(value);
                if (value === "" || !Number.isFinite(speed) || speed < 0.5 || speed > 2) {
                  setSpeedError("Enter a speed between 0.5 and 2.");
                  return;
                }
                setSpeedError(null);
                store.getState().apply((d) => updateTransform(d, { speed }), "transform:speed");
              }}
              onBlur={() => { if (!speedError) setSpeedInput(null); }}
            /><span aria-hidden="true">×</span>
          </label>
        </div>
        <input
          aria-label="Video speed"
          type="range"
          min="0.5"
          max="2"
          step="0.05"
          value={draft.render_spec.transform.speed}
          onChange={(e) => {
            setSpeedInput(null);
            setSpeedError(null);
            store
              .getState()
              .apply(
                (d) => updateTransform(d, { speed: Number(e.target.value) }),
                "transform:speed",
              );
          }}
        />
      <p id="editor-speed-help" className="field-help">1× is normal speed. Higher values shorten the whole video.</p>
      {speedError && <p role="alert" className="field-error">{speedError}</p>}
      <p className="editor-duration">
        Output duration ≈{" "}
        {formatTimecode(
          (draft.base.duration_ms ?? 0) / draft.render_spec.transform.speed,
        )}
      </p>
      </div>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
    </section>
  );
}
