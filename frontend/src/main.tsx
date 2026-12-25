// Browser entry: installs camera turn and Hub camera hooks, then renders App.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App.tsx";
import { installCameraTurn } from "./cameraTurn";
import { installHubCamera } from "./hubCamera";

installHubCamera(); // another device on the network sees this computer's camera
installCameraTurn();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
