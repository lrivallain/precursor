import type { CSSProperties } from "react";
import { toneColor, type AuthorAvatar, type RowAuthor } from "../lib/messageAuthors";
import { personaOf, useMe } from "../lib/meStore";
import { useAssistantColor, useInstanceLogo } from "../lib/useInstanceIdentity";
import { PersonaAvatar } from "./PersonaAvatar";
import { PluginBoundary } from "./PluginBoundary";

const SIZE = 20;

/**
 * The author's mark on a bubble's edge (#647): that border, 3 px wide in the
 * author's colour, on the side of the author's icon.
 */
export function useAuthorEdge(author: RowAuthor | undefined, side: "left" | "right"): CSSProperties | undefined {
  const assistant = useAssistantColor();
  if (!author) return undefined;
  const color = toneColor(author.tone, assistant);
  return side === "left"
    ? { borderLeftWidth: 3, borderLeftColor: color }
    : { borderRightWidth: 3, borderRightColor: color };
}

/**
 * The author's icon in a bubble's corner, with the badge of the channel the
 * row came through. Decorative: the label above the bubble names the author.
 */
export function AuthorIcon({ author, className = "" }: { author: RowAuthor; className?: string }) {
  const Badge = author.badge;
  return (
    <span
      aria-hidden="true"
      data-testid="message-author"
      className={`relative block shrink-0 ${className}`}
      style={{ width: SIZE, height: SIZE }}
    >
      <Avatar avatar={author.avatar} />
      {Badge && (
        <span className="absolute -bottom-1 -right-1 flex h-3.5 w-3.5 items-center justify-center overflow-hidden rounded-full bg-surface ring-1 ring-border">
          <PluginBoundary what="message kind badge">
            <Badge size={10} className="block" />
          </PluginBoundary>
        </span>
      )}
    </span>
  );
}

function Avatar({ avatar: Icon }: { avatar: AuthorAvatar }) {
  if (Icon === "user") return <UserAvatar />;
  if (Icon === "assistant") return <AssistantAvatar />;
  return (
    <PluginBoundary what="message kind avatar">
      <Icon size={SIZE} className="block" />
    </PluginBoundary>
  );
}

function UserAvatar() {
  return <PersonaAvatar persona={personaOf(useMe())} size={SIZE} alt="" />;
}

function AssistantAvatar() {
  return <img src={useInstanceLogo()} alt="" width={SIZE} height={SIZE} className="block" />;
}
