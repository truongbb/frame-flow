import { beforeEach, expect, it } from "vitest";
import { setActiveLocale, translateIn } from "@/i18n";
import { attentionLabel, jobKindLabel, jobStateLabel } from "@/features/jobs/states";
import { batchStatusLabel } from "@/features/jobs/status-tones";

beforeEach(() => setActiveLocale("en"));
it("keeps the English job copy", () => {
  expect(jobStateLabel("running")).toBe(translateIn("en", "jobs.states.running"));
  expect(jobKindLabel(null)).toBe("—");
  expect(attentionLabel("SPEND_CAP_REACHED")).toBe("Daily spend cap reached");
  expect(attentionLabel("SOME_NEW_REASON")).toBe("Some new reason");
  expect(batchStatusLabel("needs_review")).toBe("Needs review");
});
it("follows the active locale", () => {
  setActiveLocale("vi");
  expect(attentionLabel("PROVIDER_OUTCOME_UNKNOWN")).toBe(translateIn("vi", "batch.jobs.attention.PROVIDER_OUTCOME_UNKNOWN"));
  expect(attentionLabel("PROVIDER_OUTCOME_UNKNOWN")).not.toBe("Provider request outcome unknown — retry may charge again");
  expect(batchStatusLabel("failed")).toBe(translateIn("vi", "library.batchStatus.failed"));
});
