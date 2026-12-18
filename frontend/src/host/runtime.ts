/**
 * The module a plugin's frontend bundle imports from.
 *
 * A plugin ships a *separate* build, loaded at runtime from its Python wheel.
 * If that bundle carried its own React the app would end up with two copies —
 * two dispatchers, two context registries — and every hook a plugin called
 * would throw. So plugin bundles mark `react`, `react-dom`, `react/jsx-runtime`
 * and `@precursor/host` as **external**, and an import map (injected into
 * index.html by the `precursor-plugin-runtime` Vite plugin) points all four at
 * this one module. It re-exports the host's own instances, so there is exactly
 * one React on the page and plugins get the SDK for free.
 *
 * That makes everything exported here **public API**. Adding is safe; removing
 * or changing a signature breaks installed plugins.
 */

import * as React from "react";

// --- React ------------------------------------------------------------------
// The default namespace (`import React from "react"`) plus the named exports a
// plugin actually reaches for. React's own typings use `export =`, so they can't
// be star-re-exported — the list is explicit rather than clever, and adding to it
// is a backwards-compatible change.
export default React;
export {
  Children,
  Fragment,
  Profiler,
  StrictMode,
  Suspense,
  cloneElement,
  createContext,
  createElement,
  createRef,
  forwardRef,
  isValidElement,
  lazy,
  memo,
  startTransition,
  use,
  useCallback,
  useContext,
  useDebugValue,
  useDeferredValue,
  useEffect,
  useId,
  useImperativeHandle,
  useInsertionEffect,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
  useTransition,
  version,
} from "react";
export type {
  ComponentType,
  CSSProperties,
  Dispatch,
  FormEvent,
  KeyboardEvent,
  MouseEvent,
  MutableRefObject,
  PropsWithChildren,
  ReactElement,
  ReactNode,
  RefObject,
  SetStateAction,
} from "react";

// `react/jsx-runtime` — what the JSX transform emits. `Fragment` is deliberately
// not re-exported from here: it is the same object React already exports above,
// and a duplicate would make the name ambiguous and silently unavailable.
export { jsx, jsxs } from "react/jsx-runtime";
export { jsxDEV } from "react/jsx-dev-runtime";

// `react-dom` — portals are the realistic need for a plugin rendering a modal
// or a tooltip outside its own subtree.
export { createPortal, flushSync } from "react-dom";

// --- Precursor SDK ----------------------------------------------------------
// The plugin contract itself.
export {
  registerSection,
  registerSettingsPage,
  registerRenderer,
  registerOverlay,
  registerQuickAction,
  updateSection,
  updateSettingsPage,
  getSection,
  getSettingsPage,
  resolveSettingsPages,
  resolveSections,
  pluginsForSlot,
  SECTION_KIND,
  SECTION_SLOT,
} from "../lib/plugins";
export type {
  ExtensionProps,
  OverlayHost,
  OverlayPlugin,
  QuickActionPlugin,
  SectionHost,
  SectionIconProps,
  SectionPlugin,
  SectionLabels,
  SettingsPagePlugin,
} from "../lib/plugins";

// App-wide keyboard shortcuts, listed in the help under the plugin's name
// (#664), with the matchers core's own are built from.
export { registerShortcut } from "../lib/pluginShortcuts";
export type { PluginShortcut, ShortcutScope } from "../lib/pluginShortcuts";
export { bareKey, modKey } from "../lib/shortcuts";

// Name the sender of a plugin's message kind (`jarvis.voice`) in the chat view,
// and draw its author on the bubble: avatar, edge colour, badges (#647).
export { registerMessageKind } from "../lib/messageKinds";
export type { MessageKindIconProps, MessageKindSender } from "../lib/messageKinds";

// Per-plugin settings: one opaque JSON blob core stores but never reads.
export { usePluginSettings } from "../lib/pluginSettings";
export type { PluginSettingsState } from "../lib/pluginSettings";

