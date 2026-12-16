// Surfaces that take text without being a form control or contenteditable.
// Monaco on Chromium types through the EditContext API into a plain
// `<div role="textbox">`, which none of the checks below would catch.
const TEXT_ROLES = new Set(["textbox", "searchbox", "combobox"]);

// Bare-key shortcuts (like "/") must never steal a keystroke the user meant to
// type, so they're ignored while focus sits in any editable control — including
// contenteditable surfaces (the composer's rich editors), ARIA text boxes, code
// editors, and shadow-DOM inputs reported via composedPath().
export function isTypingTarget(e: Pick<KeyboardEvent, "target" | "composedPath">): boolean {
  const path = typeof e.composedPath === "function" ? e.composedPath() : [e.target];
  for (const node of path) {
    if (!(node instanceof HTMLElement)) continue;
    const tag = node.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
    if (node.isContentEditable) return true;
    if (TEXT_ROLES.has(node.getAttribute("role") ?? "")) return true;
    // Anywhere in a Monaco editor (a read-only diff included), keys are its own.
    if (node.classList.contains("monaco-editor")) return true;
  }
  return false;
}

// What a focused control does with Space or Enter on its own: press, toggle, pick.
const CONTROL_ROLES = new Set([
  "button", "checkbox", "radio", "switch", "option", "tab", "link", "treeitem",
  "menuitem", "menuitemcheckbox", "menuitemradio",
]);

/**
 * Whether the key press lands on a control that Space and Enter activate (a
 * button, a link, a checkbox, a row with a button role), so a bare Space or
 * Enter shortcut leaves the key to it. Read from the innermost target, so a
 * button inside a shadow root counts too.
 */
export function isControlTarget(e: Pick<KeyboardEvent, "target" | "composedPath">): boolean {
  const el = typeof e.composedPath === "function" ? e.composedPath()[0] : e.target;
  if (typeof HTMLElement === "undefined" || !(el instanceof HTMLElement)) return false;
  if (el.tagName === "BUTTON" || el.tagName === "SUMMARY" || (el.tagName === "A" && el.hasAttribute("href"))) return true;
  return CONTROL_ROLES.has(el.getAttribute("role") ?? "");
}
