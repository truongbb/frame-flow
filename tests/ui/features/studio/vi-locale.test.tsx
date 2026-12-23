import { beforeEach, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import { useSyncStore } from "@/features/jobs/sync-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useConnectionStore } from "@/lib/connection-store";
import { renderStudio, studioApi } from "./support";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset(); });

it("renders the studio in Vietnamese with no English UI copy", async () => {
  renderStudio({ api: studioApi(), locale: "vi" });
  for (const name of ["Vùng & che", "Kiểu chữ", "Phụ đề", "Âm thanh & giọng", "AI", "Nhật ký"])
    expect(await screen.findByRole("button", { name })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Lưu" })).toBeInTheDocument();
  for (const name of ["Save", "Undo", "Redo", "More actions", "Regions & masks", "Subtitles", "Audio & voice", "Logs"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(document.body).not.toHaveTextContent(/\b(Save|Saved|Subtitles|Unsaved changes|Start processing|Regions & masks|Text style)\b/);
});
