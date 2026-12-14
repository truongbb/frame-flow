# Domain/render implementation report

Implemented optional subtitle box and background colour fields, source-to-output box geometry (crop, mirror, scale/pad, clipping), and shared `place_subtitles` ASS path for preview/render. Removed mandatory OCR preset region validation for setup defaults. Existing render-plan/domain tests pass (42 passed, 1 skipped).
