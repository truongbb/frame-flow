import { RouterProvider } from "react-router";
import { AppProviders } from "./app/providers";
import { SidecarGate } from "./app/SidecarGate";
import { createAppRouter } from "./app/router";

// One hash router for the app's lifetime (also under StrictMode's double render).
const router = createAppRouter();

export default function App() {
  return <AppProviders><SidecarGate><RouterProvider router={router} /></SidecarGate></AppProviders>;
}
