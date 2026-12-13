import { AboutSection } from "./AboutSection";
import { ModelsSection } from "./ModelsSection";
import { PendingChargesSection } from "./PendingChargesSection";
import { ProvidersSection } from "./ProvidersSection";
import { SourceCredentialsSection } from "./SourceCredentialsSection";
import { ToolsSection } from "./ToolsSection";

const SECTIONS: [string, string][] = [
  ["settings-providers", "Providers"], ["settings-cookies", "Source cookies"], ["settings-tools", "Download tool"],
  ["settings-models", "Models"], ["settings-pending", "Unknown outcomes"], ["settings-about", "About"],
];

/** App-wide settings. Each section loads and fails on its own; only the pending-charges scan uses the open project. */
export function SettingsPage() {
  return <>
    <div className="page-heading"><div><div className="eyebrow">MAKE IT YOURS</div><h1>Settings</h1>
      <p>Providers and spending, download access, local models and engine status for this computer.</p></div></div>
    <nav className="settings-nav" aria-label="Settings sections">
      {SECTIONS.map(([id, label]) => <button key={id} type="button" className="settings-nav-item"
        onClick={() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" })}>{label}</button>)}
    </nav>
    <ProvidersSection />
    <SourceCredentialsSection />
    <ToolsSection />
    <ModelsSection />
    <PendingChargesSection />
    <AboutSection />
  </>;
}
