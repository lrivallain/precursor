import { PanelLeft, PanelLeftClose, PanelTop, Plus, X } from "lucide-react";
import type { SectionPlugin } from "../../lib/plugins";
import { sectionColor } from "../../lib/sections";
import type { SidebarMode } from "../Sidebar";
import { newActionLabel, supportsNew } from "./sectionModes";
import { AppLogo } from "../AppLogo";

interface Props {
  mode: SidebarMode;
  atHome: boolean;
  activeSection: SectionPlugin | null;
  navStyle: "rail" | "tabs";
  onNavStyle: (style: "rail" | "tabs") => void;
  narrow: boolean;
  onGoHome?: () => void;
  onNew: () => void;
  onClose?: () => void;
  onToggleCollapsed: () => void;
}

/** The expanded sidebar's top bar: home, nav style, "New", collapse or close. */
export function SidebarHeader({ mode, atHome, activeSection, navStyle, onNavStyle: setNavStyle, narrow, onGoHome, onNew, onClose, onToggleCollapsed }: Props) {
  return (
  <div className="flex items-center gap-2 px-3 h-12 border-b border-border">
    <button
      type="button"
      className={`flex flex-1 items-center gap-2 min-w-0 rounded px-1 py-1 text-left ${
        atHome ? "text-accent" : "hover:bg-surface"
      }`}
      aria-label="Home"
      data-tooltip="Home"
      onClick={onGoHome}
    >
      <AppLogo
        alt=""
        aria-hidden="true"
        width={22}
        height={22}
        className="rounded-md shrink-0"
      />
      <span className="flex-1 truncate font-semibold tracking-tight">
        {mode === "agents" ? "Agents" : mode === "workflows" ? "Workflows" : mode === "steps" ? "Step by step" : "Precursor"}
      </span>
    </button>
    {!narrow && (
      <button
        className="p-1.5 rounded hover:bg-surface"
        aria-label={navStyle === "rail" ? "Use tab navigation" : "Use rail navigation"}
        data-tooltip={navStyle === "rail" ? "Switch to tabs" : "Switch to rail"}
        onClick={() => setNavStyle(navStyle === "rail" ? "tabs" : "rail")}
      >
        {navStyle === "rail" ? <PanelTop size={16} /> : <PanelLeft size={16} />}
      </button>
    )}
    {supportsNew(mode, activeSection) && (
      <button
        className={`p-1.5 rounded-full transition-opacity hover:opacity-80 ${sectionColor(mode).icon}`}
        aria-label={newActionLabel(mode, activeSection)}
        data-tooltip={newActionLabel(mode, activeSection)}
        onClick={onNew}
      >
        <Plus size={16} />
      </button>
    )}
    {narrow ? (
      <button
        className="p-1.5 rounded hover:bg-surface"
        aria-label="Close navigation"
        data-tooltip="Close navigation"
        onClick={onClose}
      >
        <X size={16} />
      </button>
    ) : (
      <button
        className="p-1.5 rounded hover:bg-surface"
        aria-label="Collapse sidebar"
        data-tooltip="Collapse sidebar"
        onClick={onToggleCollapsed}
      >
        <PanelLeftClose size={16} />
      </button>
    )}
    </div>
  );
}
