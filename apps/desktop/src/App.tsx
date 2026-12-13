import { AppProviders } from "./app/providers";
import { SidecarGate } from "./app/SidecarGate";
import { AppRouter } from "./app/routes";

export default function App() {
  return <AppProviders><SidecarGate><AppRouter /></SidecarGate></AppProviders>;
}
