// The Precursor Manager page (frontend/manager.html), shown by `precursor
// manager` in a pywebview window. It reaches Python through pywebview's
// bridge only; `?fake` swaps in an in-memory one to try it in a browser.
import React from "react";
import ReactDOM from "react-dom/client";
import "../index.css";
import { applyInitialTheme } from "../lib/theme";
import { watchBridge, type BridgeListener } from "./bridge";
import { ManagerApp } from "./ManagerApp";

applyInitialTheme();

function connect(onBridge: BridgeListener): () => void {
  if (new URLSearchParams(window.location.search).has("fake")) {
    let live = true;
    void import("./fakeBridge").then((m) => {
      if (live) onBridge(m.fakeBridge());
    });
    return () => {
      live = false;
    };
  }
  return watchBridge(onBridge);
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ManagerApp connect={connect} />
  </React.StrictMode>,
);
