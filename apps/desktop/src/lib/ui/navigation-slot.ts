import { createContext } from "react";

/** Parent destinations from nested work areas share the shell breadcrumb line. */
export const NavigationSlot = createContext<HTMLElement | null>(null);
export const BreadcrumbSlot = createContext<HTMLElement | null>(null);
