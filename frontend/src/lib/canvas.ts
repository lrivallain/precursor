// Conversation canvases: files in the built-in "canvas" workspace, one folder per
// conversation (services/canvases.py). A reply shows one with a ```canvas fence
// whose body is the canvas path, `<conversation_id>/<name><suffix>`, or
// `ws:<slug>/<path>` for a canvas moved to another workspace (#557).

export const CANVAS_WORKSPACE_SLUG = "canvas";

export type CanvasKind = "html" | "drawio" | "mermaid" | "svg";

// Longest first: `.canvas.html` must not read as a plain `.html` file.
const SUFFIXES: [CanvasKind, string][] = [
  ["html", ".canvas.html"],
  ["drawio", ".drawio"],
  ["mermaid", ".mmd"],
  ["svg", ".svg"],
];

const CONVERSATION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const FILE_NAME = /^[a-z0-9][a-z0-9-]*$/;

export interface CanvasRef {
  /** The workspace the canvas is in: `canvas`, or another after a move (#557). */
  slug: string;
  path: string;
  /** The conversation that drew it; null for a `ws:` reference. */
  conversationId: string | null;
  name: string;
  kind: CanvasKind;
  /** Set once resolved: where it was found, for saving the draw.io source. */
  workspaceId?: number | null;
}

export function canvasKind(path: string): CanvasKind | null {
  const lower = path.toLowerCase();
  for (const [kind, suffix] of SUFFIXES) if (lower.endsWith(suffix)) return kind;
  return null;
}

function nameOf(file: string, kind: CanvasKind): string {
  const suffix = SUFFIXES.find(([k]) => k === kind)![1];
  return file.slice(0, -suffix.length);
}

/** A canvas file anywhere: `slug` + `path`; null when the path isn't a canvas. */
export function canvasRefAt(slug: string, path: string): CanvasRef | null {
  if (slug === CANVAS_WORKSPACE_SLUG) return parseCanvasRef(path);
  const parts = path.replace(/^\/+/, "").split("/");
  if (!slug || parts.some((p) => !p || p === "." || p === "..")) return null;
  const file = parts[parts.length - 1];
  const kind = canvasKind(file);
  if (!kind || !nameOf(file, kind)) return null;
  return { slug, path: parts.join("/"), conversationId: null, name: nameOf(file, kind), kind };
}

/**
 * A canvas found at another place than its fence says (moved or renamed): its
 * kind and name come from where it is now, its conversation from the fence.
 * Null when the file there is no longer a canvas.
 */
export function relocatedCanvas(written: CanvasRef, slug: string, path: string): CanvasRef | null {
  const at = canvasRefAt(slug, path);
  return at && { ...at, conversationId: written.conversationId };
}

/**
 * Read a ```canvas fence body; null when it isn't a canvas path. Either a
 * conversation's canvas, `<conversation_id>/<name><suffix>`, or a canvas in
 * any workspace, `ws:<slug>/<path>` (one moved out of its conversation).
 */
export function parseCanvasRef(body: string): CanvasRef | null {
  const trimmed = body.trim();
  if (trimmed.startsWith("ws:")) {
    const rest = trimmed.slice(3);
    const slash = rest.indexOf("/");
    if (slash <= 0) return null;
    const slug = rest.slice(0, slash);
    return slug === CANVAS_WORKSPACE_SLUG ? parseCanvasRef(rest.slice(slash + 1)) : canvasRefAt(slug, rest.slice(slash + 1));
  }
  const path = trimmed.replace(/^\/+/, "");
  const parts = path.split("/");
  if (parts.length !== 2) return null;
  const [conversationId, file] = parts;
  if (!CONVERSATION_ID.test(conversationId)) return null;
  const kind = canvasKind(file);
  if (!kind) return null;
  const name = nameOf(file, kind);
  if (!FILE_NAME.test(name)) return null;
  return { slug: CANVAS_WORKSPACE_SLUG, path, conversationId, name, kind };
}

/** Where `/raw` serves the canvas (also the base for its relative links). */
export function canvasRawUrl(ref: Pick<CanvasRef, "slug" | "path">, version = 0): string {
  const encoded = [ref.slug, ...ref.path.split("/")].map(encodeURIComponent).join("/");
  return `/raw/${encoded}${version ? `?v=${version}` : ""}`;
}

export function canvasFileName(ref: CanvasRef): string {
  return ref.path.split("/").pop() ?? ref.name;
}

// Messages a canvas page posts to the block that frames it (canvas-sdk.js).
export type CanvasMessage =
  | { type: "precursor:canvas-resize"; height: number }
  | { type: "precursor:canvas-ask"; text: string };

export const MIN_FRAME_HEIGHT = 120;
export const MAX_FRAME_HEIGHT = 2000;

export function readCanvasMessage(data: unknown): CanvasMessage | null {
  if (!data || typeof data !== "object") return null;
  const msg = data as Record<string, unknown>;
  if (msg.type === "precursor:canvas-resize" && typeof msg.height === "number") {
    const height = Math.round(Math.min(MAX_FRAME_HEIGHT, Math.max(MIN_FRAME_HEIGHT, msg.height)));
    return Number.isFinite(height) ? { type: msg.type, height } : null;
  }
  if (msg.type === "precursor:canvas-ask" && typeof msg.text === "string" && msg.text.trim()) {
    return { type: msg.type, text: msg.text.slice(0, 4000) };
  }
  return null;
}

/**
 * Put text in the conversation's message box without sending it. The composer
 * is a controlled React textarea, so the value goes through the native setter
 * and an input event, which React reads as the user typing.
 */
export function fillComposer(text: string, near?: Element | null): boolean {
  const scope = near?.closest("[data-conversation]") ?? document;
  const box =
    scope.querySelector<HTMLTextAreaElement>("textarea[data-composer]") ??
    document.querySelector<HTMLTextAreaElement>("textarea[data-composer]");
  if (!box) return false;
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
  const next = box.value.trim() ? `${box.value.trimEnd()}\n\n${text}` : text;
  setter?.call(box, next);
  box.dispatchEvent(new Event("input", { bubbles: true }));
  box.focus();
  return true;
}

type InlineStyle = Pick<CSSStyleDeclaration, "getPropertyValue" | "getPropertyPriority" | "setProperty">;

/**
 * Force `overflow-y: hidden` on a page's root, keeping the page's own value to
 * put back. Applying again (the same page, or the next one loaded in the frame)
 * first restores the last page, so the saved value is never the override.
 */
export function overflowOverride(): { apply(style: InlineStyle): void; restore(): void } {
  let restore: (() => void) | null = null;
  const undo = () => {
    restore?.();
    restore = null;
  };
  return {
    apply(style) {
      undo();
      const value = style.getPropertyValue("overflow-y");
      const priority = style.getPropertyPriority("overflow-y");
      style.setProperty("overflow-y", "hidden", "important");
      restore = () => style.setProperty("overflow-y", value, priority);
    },
    restore: undo,
  };
}
