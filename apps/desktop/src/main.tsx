import React from "react";
import ReactDOM from "react-dom/client";
import "./theme.css";
import "./styles.css";
import "./app.css";
import App from "./App";
// Shared UI layer last, so it wins over the per-screen stylesheets imported by the app modules.
import "./app/ui.css";
import { initTheme } from "./lib/theme";

initTheme();

ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>);
