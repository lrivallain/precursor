import { describe, expect, it } from "vitest";
import { authorOf, isCssColor, replyBadges, toneColor } from "./messageAuthors";
import { registerMessageKind } from "./messageKinds";
import type { MessageRole } from "./types";

const Orb = () => null;
const Mic = () => null;
const Logo = () => null;
const anyColor = () => true;

registerMessageKind("authors.heard", { label: "You, spoken", avatar: "user", badge: Mic });
registerMessageKind("authors.voice", { label: "Jarvis", avatar: Orb, tone: "#7c3aed" });
registerMessageKind("authors.delegated", {
  label: "Jarvis",
  avatar: Orb,
  tone: "#7c3aed",
  badge: Logo,
  replyBadge: Orb,
});
registerMessageKind("authors.iconic", { label: "Iconic", icon: Mic });
registerMessageKind("authors.bare", { label: "Bare" });
registerMessageKind("authors.badtone", { label: "Bad", avatar: Orb, tone: "red; background: url(x)" });

function row(id: number, role: MessageRole, kind: string | null = null) {
  return { id, role, kind };
}

describe("authorOf", () => {
  it("gives the user and the assistant core's icon and colour", () => {
    expect(authorOf(row(1, "user"))).toEqual({ avatar: "user", tone: "user" });
    expect(authorOf(row(2, "assistant"))).toEqual({ avatar: "assistant", tone: "assistant" });
  });

  it("leaves system notices and tool calls alone", () => {
    expect(authorOf(row(1, "system"))).toBeUndefined();
    expect(authorOf(row(2, "tool"))).toBeUndefined();
  });

  it("reuses core's author for a kind that asks for it, with the kind's badge", () => {
    expect(authorOf(row(1, "user", "authors.heard"))).toEqual({ avatar: "user", tone: "user", badge: Mic });
  });

  it("draws a kind's own avatar in its tone", () => {
    expect(authorOf(row(1, "assistant", "authors.voice"), undefined, anyColor)).toEqual({
      avatar: Orb,
      tone: { color: "#7c3aed" },
    });
    expect(authorOf(row(2, "user", "authors.delegated"), undefined, anyColor)).toEqual({
      avatar: Orb,
      tone: { color: "#7c3aed" },
      badge: Logo,
    });
  });

  it("falls back to the kind's icon, then to the row's role", () => {
    expect(authorOf(row(1, "user", "authors.iconic"))).toEqual({ avatar: Mic, tone: "user" });
    expect(authorOf(row(2, "assistant", "authors.bare"))).toEqual({ avatar: "assistant", tone: "assistant" });
  });

  it("leaves the prompts core writes itself alone, but not the user's own step request", () => {
    expect(authorOf(row(1, "user", "wakeup"))).toBeUndefined();
    expect(authorOf(row(2, "user", "sub_session"))).toBeUndefined();
    expect(authorOf(row(3, "user", "step_automation"))).toBeUndefined();
    expect(authorOf(row(4, "user", "step_user_request"))).toEqual({ avatar: "user", tone: "user" });
  });

  it("skips an avatar that is neither core's name nor a component", () => {
    registerMessageKind("authors.typo", { label: "Typo", avatar: "orb" as unknown as "user", icon: Mic });
    registerMessageKind("authors.junk", { label: "Junk", avatar: 42 as unknown as "user" });
    expect(authorOf(row(1, "assistant", "authors.typo"))).toEqual({ avatar: Mic, tone: "assistant" });
    expect(authorOf(row(2, "user", "authors.junk"))).toEqual({ avatar: "user", tone: "user" });
  });

  it("takes the role's colour when the kind's tone isn't a colour", () => {
    expect(authorOf(row(1, "assistant", "authors.badtone"))).toEqual({ avatar: Orb, tone: "assistant" });
  });

  it("puts a reply badge on plain assistant replies only", () => {
    expect(authorOf(row(1, "assistant"), Orb)).toEqual({ avatar: "assistant", tone: "assistant", badge: Orb });
    expect(authorOf(row(2, "user"), Orb)).toEqual({ avatar: "user", tone: "user" });
  });
});

describe("replyBadges", () => {
  it("badges the replies in the turn a kind opens, up to the next prompt", () => {
    const badges = replyBadges([
      row(1, "user", "authors.delegated"),
      row(2, "assistant"),
      row(3, "tool"),
      row(4, "assistant"),
      row(5, "assistant", "authors.voice"),
      row(6, "user"),
      row(7, "assistant"),
    ]);
    expect([...badges.byId.keys()]).toEqual([2, 4]);
    expect(badges.byId.get(2)).toBe(Orb);
    expect(badges.pending).toBeUndefined();
  });

  it("gives the reply being written the latest turn's badge", () => {
    expect(replyBadges([row(1, "user"), row(2, "assistant"), row(3, "user", "authors.delegated")]).pending).toBe(Orb);
    expect(replyBadges([row(1, "user", "authors.delegated"), row(2, "user", "authors.heard")]).pending).toBeUndefined();
  });

  it("keeps the badge across a row that doesn't open a turn", () => {
    const badges = replyBadges([row(1, "user", "authors.delegated"), row(2, "user", "wakeup"), row(3, "assistant")]);
    expect(badges.byId.get(3)).toBe(Orb);
  });

  it("badges nothing without a kind that asks for it", () => {
    expect(replyBadges([row(1, "user"), row(2, "assistant")]).byId.size).toBe(0);
    expect(replyBadges([]).pending).toBeUndefined();
  });
});

describe("isCssColor", () => {
  it("accepts hex, colour functions and variables outside a browser", () => {
    for (const color of ["#7c3aed", "#abc", "rgb(124 58 237)", "oklch(0.6 0.2 300)", "var(--accent)"]) {
      expect(isCssColor(color)).toBe(true);
    }
  });

  it("rejects what could escape the declaration, and empty values", () => {
    for (const value of ["", "  ", "#12", "red; background: url(x)", "url(x)", "rgb(1,2,3)) x"]) {
      expect(isCssColor(value)).toBe(false);
    }
  });
});

describe("toneColor", () => {
  it("maps core's tones and passes a kind's colour through", () => {
    expect(toneColor("user", "#f97316")).toBe("var(--accent)");
    expect(toneColor("assistant", "#f97316")).toBe("#f97316");
    expect(toneColor({ color: "#7c3aed" }, "#f97316")).toBe("#7c3aed");
  });
});
