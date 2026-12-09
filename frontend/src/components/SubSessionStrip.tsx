import { CornerLeftUp, GitFork } from "lucide-react";
import type { MouseEvent, ReactNode } from "react";
import { useRouteSource } from "../lib/useRoute";
import { useSubSessions } from "../lib/subSessionStore";
import {
  childrenSummary,
  statusLook,
  subSessionHint,
  subSessionPath,
  type SubSessionRef,
} from "../lib/subSessions";
import { newTabClickProps } from "./tabs/openInNewTab";

/** A link to a conversation of the tree: opens here, ⌘-click in a background tab. */
function TreeLink({ target, children, hint }: { target: SubSessionRef; children: ReactNode; hint: string }) {
  const source = useRouteSource();
  const href = subSessionPath(target);
  const click = newTabClickProps(href, () => source.navigate(href, { resync: true }));
  return (
    <a
      href={href}
      data-tooltip={hint}
      className="inline-flex min-w-0 max-w-[16rem] items-center gap-1.5 rounded border border-border px-2 py-0.5 hover:bg-surface"
      onClick={(e: MouseEvent) => {
        e.preventDefault();
        click.onClick(e);
      }}
      onAuxClick={click.onAuxClick}
      onMouseDown={click.onMouseDown}
    >
      {children}
    </a>
  );
}

/**
 * The conversation's place among sub-sessions (#575): the conversation that
 * spawned it, and the ones it spawned with their status. Nothing when neither.
 */
export function SubSessionStrip({ publicId }: { publicId: string }) {
  const { parent, children } = useSubSessions(publicId);
  if (!parent && children.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs" aria-label="Sub-sessions">
      {parent && (
        <TreeLink target={parent} hint={`Spawned by ${parent.title}`}>
          <CornerLeftUp size={12} className="shrink-0 opacity-70" aria-hidden="true" />
          <span className="truncate">Spawned by {parent.title || "a conversation"}</span>
        </TreeLink>
      )}
      {children.length > 0 && (
        <span className="inline-flex items-center gap-1 opacity-70" data-tooltip={childrenSummary(children)}>
          <GitFork size={12} aria-hidden="true" />
          Sub-sessions
        </span>
      )}
      {children.map((child) => (
        <TreeLink key={child.conversation_id} target={child} hint={subSessionHint(child)}>
          <span
            className={`h-2 w-2 shrink-0 rounded-full ${statusLook(child.status).dot}`}
            role="img"
            aria-label={statusLook(child.status).label}
          />
          <span className="truncate">{child.title || "Untitled"}</span>
        </TreeLink>
      ))}
    </div>
  );
}
