# Multi-region subtitles: design (28/12/2026)

## Intent
The user only uses AI auto. Two problems with how FrameFlow handles burned-in captions today:

1. **Only one caption region.** Short videos often have several caption regions on screen at
   the same time: dialogue in a white box near the bottom, plus a name card ("Đức Đức 8 tuổi")
   in a yellow box at the side. The user wants each region translated and shown in its own
   place, the way the reference Facebook video does.
2. **Scene text is mistaken for captions.** A poster or shop sign in the scene got blurred
   because OCR treated it as a caption. Only real overlay captions may be covered.

## Current state (verified in code)
- `media/extraction/backends/rapidocr.py` `recognize_subtitles` picks **one** best band per frame
  by a geometry score. In a frame without a caption, a wide centred poster band can win.
- `media/extraction/ocr.py` `run_ocr` merges those single-band samples into one cue track and
  stores per-cue `subtitle_keyframes` in `extraction.confidence_summary`.
- `media/extraction/cover.py` `main_region_keyframes` keeps only the region that is on screen
  longest and puts the subtitle box plus its linked blur there. `subtitle_cover == "follow"`
  covers every detected position, which includes false ones.
- `Segment` (`domain/segment.py`) has no region. Render places every cue in `subtitle_box` with
  one `SubtitleStyle`. Every segment is voiced unless `voice_enabled` is false.
- The AI has `get_frames` (vision) and `set_subtitle_layout`.

## Goals
- Detect every caption region: dialogue as well as labels, name cards and on-screen notes.
- Reject scene text: posters, signs, product packaging, UI chrome of a screen recording.
- Each region has its own cues (cues in different regions may overlap in time), its own cover
  (blur only during that region's captions), its own Vietnamese placement, and its own style.
- Only dialogue is voiced by default. Label regions are translated and shown, but not spoken.
- The user can see and fix it in the Studio: the region list with each region's kind, switching
  a region on or off, moving or resizing it, editing its style, and seeing which region a cue
  belongs to.

## Non-goals
- Tracking text that moves (scrolling or animated captions). A region is a fixed rectangle.
- Translating scene text.

## Anti-goals
- Blurring anything that is not a confirmed caption. When in doubt, leave it visible.
- Regressing single-region videos: they must behave as they do today.

## Approaches considered
1. **Heuristics only** (position stability, how often the text changes, glyph regularity). This
   is cheap, but a poster filmed by a static camera looks exactly like a name card.
2. **AI vision only** (ask the model to find regions in sampled frames). Boxes from the model are
   imprecise and costly, and it can miss short captions.
3. **Chosen: OCR proposes, AI vision confirms.** OCR tracks every text band over time and groups
   the bands into candidate regions, each with features. Clear dialogue tracks (stable position
   with frequently changing text) are pre-classified as dialogue. Every candidate is shown to the
   AI with frames that have the candidate's rectangle drawn on them. The AI labels each one
   `dialogue`, `label` or `scene` through a tool. Anything the AI has not confirmed is never
   covered (anti-goal above).

## Design
### Extraction
- OCR returns **all** bands per sampled frame. Each band gets its normalised rect, text and
  confidence; keep the existing row-merging and confidence threshold.
- A tracker assigns bands to **caption tracks** by spatial overlap (IoU or centre distance in
  units of glyph height) across samples. Each track is merged into cues on its own with the
  existing `merge_ocr_samples` logic.
- The features stored for each track: extent rect, total on-screen time, number of distinct
  texts, position jitter, mean glyph height, mean confidence, and up to 3 sample timestamps
  with their texts.
- Pre-classification: `dialogue_candidate` if the text changes often at a stable position,
  `unknown` otherwise. Tiny or very short tracks are dropped as noise.
- Store the tracks in `extraction.confidence_summary["caption_tracks"]` alongside the existing
  keys, which stay for backward compatibility. Every segment created from OCR gets its track
  id. Hybrid mode: ASR speech cues belong to the main dialogue track. OCR cues from other
  tracks are kept as OCR-only cues of their own track and never merged with ASR.

### Data model
- `segments.region_id TEXT NULL` (migration). NULL means the main subtitle region, so old data
  keeps working.
- Render spec value: the existing `subtitle_box` / `subtitle_box_mask_id` / `subtitle_style`
  remain the **main dialogue region**. A new `subtitle_regions: list[SubtitleRegion]` holds
  every additional region:
  `{id, kind: "dialogue" | "label", rect, mask_id (linked cover mask with keyframes),
  style: SubtitleStyle | None (None = inherit the main style), enabled, voice: bool}`.
  Scene-text tracks are not stored as regions. They are only remembered as rejected, so a
  re-run does not ask the AI about them again.
- User ownership follows the AI-auto re-run rules (user-set region rect or style fields are
  kept on an AI re-run).

### AI (AI auto)
- The source context lists the candidate tracks with their features.
- New tool `set_caption_regions` (or an extension of `set_subtitle_layout`): one entry per
  track id with `kind` (`dialogue` | `label` | `scene`), an optional style override (for
  example a yellow box with black text for a name card to echo the original), and `voice`.
  The engine builds the regions, cover masks and segment `region_id` from it.
- The prompt requires looking at frames (with the candidate rectangles drawn) before
  labelling. It names the rule "posters, signs, packaging and text that belongs to the filmed
  scene are `scene`; never cover them". The AI translates the label cues as well and keeps
  them short.
- `get_frames` can draw the candidate rectangles with their ids onto the returned frames (an
  optional parameter).

### Render
- One ASS style per region (inherit the main style, then apply the override). Each cue is
  placed in its region's rect, so cues of different regions overlap in time without libass
  pushing them apart (separate layers or explicit `\pos`).
- Each region's cover mask blurs only during that region's cue times.
- TTS / speech plan: segments whose region has `voice=false` are not voiced
  (`voice_enabled` is false by default for label regions).

### UI (Studio)
- The Regions panel lists the main region plus each additional region: kind badge
  (Thoại / Nhãn), on/off switch, and a voice toggle. Selecting a region selects its rect on
  the stage for moving and resizing, and points the Text style panel at that region's style
  ("Theo vùng chính" toggle = inherit).
- The cue list shows a small region tag on cues that are not in the main region.
- The stage preview draws each region's sample line in its own style.

## Left to the builder
Exact tracker thresholds; whether `set_caption_regions` is a new tool or part of
`set_subtitle_layout`; the ASS placement technique; how rejected tracks are remembered.
Tune the thresholds with fixtures built from the two reference situations: a dialogue box plus
a side name card, and dialogue plus a static poster in the scene.
