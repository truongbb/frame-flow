import { useState } from "react";
import { RouterProvider } from "react-router";
import { createAppRouter } from "./router";

export { paths } from "./paths";
export { projectChildRoutes } from "./router";

/** Thin wrapper around the data router, kept so tests can render the app with a memory history. */
export function AppRouter({
  router = "hash",
  initialEntries,
  onLocationChange,
}: {
  router?: "hash" | "memory";
  initialEntries?: string[];
  onLocationChange?(path: string): void;
}) {
  const [instance] = useState(() => createAppRouter({
    memory: router === "memory" ? { initialEntries: initialEntries ?? ["/"] } : undefined,
    onLocationChange,
  }));
  return <RouterProvider router={instance} />;
}
