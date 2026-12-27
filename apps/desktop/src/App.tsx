import { useEffect } from "react";
import { RouterProvider } from "react-router";
import { AppProviders } from "./app/providers";
import { SidecarGate } from "./app/SidecarGate";
import { createAppRouter, preloadPages } from "./app/router";

// One hash router for the app's lifetime (also under StrictMode's double render).
const router = createAppRouter();

export default function App() {
  useEffect(() => {
    const timer = setTimeout(() => void preloadPages(), 1_000);
    return () => clearTimeout(timer);
  }, []);
  return <AppProviders><SidecarGate><RouterProvider router={router} /></SidecarGate></AppProviders>;
}
