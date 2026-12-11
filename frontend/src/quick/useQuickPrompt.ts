// The quick prompt's state: the instances, the chosen instance, mode and
// topic, the text, the menu open below the bar, and sending. The window is
// reused (hidden, then shown again by the tray), so a `precursor:quick-show`
// event starts it over.
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { insertAtCaret } from "../lib/caretInsert";
import { errorMessage } from "../lib/pywebviewBridge";
import type { InstanceContext, Mode, QuickBridge, QuickInstance, QuickSnapshot } from "./bridge";
import { agentBlocker, composing, initialInstance, keyAction, pressOf } from "./quickState";

export const SHOW_EVENT = "precursor:quick-show";
export type Menu = "instance" | "topic" | null;

function useSnapshot(bridge: QuickBridge) {
  const [snapshot, setSnapshot] = useState<QuickSnapshot | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const next = await bridge.snapshot();
      setSnapshot(next);
      return next;
    } catch (e) {
      setError(errorMessage(e));
      return null;
    }
  }, [bridge]);
  return { snapshot, load, error, setError };
}

/**
 * The chosen instance's context (Agents mode, topics), while it runs; fetched
 * again on every show (`shown`), as either may have changed in between.
 */
function useContext(bridge: QuickBridge, instance: QuickInstance | null, shown: number) {
  const [context, setContext] = useState<InstanceContext | null>(null);
  const name = instance?.state === "running" ? instance.name : null;
  useEffect(() => {
    setContext(null);
    if (!name) return;
    let live = true;
    bridge.context(name).then(
      (c) => live && setContext(c),
      () => {},
    );
    return () => {
      live = false;
    };
  }, [bridge, name, shown]);
  return context;
}

export function useQuickPrompt(bridge: QuickBridge, mac: boolean) {
  const { snapshot, load, error, setError } = useSnapshot(bridge);
  const [name, setName] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("chat");
  const [topicId, setTopicId] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [menu, setMenu] = useState<Menu>(null);
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);

  const instances = snapshot?.instances ?? [];
  const instance = instances.find((i) => i.name === name) ?? null;
  const context = useContext(bridge, instance, shown);
  const blocker = mode === "agent" ? agentBlocker(instance, context) : "";

  const reset = useCallback(async () => {
    // Cleared at once (before the window shows), then the instances reloaded.
    setTopicId(null);
    setText("");
    setMenu(null);
    setError("");
    setShown((n) => n + 1);
    const next = await load();
    const first = next ? initialInstance(next) : null;
    setName(first?.name ?? null);
    setMode(next?.mode ?? "chat");
    input.current?.focus();
  }, [load, setError]);

  // Read by the window listeners, which must not be re-added (and the bar
  // reset) each time sending starts or ends.
  const sending = useRef(false);
  sending.current = busy;

  useEffect(() => {
    void reset();
    // Shown again while it sends: keep the prompt, a failed send needs it.
    const onShow = () => void (sending.current || reset());
    window.addEventListener(SHOW_EVENT, onShow);
    return () => window.removeEventListener(SHOW_EVENT, onShow);
  }, [reset]);

  const hide = useCallback(() => void bridge.hide().catch(() => {}), [bridge]);

  // Escape anywhere in the bar (a focused button, say): close the menu, or the bar.
  const menuOpen = useRef(false);
  menuOpen.current = menu !== null;
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || composing(e)) return;
      e.preventDefault();
      if (menuOpen.current) {
        setMenu(null);
        input.current?.focus(); // the focused menu row goes away
      } else if (!sending.current) hide();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hide]);

  // Like Spotlight: clicking elsewhere puts it away (not while it sends).
  useEffect(() => {
    const onBlur = () => {
      if (!busy) hide();
    };
    window.addEventListener("blur", onBlur);
    return () => window.removeEventListener("blur", onBlur);
  }, [busy, hide]);

  const choose = (next: string) => {
    setName(next);
    setTopicId(null);
    setMenu(null);
    input.current?.focus();
  };

  const closeMenu = () => {
    setMenu(null);
    input.current?.focus();
  };

  const pickTopic = (id: number | null) => {
    setTopicId(id);
    closeMenu();
  };

  const toggleMenu = (which: Exclude<Menu, null>) => setMenu((open) => (open === which ? null : which));

  const send = async (open: boolean) => {
    if (busy || !instance || !text.trim() || blocker) return;
    setBusy(true);
    setError("");
    try {
      await bridge.send(instance.name, mode, text, mode === "agent" ? topicId : null, open);
      setText("");
      hide();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const action = keyAction(pressOf(e), mac);
    if (!action) return;
    e.preventDefault();
    if (action.type === "send") void send(action.open);
    else if (action.type === "newline") {
      if (!busy) insertAtCaret(e.currentTarget, "\n", setText);
    }
    else if (action.type === "toggle-mode") setMode((m) => (m === "chat" ? "agent" : "chat"));
    else if (action.type === "instance") {
      const target = instances[action.index];
      if (target) choose(target.name);
    } else if (menu) setMenu(null);
    // Not while it sends: the reply would then land in the next show's bar.
    else if (!busy) hide();
  };

  return {
    snapshot,
    instances,
    instance,
    context,
    mode,
    setMode,
    topicId,
    setTopicId,
    text,
    setText,
    menu,
    setMenu,
    busy,
    error,
    blocker,
    input,
    choose,
    closeMenu,
    pickTopic,
    toggleMenu,
    send,
    onKeyDown,
    hide,
  };
}

export type QuickPrompt = ReturnType<typeof useQuickPrompt>;

/** The window's height follows the page (a menu opening, a longer prompt). */
export function useFitWindow(bridge: QuickBridge) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const observer = new ResizeObserver(() => void bridge.fit(Math.ceil(el.getBoundingClientRect().height)).catch(() => {}));
    observer.observe(el);
    return () => observer.disconnect();
  }, [bridge]);
  return root;
}
