import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AuthGate } from "../../design_time/src/authentication/ClientAuth";
import "./index.css";
import App from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthGate>
      <App />
    </AuthGate>
  </StrictMode>
);
