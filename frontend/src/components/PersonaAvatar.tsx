import { User } from "lucide-react";
import type { Persona } from "../lib/meStore";

/**
 * The persona's picture: the GitHub avatar, else initials (a proxy-only
 * sign-in), else a person glyph. `alt` empty when a label beside it names them.
 */
export function PersonaAvatar({ persona, size = 28, alt = persona.label }: { persona: Persona; size?: number; alt?: string }) {
  const box = { width: size, height: size };
  if (persona.avatarUrl) {
    return (
      <img src={persona.avatarUrl} alt={alt} style={box} className="block rounded-full border border-border shrink-0" />
    );
  }
  if (persona.initials) {
    return (
      <span
        aria-hidden="true"
        style={{ ...box, fontSize: Math.round(size * 0.4) }}
        className="rounded-full bg-accent/15 border border-accent/40 flex items-center justify-center font-semibold text-accent shrink-0"
      >
        {persona.initials}
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      style={box}
      className="rounded-full bg-bg border border-border flex items-center justify-center text-muted shrink-0"
    >
      <User size={Math.round(size / 2)} />
    </span>
  );
}
