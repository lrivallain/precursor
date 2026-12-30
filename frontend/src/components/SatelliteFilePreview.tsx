import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import {
  baseName,
  satelliteFilesApi,
  satelliteRawUrl,
  type SatelliteFileRead,
} from "../lib/satelliteFiles";
import { isEditable, isHtml, isImage, isMarkdown, isPdf, isSvg } from "../lib/workspaceFileTypes";
import { Markdown } from "./Markdown";

/** One file of a satellite, read only: shown in place, or offered as a download. */
export function SatelliteFilePreview({ name, path }: { name: string; path: string }) {
  const media = isImage(path) || isSvg(path) || isPdf(path);
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 border-b border-border px-3 py-1.5 text-xs">
        <span className="min-w-0 flex-1 truncate font-mono text-muted" data-tooltip={path}>
          {path}
        </span>
        <span className="shrink-0 rounded bg-muted/20 px-1.5 py-0.5 text-[10px] text-muted">
          read only
        </span>
        <a
          href={satelliteRawUrl(name, path, true)}
          className="flex shrink-0 items-center gap-1 text-accent hover:underline"
          data-tooltip="Download, up to the satellite's read limit"
        >
          <Download size={12} aria-hidden="true" /> Download
        </a>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {media ? (
          <MediaView name={name} path={path} />
        ) : isHtml(path) ? (
          // Sandboxed twice: no script here, and the server sends CSP sandbox.
          <iframe title={path} src={satelliteRawUrl(name, path)} sandbox="" className="h-full w-full border-0 bg-white" />
        ) : isEditable(baseName(path)) ? (
          <TextView name={name} path={path} />
        ) : (
          <p className="p-6 text-sm text-muted">No preview for this kind of file: download it.</p>
        )}
      </div>
    </div>
  );
}

function MediaView({ name, path }: { name: string; path: string }) {
  const url = satelliteRawUrl(name, path);
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [url]);
  if (isPdf(path)) return <iframe title={path} src={url} className="h-full w-full border-0" />;
  if (failed) {
    return (
      <p className="p-6 text-sm text-muted">
        Can&apos;t show it here: it may be over the satellite&apos;s read limit, or the
        satellite went offline. Download gets its first part.
      </p>
    );
  }
  // An SVG in <img> runs no script.
  return (
    <div className="flex justify-center p-6">
      <img src={url} alt={path} className="max-h-full max-w-full" onError={() => setFailed(true)} />
    </div>
  );
}

function TextView({ name, path }: { name: string; path: string }) {
  const [file, setFile] = useState<SatelliteFileRead | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setFile(null);
    setError(null);
    satelliteFilesApi.read(name, path).then(
      (read) => live && setFile(read),
      (err: unknown) => live && setError(err instanceof Error ? err.message : String(err)),
    );
    return () => {
      live = false;
    };
  }, [name, path]);
  if (error) return <p className="p-4 text-sm text-red-500">{error}</p>;
  if (!file) return <p className="p-4 text-sm text-muted">Reading from the satellite…</p>;
  return (
    <>
      {file.truncated && (
        <p className="border-b border-border bg-amber-500/10 px-3 py-1 text-[11px] text-amber-700 dark:text-amber-300">
          Only the first {file.content.length.toLocaleString()} characters of{" "}
          {file.size.toLocaleString()} bytes: the satellite reads at most that much.
        </p>
      )}
      {isMarkdown(path) ? (
        <Markdown className="max-w-3xl p-6 text-sm leading-relaxed">{file.content || "\u200B"}</Markdown>
      ) : (
        <pre className="whitespace-pre-wrap break-words p-4 font-mono text-xs">{file.content}</pre>
      )}
    </>
  );
}
