import { useEffect, useRef, useState } from "react";
import { shade } from "../lib/instanceIdentity";
import { parseHex } from "./instanceForm";
import { FIELD, FIELD_BAD } from "./ui";

interface Props {
  /** The colour shown as chosen (hex); "" for none. */
  value: string;
  named: Record<string, string>;
  onChange: (color: string) => void;
  /** Offered when given: back to the colour derived from the name. */
  onClear?: () => void;
  /** The Clear button's hint, when it goes back to something else. */
  clearHint?: string;
  disabled?: boolean;
}

const RING = "outline outline-2 outline-offset-2 outline-text";
const RAINBOW = "conic-gradient(#ef4444, #f59e0b, #22c55e, #06b6d4, #6366f1, #ec4899, #ef4444)";

/** Named swatches, a custom colour (the native picker) and a hex field. */
export function ColorPicker({ value, named, onChange, onClear, clearHint, disabled }: Props) {
  const current = value.toLowerCase();
  const isNamed = Object.values(named).some((c) => c.toLowerCase() === current);
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {Object.entries(named).map(([label, color]) => (
        <button
          key={label}
          type="button"
          disabled={disabled}
          onClick={() => onChange(color)}
          className={`h-4 w-4 rounded-full ${color.toLowerCase() === current ? RING : ""}`}
          style={{ background: color }}
          aria-label={label}
          aria-pressed={color.toLowerCase() === current}
          data-tooltip={`${label} ${color}`}
        />
      ))}
      <CustomSwatch value={current} on={!!current && !isNamed} onChange={onChange} disabled={disabled} />
      <HexField value={current} onChange={onChange} disabled={disabled} />
      {onClear && current && (
        <button
          type="button"
          disabled={disabled}
          onClick={onClear}
          className="text-xs text-muted hover:text-text"
          data-tooltip={clearHint ?? "Back to the colour derived from its name"}
        >
          Clear
        </button>
      )}
    </span>
  );
}

function CustomSwatch({
  value,
  on,
  onChange,
  disabled,
}: {
  value: string;
  on: boolean;
  onChange: (color: string) => void;
  disabled?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  // The native `change` fires once the picker closes; React's onChange fires
  // on every move, which would save each intermediate colour.
  const latest = useRef(onChange);
  latest.current = onChange;
  useEffect(() => {
    const el = input.current;
    if (!el) return;
    const commit = () => {
      const color = parseHex(el.value);
      if (color) latest.current(color);
    };
    el.addEventListener("change", commit);
    return () => el.removeEventListener("change", commit);
  }, []);
  useEffect(() => {
    if (input.current) input.current.value = value ? shade(value, 0) : "#888888";
  }, [value]);
  return (
    <label
      className={`relative h-4 w-4 cursor-pointer rounded-full ${on ? RING : ""}`}
      style={{ background: RAINBOW }}
      data-tooltip="Custom colour"
    >
      <input
        ref={input}
        type="color"
        disabled={disabled}
        className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
        aria-label="Custom colour"
      />
    </label>
  );
}

function HexField({
  value,
  onChange,
  disabled,
}: {
  value: string;
  onChange: (color: string) => void;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const bad = draft.trim() !== "" && parseHex(draft) === null;
  const commit = () => {
    const color = parseHex(draft);
    if (color && color !== value) onChange(color);
  };
  return (
    <input
      value={draft}
      disabled={disabled}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          commit();
        }
      }}
      spellCheck={false}
      placeholder="#rrggbb"
      aria-label="Hex colour"
      aria-invalid={bad}
      className={`${FIELD} w-24 px-1.5 py-0.5 font-mono text-xs ${bad ? FIELD_BAD : ""}`}
    />
  );
}
