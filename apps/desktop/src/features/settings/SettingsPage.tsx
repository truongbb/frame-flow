import { AIConnectionsSection } from "./AIConnectionsSection";
import { AboutSection } from "./AboutSection";
import { GeneralSection } from "./GeneralSection";
import { ModelsSection } from "./ModelsSection";
import { PendingChargesSection } from "./PendingChargesSection";
import { ProvidersSection } from "./ProvidersSection";
import { SourceCredentialsSection } from "./SourceCredentialsSection";
import { ToolsSection } from "./ToolsSection";
import { WorkflowSection } from "./WorkflowSection";
import { useSearchParams } from "react-router";
import { useState } from "react";

const SECTIONS: [string, string][] = [
  ["settings-general", "General"], ["settings-providers", "Providers"], ["settings-workflow", "Workflow"], ["settings-ai-connections", "AI Connections"], ["settings-cookies", "Source cookies"], ["settings-tools", "Download tool"],
  ["settings-models", "Models"], ["settings-pending", "Unknown outcomes"], ["settings-about", "About"],
];

/** App-wide settings. Each section loads and fails on its own; only the pending-charges scan uses the open project. */
export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get("section") ?? "providers";
  const section = SECTIONS.some(([id]) => id === `settings-${requested}`) ? requested : "providers";
  const [visited, setVisited] = useState(() => new Set([section]));
  if (!visited.has(section)) setVisited(new Set(visited).add(section));
  const sections = { general: <GeneralSection />, workflow: <WorkflowSection active={section === "workflow"} />, "ai-connections": <AIConnectionsSection />, providers: <ProvidersSection />, cookies: <SourceCredentialsSection />, tools: <ToolsSection />, models: <ModelsSection />, pending: <PendingChargesSection />, about: <AboutSection /> };
  return <>
    <div className="page-heading"><div><div className="eyebrow">MAKE IT YOURS</div><h1>Settings</h1>
      <p>Providers and spending, download access, local models and engine status for this computer.</p></div></div>
    <nav className="settings-nav" aria-label="Settings sections">
      {SECTIONS.map(([id, label]) => <button key={id} type="button" className={`settings-nav-item ${section === id.replace("settings-", "") ? "is-active" : ""}`} aria-pressed={section === id.replace("settings-", "")}
        onClick={() => setParams({ section: id.replace("settings-", "") })}>{label}</button>)}
    </nav>
    <div className="settings-tabs-body">{Object.entries(sections).filter(([key]) => visited.has(key)).map(([key, content]) => <div key={key} hidden={section !== key}>{content}</div>)}</div>
  </>;
}
