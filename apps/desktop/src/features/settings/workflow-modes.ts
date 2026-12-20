import type { WorkflowMode } from "@/lib/api/types";

/** Mode labels and one-line help, shared by Settings → Workflow and the per-video Setup page. */
export const WORKFLOW_MODES: { value: WorkflowMode; label: string; help: string }[] = [
  { value: "manual", label: "Manual", help: "Code chạy OCR → dịch → voice. Bạn tự duyệt." },
  { value: "ai_review", label: "AI review", help: "Code làm nháp, AI sửa và kiểm tra, dừng ở preview." },
  { value: "ai_auto", label: "AI auto", help: "AI làm từ đầu, dừng ở preview chờ bạn duyệt." },
];

export const workflowModeLabel = (mode: WorkflowMode): string => WORKFLOW_MODES.find((m) => m.value === mode)?.label ?? mode;
