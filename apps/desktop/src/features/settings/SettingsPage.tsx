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
import { Icons, type LucideIcon } from "@/components/app/icons";
import { PageHeader } from "@/components/app/PageHeader";
import { Button } from "@/components/ui/button";
import { useT, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";

const SECTIONS: { id: string; label: MessageKey; icon: LucideIcon }[] = [
  { id: "general", label: "nav.settingsSections.general", icon: Icons.settings },
  { id: "providers", label: "nav.settingsSections.providers", icon: Icons.provider },
  { id: "workflow", label: "nav.settingsSections.workflow", icon: Icons.workflow },
  { id: "ai-connections", label: "nav.settingsSections.aiConnections", icon: Icons.ai },
  { id: "cookies", label: "nav.settingsSections.cookies", icon: Icons.cookies },
  { id: "tools", label: "nav.settingsSections.tools", icon: Icons.tools },
  { id: "models", label: "nav.settingsSections.models", icon: Icons.models },
  { id: "pending", label: "nav.settingsSections.pending", icon: Icons.pendingCharge },
  { id: "about", label: "nav.settingsSections.about", icon: Icons.info },
];

/** App-wide settings. Each section loads and fails on its own; only the pending-charges scan uses the open project. */
export function SettingsPage() {
  const t = useT();
  const [params, setParams] = useSearchParams();
  const requested = params.get("section") ?? "providers";
  const section = SECTIONS.some(({ id }) => id === requested) ? requested : "providers";
  const [visited, setVisited] = useState(() => new Set([section]));
  if (!visited.has(section)) setVisited(new Set(visited).add(section));
  const sections = { general: <GeneralSection />, workflow: <WorkflowSection active={section === "workflow"} />, "ai-connections": <AIConnectionsSection />, providers: <ProvidersSection />, cookies: <SourceCredentialsSection />, tools: <ToolsSection />, models: <ModelsSection />, pending: <PendingChargesSection />, about: <AboutSection /> };
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("settings.page.title")} description={t("settings.page.description")} />
      <div className="flex items-start gap-6">
        <nav aria-label={t("settings.page.nav")} className="flex w-52 shrink-0 flex-col gap-1">
          {SECTIONS.map(({ id, label, icon: Icon }) => (
            <Button key={id} type="button" variant="ghost" aria-pressed={section === id}
              className={cn("w-full justify-start", section === id && "bg-accent-tint text-accent-strong")}
              onClick={() => setParams({ section: id })}>
              <Icon aria-hidden="true" />{t(label)}
            </Button>
          ))}
        </nav>
        <div className="min-w-0 flex-1">
          {Object.entries(sections).filter(([key]) => visited.has(key)).map(([key, content]) => <div key={key} hidden={section !== key}>{content}</div>)}
        </div>
      </div>
    </div>
  );
}
