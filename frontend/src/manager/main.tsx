// The Precursor Manager page (frontend/manager.html), shown by `precursor
// manager` in a pywebview window. It reaches Python through pywebview's
// bridge only; `?fake` swaps in an in-memory one to try it in a browser.
import React from "react";
import ReactDOM from "react-dom/client";
import "../index.css";
import { applyInitialTheme } from "../lib/theme";
import { bridgeSource } from "../lib/pywebviewBridge";
import { watchBridge } from "./bridge";
import { ManagerApp } from "./ManagerApp";

applyInitialTheme();

const connect = bridgeSource(watchBridge, () => import("./fakeBridge").then((m) => m.fakeBridge()));

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ManagerApp connect={connect} />
  </React.StrictMode>,
);
