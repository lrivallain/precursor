import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  Code2,
  Download,
  ExternalLink,
  Image as ImageIcon,
  Loader2,
  Maximize2,
  Minimize2,
  RefreshCw,
  Shapes,
} from "lucide-react";
import {
  canvasFileName,
  canvasRawUrl,
  MAX_FRAME_HEIGHT,
  relocatedCanvas,
  type CanvasKind,
  type CanvasRef,
} from "../lib/canvas";
import { fetchCanvasSource, saveCanvasSource } from "../lib/canvasApi";
import { useCanvasFrame, useFrameScrollbarHidden } from "../lib/useCanvasFrame";
import { openWorkspaceFile, workspaceFileUrl } from "../lib/workspaceLink";
import { DrawioEditor } from "./DrawioEditor";
import { MermaidBlock } from "./MermaidBlock";
import { SvgBlock } from "./SvgBlock";
import { CANVAS_COLOR } from "./WorkspaceIcon";
import { useIsActiveTab } from "../lib/tabContext";
import { forgetResolvedPath, movedNotice, useResolvedPath } from "../lib/workspaceRedirects";

const KIND_LABEL: Record<CanvasKind, string> = {
  html: "Interactive",
  drawio: "draw.io",
  mermaid: "Mermaid",
  svg: "SVG",
};

// Kinds whose source reads well as text; HTML and draw.io open in the workspace.
const HAS_SOURCE_VIEW = new Set<CanvasKind>(["mermaid", "svg"]);

const DEFAULT_FRAME_HEIGHT = 420;
const DRAWIO_HEIGHT = 520;

const ACTION =
  "inline-flex items-center rounded p-1 text-muted hover:bg-surface hover:text-text";

/**
 * A conversation canvas shown inline: an interactive HTML page, an editable
 * draw.io diagram, a Mermaid diagram or an SVG, read from the canvas workspace.
 * The header opens it full screen, in the Files section, or downloads it.
 */
export function CanvasBlock({ canvas: written }: { canvas: CanvasRef }) {
  // A canvas moved to another workspace is shown from there (#557).
  const found = useResolvedPath(written.slug, written.path);
  if (!found) return <CanvasFrame>{loading}</CanvasFrame>;
  if (found.status === "missing" || !found.slug) {
    return (
      <CanvasFrame>
        <CanvasNotice icon={<AlertTriangle size={14} />}>
          {written.name}: {movedNotice(found)}
        </CanvasNotice>
      </CanvasFrame>
    );
  }
  const at = relocatedCanvas(written, found.slug, found.path);
  if (!at) {
    return (
      <CanvasFrame>
        <CanvasNotice icon={<AlertTriangle size={14} />}>
          {written.name}: {found.slug}/{found.path} is no longer a canvas file.
        </CanvasNotice>
      </CanvasFrame>
    );
  }
  const canvas = { ...at, workspaceId: found.workspace_id };
  // Reload also asks again where the fence's file is: it may have moved since.
  const relocate = () => forgetResolvedPath(written.slug, written.path);
  return <LocatedCanvas key={`${canvas.slug}/${canvas.path}`} canvas={canvas} onRelocate={relocate} />;
}

const loading = (
  <CanvasNotice icon={<Loader2 size={14} className="animate-spin" />}>Loading canvas…</CanvasNotice>
);

function CanvasFrame({ children }: { children: ReactNode }) {
  return <div className="not-prose my-3 rounded-lg border border-border bg-bg">{children}</div>;
}

function LocatedCanvas({ canvas, onRelocate }: { canvas: CanvasRef; onRelocate: () => void }) {
  const [version, setVersion] = useState(() => Date.now());
  const [expanded, setExpanded] = useState(false);
  const [showSource, setShowSource] = useState(false);
  const reload = useCallback(() => {
    onRelocate();
    setVersion(Date.now());
  }, [onRelocate]);

  // A hidden tab stays mounted: its keys belong to the tab on screen.
  const tabActive = useIsActiveTab();
  useEffect(() => {
    if (!tabActive) return;
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded, tabActive]);

  const frame = expanded
    ? "fixed inset-4 z-50 flex flex-col shadow-2xl"
    : "my-3 flex flex-col";
  return (
    <>
      {expanded && (
        <div className="fixed inset-0 z-40 bg-black/40" onClick={() => setExpanded(false)} />
      )}
      <div
        className={`${frame} not-prose overflow-hidden rounded-lg border border-border bg-bg`}
        data-canvas={canvas.path}
      >
        <CanvasHeader
          canvas={canvas}
          version={version}
          expanded={expanded}
          showSource={showSource}
          onReload={reload}
          onToggle={() => setExpanded((v) => !v)}
          onToggleSource={() => setShowSource((v) => !v)}
        />
        <div className={expanded ? "min-h-0 flex-1 overflow-auto" : ""}>
          <CanvasBody
            canvas={canvas}
            version={version}
            expanded={expanded}
            showSource={showSource}
          />
        </div>
      </div>
    </>
  );
}

