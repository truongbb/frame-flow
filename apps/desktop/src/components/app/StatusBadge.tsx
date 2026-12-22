import type { ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import type { LucideIcon } from "./icons";

export interface StatusBadgeProps {
  tone: "neutral" | "accent" | "ok" | "warn" | "danger" | "info";
  icon?: LucideIcon;
  children: ReactNode;
}

export function StatusBadge({ tone, icon: Icon, children }: StatusBadgeProps) {
  return (
    <Badge data-slot="status-badge" variant={tone}>
      {Icon ? <Icon aria-hidden="true" /> : null}
      {children}
    </Badge>
  );
}
