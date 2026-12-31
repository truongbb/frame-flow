import { AIConnectionsSection } from "./AIConnectionsSection";
import { AboutSection } from "./AboutSection";
import { AutoModeSection } from "./AutoModeSection";
import { GeneralSection } from "./GeneralSection";
import { ModelsSection } from "./ModelsSection";
import { ProvidersSection } from "./ProvidersSection";
import { SourceCredentialsSection } from "./SourceCredentialsSection";
import { ToolsSection } from "./ToolsSection";
import { WorkflowSection } from "./WorkflowSection";
import { useSearchParams } from "react-router";
import { useState, type ReactNode } from "react";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { PageHeader } from "@/components/app/PageHeader";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useT, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";

const SECTIONS: { id: string; label: MessageKey; icon: LucideIcon }[] = [
  { id: "general", label: "nav.settingsSections.general", icon: Icons.settings },
  { id: "providers", label: "nav.settingsSections.providers", icon: Icons.provider },
  { id: "workflow", label: "nav.settingsSections.workflow", icon: Icons.workflow },
  { id: "auto-mode", label: "nav.settingsSections.autoMode", icon: Icons.autoRun },
  { id: "ai-connections", label: "nav.settingsSections.aiConnections", icon: Icons.ai },
  { id: "cookies", label: "nav.settingsSections.cookies", icon: Icons.cookies },
  { id: "tools", label: "nav.settingsSections.tools", icon: Icons.tools },
  { id: "about", label: "nav.settingsSections.about", icon: Icons.info },
];

/** Providers and models share one entry with two tabs; each keeps its own `?section=` address, which other screens link to. */
const PROVIDER_TABS: { id: string; label: MessageKey; icon: LucideIcon; content: ReactNode }[] = [
  { id: "providers", label: "settings.providers.title", icon: Icons.provider, content: <ProvidersSection /> },
  { id: "models", label: "settings.models.title", icon: Icons.models, content: <ModelsSection /> },
];
const isProviderTab = (id: string) => PROVIDER_TABS.some((tab) => tab.id === id);

/** App-wide settings. Each section loads and fails on its own; only the pending-charges scan uses the open project. */
export function SettingsPage() {
  const t = useT();
  const [params, setParams] = useSearchParams();
  // `pending` was the old address of the unknown-outcome charges, which now live with the providers.
  const asked = params.get("section") ?? "general";
  const requested = asked === "pending" ? "providers" : asked;
  const section = SECTIONS.some(({ id }) => id === requested) || isProviderTab(requested) ? requested : "general";
  const entry = isProviderTab(section) ? "providers" : section;
  const [visited, setVisited] = useState(() => new Set([section]));
  if (!visited.has(section)) setVisited(new Set(visited).add(section));
  const sections = { general: <GeneralSection />, workflow: <WorkflowSection active={section === "workflow"} />, "auto-mode": <AutoModeSection active={section === "auto-mode"} />, "ai-connections": <AIConnectionsSection />, cookies: <SourceCredentialsSection />, tools: <ToolsSection />, about: <AboutSection /> };
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title={t("settings.page.title")} description={t("settings.page.description")} />
      <div className="flex items-start gap-6">
        <nav aria-label={t("settings.page.nav")} className="flex w-52 shrink-0 flex-col gap-1">
          {SECTIONS.map(({ id, label, icon: Icon }) => (
            <Button key={id} type="button" variant="ghost" aria-pressed={entry === id}
              className={cn("w-full justify-start", entry === id && "bg-accent-tint text-accent-strong")}
              onClick={() => setParams({ section: id })}>
              <Icon aria-hidden="true" />{t(label)}
            </Button>
          ))}
        </nav>
        <div className="min-w-0 flex-1">
          {PROVIDER_TABS.some(({ id }) => visited.has(id)) && <div hidden={entry !== "providers"}>
            <Tabs value={isProviderTab(section) ? section : "providers"} onValueChange={(id) => setParams({ section: id })} className="gap-4">
              <TabsList variant="line" aria-label={t("nav.settingsSections.providers")}>
                {PROVIDER_TABS.map(({ id, label, icon: Icon }) => <TabsTrigger key={id} value={id}><Icon aria-hidden="true" />{t(label)}</TabsTrigger>)}
              </TabsList>
              {/* Like the other sections: an opened tab stays mounted, so its unsaved edits survive. */}
              {PROVIDER_TABS.map(({ id, content }) => visited.has(id) && <TabsContent key={id} value={id} forceMount hidden={section !== id}>{content}</TabsContent>)}
            </Tabs>
          </div>}
          {Object.entries(sections).filter(([key]) => visited.has(key)).map(([key, content]) => <div key={key} hidden={section !== key}>{content}</div>)}
        </div>
      </div>
    </div>
  );
}
