import js from "@eslint/js";
import globals from "globals";
import tseslint from "typescript-eslint";
import hooks from "eslint-plugin-react-hooks";
import refresh from "eslint-plugin-react-refresh";
import frameflow from "./eslint/frameflow-ui.js";

// Files that still hold user-visible JSX literals. Remove a file in the same
// commit that translates it; P4 empties the list.
export const LEGACY_UNTRANSLATED = [
  "src/app/SidecarGate.tsx",
  "src/features/ai/AIRunChanges.tsx",
  "src/features/ai/AIRunPanel.tsx",
  "src/features/ai/ApprovalPage.tsx",
  "src/features/ai/ReviewGuidance.tsx",
  "src/features/diagnostics/DiagnosticsPage.tsx",
  "src/features/diagnostics/ModelsDirSetting.tsx",
  "src/features/editor/ApproximationNotice.tsx",
  "src/features/editor/AudioInspector.tsx",
  "src/features/editor/EditorPage.tsx",
  "src/features/editor/OverlayInspector.tsx",
  "src/features/editor/SubtitleInspector.tsx",
  "src/features/editor/SubtitleTimeline.tsx",
  "src/features/editor/preview/SubtitleLayer.tsx",
  "src/features/editor/preview/VideoCanvas.tsx",
  "src/features/jobs/BatchReviewPage.tsx",
  "src/features/jobs/JobActions.tsx",
  "src/features/jobs/RetryDialog.tsx",
  "src/features/presets/GlossaryEditor.tsx",
  "src/features/presets/PresetAssetField.tsx",
  "src/features/presets/PresetEditor.tsx",
  "src/features/presets/PresetsPage.tsx",
  "src/features/projects/CreateProjectDialog.tsx",
  "src/features/projects/DeleteWorkspaceButton.tsx",
  "src/features/projects/ProjectRoute.tsx",
  "src/features/projects/ProjectsPage.tsx",
  "src/features/settings/AIConnectionsSection.tsx",
  "src/features/settings/AboutSection.tsx",
  "src/features/settings/ModelOnboarding.tsx",
  "src/features/settings/ModelsSection.tsx",
  "src/features/settings/PendingChargesSection.tsx",
  "src/features/settings/ProvidersSection.tsx",
  "src/features/settings/SettingsPage.tsx",
  "src/features/settings/SourceCredentialsSection.tsx",
  "src/features/settings/ToolsSection.tsx",
  "src/features/settings/WorkflowSection.tsx",
  "src/features/sources/AIChosenSettings.tsx",
  "src/features/sources/BatchIntakePage.tsx",
  "src/features/sources/BatchSources.tsx",
  "src/features/sources/ExtractionSetupPage.tsx",
  "src/features/sources/LibraryPage.tsx",
  "src/features/sources/PipelineStartDialog.tsx",
  "src/features/sources/SourceCard.tsx",
  "src/features/sources/SourceLayout.tsx",
  "src/features/sources/SourceLogsPage.tsx",
  "src/features/sources/VideoSetupPage.tsx",
  "src/features/sources/VoiceEngineField.tsx",
  "src/features/sources/WorkflowModePicker.tsx",
  "src/lib/ui/FramePicker.tsx",
  "src/lib/ui/JobProgress.tsx",
  "src/lib/ui/Modal.tsx",
  "src/lib/ui/WorkspaceIllustration.tsx",
];

export default tseslint.config(
  { ignores: ["dist/**", "src-tauri/**", "src/lib/api/schema.d.ts"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  { files: ["**/*.{ts,tsx,js,mjs}", "../../tests/ui/**/*.{ts,tsx}"], languageOptions: { globals: { ...globals.browser, ...globals.node } } },
  { files: ["src/**/*.{ts,tsx}"], plugins: { "react-hooks": hooks, "react-refresh": refresh }, rules: { ...hooks.configs.recommended.rules, "react-refresh/only-export-components": ["warn", { allowConstantExport: true }] } },
  { files: ["src/**/*.{ts,tsx}"], plugins: { frameflow }, rules: { "frameflow/no-arbitrary-values": "error" } },
  { files: ["src/**/*.tsx"], ignores: LEGACY_UNTRANSLATED, rules: { "frameflow/no-jsx-literals": "error" } },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/components/**"],
    rules: { "no-restricted-imports": ["error", { paths: [{ name: "lucide-react", message: "Import icons from @/components/app/icons." }] }] },
  },
);
