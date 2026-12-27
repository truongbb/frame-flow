import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReviewGuidance } from "@/features/ai/ReviewGuidance";
import { aiRun } from "./fixtures";

const paused = (issues: Array<Record<string, unknown>>) =>
  aiRun({ state: "waiting_review", step: "review_required", error_detail: "The AI run exhausted its repair limit.", issues });

describe("why the AI paused", () => {
  it("lists what is left, counted, without opening the technical details", () => {
    render(<ReviewGuidance run={paused([
      { type: "audio_review_required", candidate_id: "a" }, { type: "audio_review_required", candidate_id: "b" },
      { type: "preview_review_required", detail: "Render and inspect the current preview output." },
    ])} />);
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("The AI used all of its repairs before finishing.");
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "the AI has not listened to 2 voice lines", "the AI has not checked the preview"]);
    expect(note).not.toHaveTextContent("The AI reported");
  });
  it("points to the technical details for problems the AI wrote itself", () => {
    render(<ReviewGuidance run={paused([{ issue: "timing_overflow", summary: "u4 exceeds its slot", status: "open" }])} />);
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("The AI reported 1 problem. Open Technical details below to read it.");
    expect(note).not.toHaveTextContent("u4 exceeds its slot");
  });
  it("keeps stale subtitle diagnostics short while retaining technical details elsewhere", () => {
    const detail = "Inconsistent segment state: Speech plan references inactive or unknown segments; "
      + "editor_revision=9, segment=22b7c8c4, and 184 active segments were inspected.";
    render(<ReviewGuidance run={aiRun({
      state: "waiting_review", step: "review_required", error_detail: detail, issues: [],
    })} />);
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("The subtitle list changed while AI was working");
    expect(note).not.toHaveTextContent("22b7c8c4");
  });
});
