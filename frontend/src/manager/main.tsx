// The Precursor Manager page (frontend/manager.html), shown by `precursor
// manager` in a pywebview window. It reaches Python through pywebview's
// bridge only; `?fake` swaps in an in-memory one to try it in a browser.
import React from "react";
import ReactDOM from "react-dom/client";
import "../index.css";
import { applyInitialTheme } from "../lib/theme";
import { getBridge, type ManagerBridge } from "./bridge";
import { ManagerApp } from "./ManagerApp";

applyInitialTheme();

function loadBridge(): Promise<ManagerBridge | null> {
  if (new URLSearchParams(window.location.search).has("fake")) {
    return import("./fakeBridge").then((m) => m.fakeBridge());
  }
  return getBridge();
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ManagerApp bridge={loadBridge()} />
  </React.StrictMode>,
);