// HTTP: `request` carries the client id and error unwrapping, so a plugin's own
// endpoints behave like core's; `api` is the whole core surface, since a plugin
// building on topics or issues shouldn't have to re-describe them.
export { api, apiErrorMessage, request } from "../lib/api";

// Shared chrome, so a plugin's UI looks like the app rather than near it.
export { Modal } from "../components/Modal";
export { Markdown } from "../components/Markdown";
export { EmptyHero } from "../components/EmptyHero";
export { IssueLabelChip, IssueStateBadge } from "../components/IssueTags";
export { RefineTextarea } from "../components/RefineTextarea";
// Right-click actions on a plugin's own list rows. Exported so a section's
// sidebar behaves like core's (same portal, same clamping, same dismissal)
// instead of growing a near-identical menu of its own.
export { ContextMenu } from "../components/ContextMenu";
export type { ContextMenuItem, ContextMenuSubItem } from "../components/ContextMenu";
// The app-wide confirm dialog, for a plugin's destructive actions.
export { useConfirm } from "../components/ConfirmDialog";
export type { ConfirmOptions } from "../components/ConfirmDialog";
// The app's dropdown (searchable, with a suffix per option), so a plugin's
// settings pick from lists the way core's do.
export { Select } from "../components/Select";
export type { SelectOption } from "../components/Select";
export { useScrollActiveIntoView } from "../lib/useScrollActiveIntoView";
export { useResizableBox } from "../lib/useResizableBox";
export { sectionColor } from "../lib/sections";
export type { SectionColor } from "../lib/sections";

// Conversations in a plugin section (#634): the Chats section's view of a chat,
// and the composer's plugin strip, send override and actions, for every topic and chat.
export { ChatView } from "../components/ChatView";
export type { ChatViewProps } from "../components/ChatView";
export { registerComposerPlugin } from "../lib/composerPlugins";
export type { ComposerAction, ComposerPlugin, ComposerStripProps, ConversationRef } from "../lib/composerPlugins";
// Buttons on a message's action bar, next to the copy buttons (#682).
export { registerMessageAction } from "../lib/messageActions";
export type { ActionMessage, MessageAction, MessageActionIconProps } from "../lib/messageActions";

export type {
  IssueComment,
  IssueDetail,
  IssueLabel,
  PluginDescriptor,
  Settings,
} from "../lib/types";

/**
 * Version of this contract. A plugin can assert against it to fail with a clear
 * message instead of a mystery TypeError. Bumped on any breaking change; the
 * backend's `precursor.plugin_api.PLUGIN_API_VERSION` is the parallel number
 * for the Python contract and moves independently.
 *
 * Additions since 2 (no bump; reach them through `import * as host` and check
 * before use, a named import of a missing export fails to load): `registerOverlay`,
 * `SectionHost.openChat`, `openAgent`, `setPageTitle`, `registerMessageKind`,
 * `ChatView`, `registerComposerPlugin`, `Select`, `registerQuickAction`; `MessageKindSender`'s `avatar`,
 * `tone`, `badge` and `replyBadge`, `ComposerPlugin`'s `actions` (an older host ignores them);
 * `OverlayHost.openTopic`, `openChat` and `openAgent`, and the same host as
 * `ComposerStripProps.host` and `ComposerAction.run`'s second argument (#663;
 * an older host lacks them, so call `host?.openTopic?.(…)`);
 * `updateSection` and `updateSettingsPage`, to rename a section or a settings
 * page at runtime (#666; call `host.updateSection?.(…)`);
 * `registerShortcut`, `modKey` and `bareKey` (#664); `PluginSettingsState.sharedSave`
 * (#667; missing on an older host, which reads as "draw your own Save");
 * `registerMessageAction` (#682; call `host.registerMessageAction?.(…)`).
 *
 * 2 — removed `SectionEnabledContext` and `sectionUnavailableReason`, and
 *     `SectionPlugin.unavailable` with them: a registered section now always
 *     appears.
 */
export const HOST_API_VERSION = 2;
