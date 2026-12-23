import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";
import { AIChosenSettings } from "@/features/sources/AIChosenSettings";
import type { MusicMode } from "@/lib/api/types";
import { fx } from "../../support/fixtures";

function show(musicMode: MusicMode, ranByAI = true) {
  const spec = structuredClone(DEFAULT_RENDER_SPEC);
  spec.audio = { ...spec.audio, music_mode: musicMode };
  const draft = { render_spec: spec, localization_settings: null } as never;
  const detail = fx.sourceDetail({
    extraction_config: null,
    ai_run: ranByAI ? { id: "r1", mode: "ai_auto", state: "completed", step: "completed", detail: null, turn_count: 3, max_turns: 40 } : null,
  } as never);
  render(<AIChosenSettings draft={draft} detail={detail} onSwitch={() => undefined} />);
}

it("shows Tách nhạc only when the AI chose a separated mix", () => {
  // I4: the default "original" is not an AI choice.
  show("original");
  expect(screen.queryByText("Music separation")).not.toBeInTheDocument();
});

it("shows the music mode the AI set through run_separation", () => {
  show("background_only");
  expect(screen.getByText("Music separation")).toBeInTheDocument();
  expect(screen.getByText("Remove the voice, keep the music")).toBeInTheDocument();
});

it("never shows a music mode before the AI has run", () => {
  show("background_only", false);
  expect(screen.queryByText("Music separation")).not.toBeInTheDocument();
});