function CanvasHeader({
  canvas,
  version,
  expanded,
  showSource,
  onReload,
  onToggle,
  onToggleSource,
}: {
  canvas: CanvasRef;
  version: number;
  expanded: boolean;
  showSource: boolean;
  onReload: () => void;
  onToggle: () => void;
  onToggleSource: () => void;
}) {
  const toggleLabel = expanded ? "Exit full screen" : "Full screen";
  const sourceLabel = showSource ? "Show the canvas" : "Show the source";
  return (
    <div className="flex items-center gap-2 border-b border-border bg-surface/60 px-2.5 py-1.5">
      <Shapes size={14} className={`shrink-0 ${CANVAS_COLOR}`} />
      <span className="truncate text-[12px] font-medium text-text">{canvas.name}</span>
      <span className="rounded bg-border/60 px-1 text-[10px] uppercase tracking-wide text-muted">
        {KIND_LABEL[canvas.kind]}
      </span>
      <div className="ml-auto flex items-center gap-0.5">
        {HAS_SOURCE_VIEW.has(canvas.kind) && (
          <button type="button" className={ACTION} onClick={onToggleSource} aria-label={sourceLabel} data-tooltip={sourceLabel}>
            {showSource ? <ImageIcon size={13} /> : <Code2 size={13} />}
          </button>
        )}
        <button type="button" className={ACTION} onClick={onReload} aria-label="Reload canvas" data-tooltip="Reload">
          <RefreshCw size={13} />
        </button>
        <a
          className={ACTION}
          href={canvasRawUrl(canvas, version)}
          download={canvasFileName(canvas)}
          aria-label="Download canvas"
          data-tooltip="Download"
        >
          <Download size={13} />
        </a>
        <a
          className={ACTION}
          href={workspaceFileUrl(canvas.slug, canvas.path) ?? undefined}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
            e.preventDefault();
            openWorkspaceFile(canvas.slug, canvas.path);
          }}
          aria-label="Open in the Files section"
          data-tooltip="Open in the Files section"
        >
          <ExternalLink size={13} />
        </a>
        <button type="button" className={ACTION} onClick={onToggle} aria-label={toggleLabel} data-tooltip={toggleLabel}>
          {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
        </button>
      </div>
    </div>
  );
}

interface CanvasViewProps {
  canvas: CanvasRef;
  version: number;
  expanded: boolean;
  showSource: boolean;
}

function CanvasBody(props: CanvasViewProps) {
  if (props.canvas.kind === "html") return <HtmlCanvas {...props} />;
  return <SourceCanvas {...props} />;
}

/**
 * The page runs same-origin on purpose: through `canvas-sdk.js` it reads the
 * theme, saves its state and may drive Precursor's API.
 */
function HtmlCanvas({ canvas, version, expanded }: CanvasViewProps) {
  const ref = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(DEFAULT_FRAME_HEIGHT);
  // The document the height came from; a page without the SDK never reports one.
  const [measured, setMeasured] = useState<Document | null>(null);

  useCanvasFrame(ref, canvas, (next) => {
    setHeight(next);
    setMeasured(ref.current?.contentDocument ?? null);
  });
  // Unmeasured, past the cap or full screen, the page needs its own scrollbar.
  useFrameScrollbarHidden(!expanded && height < MAX_FRAME_HEIGHT ? measured : null);

  return (
    <iframe
      ref={ref}
      title={canvas.name}
      src={canvasRawUrl(canvas, version)}
      sandbox="allow-scripts allow-same-origin allow-downloads allow-popups allow-modals"
      className="block w-full border-0 bg-bg"
      style={{ height: expanded ? "100%" : height }}
    />
  );
}

function useCanvasSource(canvas: CanvasRef, version: number) {
  const [source, setSource] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    setError(null);
    fetchCanvasSource(canvas, version)
      .then((text) => !cancelled && setSource(text))
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
    // The block remounts when the canvas's place changes (its key).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);
  return { source, error };
}

function SourceCanvas({ canvas, version, expanded, showSource }: CanvasViewProps) {
  const { source, error } = useCanvasSource(canvas, version);
  if (error) return <CanvasNotice icon={<AlertTriangle size={14} />}>{error}</CanvasNotice>;
  if (source === null) return loading;
  if (showSource && HAS_SOURCE_VIEW.has(canvas.kind)) {
    return (
      <pre className="!my-0 !rounded-none !border-0 overflow-x-auto">
        <code>{source}</code>
      </pre>
    );
  }
  if (canvas.kind === "mermaid") return <MermaidBlock code={source} bare />;
  if (canvas.kind === "svg") return <SvgBlock code={source} bare />;
  return <DrawioCanvas canvas={canvas} xml={source} expanded={expanded} />;
}

const DRAWIO_AUTOSAVE_MS = 1500;

/** Edits made in the inline editor are saved back to the canvas as you go. */
function DrawioCanvas({ canvas, xml, expanded }: { canvas: CanvasRef; xml: string; expanded: boolean }) {
  const { path } = canvas;
  const timer = useRef<number | undefined>(undefined);
  const latest = useRef(xml);
  const save = useCallback(() => {
    window.clearTimeout(timer.current);
    if (latest.current !== xml) saveCanvasSource(canvas, latest.current).catch(console.error);
    // `canvas` changes identity each render; its place is in the deps.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, canvas.slug, canvas.workspaceId, xml]);
  useEffect(() => save, [save]);
  return (
    <div style={{ height: expanded ? "100%" : DRAWIO_HEIGHT }}>
      <DrawioEditor
        path={path}
        xml={xml}
        onChange={(next) => {
          latest.current = next;
          window.clearTimeout(timer.current);
          timer.current = window.setTimeout(save, DRAWIO_AUTOSAVE_MS);
        }}
        onSave={(next) => {
          latest.current = next;
          save();
        }}
      />
    </div>
  );
}

function CanvasNotice({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2 px-3 py-4 text-[12px] text-muted">
      {icon}
      <span>{children}</span>
    </div>
  );
}
