// A satellite's own area (frontend/satellite.html), served by the satellite
// itself on http://localhost:<port>/_satellite/ — never by the gateway
// (ADR-0003 §16). Opened in Precursor Manager, it also gets a folder picker.
import React from "react";
import ReactDOM from "react-dom/client";
import "../index.css";
import { applyInitialTheme } from "../lib/theme";
import { SatelliteApp } from "./SatelliteApp";

applyInitialTheme();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <SatelliteApp />
  </React.StrictMode>,
);
