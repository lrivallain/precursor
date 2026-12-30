import { useEffect, useId, useRef, useState } from "react";
import { Check, ExternalLink, Loader2, MessageCircleQuestion, X } from "lucide-react";
import { apiErrorMessage } from "../lib/api";
import { formErrors, initialValues, toContent, type FormValue, type FormValues } from "../lib/elicitationForm";
import {
  elicitationListStore,
  elicitationsOf,
  linkHost,
  type Elicitation,
  type ElicitationAction,
  type ElicitationContent,
  type ElicitationField,
} from "../lib/elicitationStore";
import { useStoreVersion } from "../lib/externalStore";
import { Select } from "./Select";

/** The questions MCP servers ask in this conversation during a tool call (#730). */
export function ElicitationCards({ kind, id }: { kind: "topic" | "chat"; id: number }) {
  useStoreVersion(elicitationListStore);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    void elicitationListStore.loadShared().catch(() => {});
  }, []);
  const items = elicitationsOf(elicitationListStore.list(), kind, id, now);
  const open = items.length > 0;
  useEffect(() => {
    if (!open) return;
    const handle = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(handle);
  }, [open]);
  const announced = useAnnouncement(items[items.length - 1]);
  return (
    <>
      {/* Always mounted: screen readers skip a live region inserted with its text. */}
      <span className="sr-only" role="status">
        {announced}
      </span>
      {open && (
        <div className="flex flex-col gap-2" role="group" aria-label="Questions from tool servers">
          {items.map((item) => (
            <ElicitationCard key={item.id} item={item} now={now} />
          ))}
        </div>
      )}
    </>
  );
}

/** What the live region says: each new question once, never an older one again. */
function useAnnouncement(newest: Elicitation | undefined): string {
  const seen = useRef(new Set<string>());
  const [text, setText] = useState("");
  useEffect(() => {
    if (!newest || seen.current.has(newest.id)) return;
    seen.current.add(newest.id);
    setText(`${newest.server} asks: ${newest.message}`);
  }, [newest]);
  return text;
}

function remaining(item: Elicitation, now: number): string {
  const seconds = Math.max(0, Math.round((Date.parse(item.expires_at) - now) / 1000));
  return seconds >= 60 ? `${Math.ceil(seconds / 60)} min` : `${seconds}s`;
}

function ElicitationCard({ item, now }: { item: Elicitation; now: number }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function send(action: ElicitationAction, content?: ElicitationContent): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      await elicitationListStore.answer(item.id, action, content);
    } catch (err) {
      setError(apiErrorMessage(err, "Could not send the answer"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="w-full rounded-lg border border-sky-500/50 bg-sky-500/5 text-sm">
      <div className="flex items-center gap-2 px-3 py-2">
        <MessageCircleQuestion size={14} className="shrink-0 text-sky-600 dark:text-sky-400" />
        <span className="text-[11px] font-semibold uppercase tracking-wide text-sky-700 dark:text-sky-300">
          {item.server} asks
        </span>
        {item.tool && <span className="truncate font-mono text-xs">{item.tool}</span>}
        {busy && <Loader2 size={12} className="ml-auto animate-spin text-muted" />}
      </div>
      {/* The server's own words: plain text, never markup. */}
      <p className="px-3 pb-2 text-xs text-text/90 whitespace-pre-wrap break-words">{item.message}</p>
      {item.mode === "url" ? (
        <UrlAnswer item={item} busy={busy} onAnswer={send} />
      ) : (
        <FormAnswer item={item} busy={busy} onAnswer={send} />
      )}
      {error && <p className="px-3 pb-2 text-xs text-red-600 dark:text-red-400">{error}</p>}
      <p className="border-t border-sky-500/20 px-3 py-1.5 text-[11px] text-muted">
        Asked by the {item.server} server, not Precursor. Never enter passwords or keys here. Cancelled
        automatically in {remaining(item, now)}.
      </p>
    </div>
  );
}

interface AnswerProps {
  item: Elicitation;
  busy: boolean;
  onAnswer: (action: ElicitationAction, content?: ElicitationContent) => Promise<void>;
}

const PRIMARY =
  "inline-flex items-center gap-1 rounded bg-sky-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50";
const SECONDARY = "rounded border border-border px-2.5 py-1 text-xs hover:bg-border/40 disabled:opacity-50";

function DeclineButtons({ busy, onAnswer, declineLabel = "Decline" }: Omit<AnswerProps, "item"> & { declineLabel?: string }) {
  return (
    <>
      <button type="button" disabled={busy} onClick={() => void onAnswer("decline")} className={SECONDARY}>
        <X size={12} className="inline" /> {declineLabel}
      </button>
      <button
        type="button"
        disabled={busy}
        onClick={() => void onAnswer("cancel")}
        className="text-xs text-muted hover:text-text disabled:opacity-50"
        data-tooltip="Dismiss without answering"
      >
        Cancel
      </button>
    </>
  );
}

function openLink(url: string): void {
  window.open(url, "_blank", "noopener,noreferrer");
}

function UrlAnswer({ item, busy, onAnswer }: AnswerProps) {
  const [opened, setOpened] = useState(false);
  const url = item.url ?? "";
  const host = linkHost(item);
  // "required": the call failed until the user is done; the server may say so itself.
  const waitsForDone = item.kind === "required";
  return (
    <div className="flex flex-col gap-2 border-t border-sky-500/30 px-3 py-2">
      <p className="text-xs">
        Opens <strong className="font-semibold">{host}</strong>{" "}
        <span className="text-muted break-all" data-tooltip={url}>
          in a new tab
        </span>
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={busy}
          className={PRIMARY}
          onClick={() => {
            openLink(url);
            setOpened(true);
            if (!waitsForDone) void onAnswer("accept");
          }}
        >
          <ExternalLink size={12} /> Open {host}
        </button>
        {waitsForDone && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void onAnswer("accept")}
            className={opened ? PRIMARY : SECONDARY}
            data-tooltip="Continue the tool call once you're done on the page"
          >
            <Check size={12} className="inline" /> Done
          </button>
        )}
        {waitsForDone ? (
          <button type="button" disabled={busy} onClick={() => void onAnswer("cancel")} className={SECONDARY}>
            Cancel
          </button>
        ) : (
          <DeclineButtons busy={busy} onAnswer={onAnswer} />
        )}
      </div>
    </div>
  );
}

function FormAnswer({ item, busy, onAnswer }: AnswerProps) {
  const [values, setValues] = useState<FormValues>(() => initialValues(item.fields));
  const [tried, setTried] = useState(false);
  const errors = formErrors(item.fields, values);
  const valid = Object.keys(errors).length === 0;

  function submit(): void {
    setTried(true);
    if (valid) void onAnswer("accept", toContent(item.fields, values));
  }

  return (
    <form
      noValidate
      className="flex flex-col gap-2 border-t border-sky-500/30 px-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      {item.fields.map((f) => (
        <FieldRow
          key={f.name}
          field={f}
          value={values[f.name]}
          error={tried ? errors[f.name] : undefined}
          disabled={busy}
          onChange={(v) => setValues((prev) => ({ ...prev, [f.name]: v }))}
        />
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={busy} className={PRIMARY}>
          <Check size={12} /> {item.fields.length > 0 ? "Submit" : "Accept"}
        </button>
        <DeclineButtons busy={busy} onAnswer={onAnswer} />
      </div>
    </form>
  );
}

interface FieldProps {
  field: ElicitationField;
  value: FormValue | undefined;
  error?: string;
  disabled: boolean;
  onChange: (value: FormValue) => void;
  /** The input's id, and its description's and error's (set by `FieldRow`). */
  ids?: { input: string; describedBy: string | undefined };
}

const INPUT = "w-full rounded border border-border bg-bg px-2 py-1 text-xs";

function FieldRow(props: FieldProps) {
  const { field: f, error } = props;
  const label = `${f.title}${f.required ? " *" : ""}`;
  const id = useId();
  const describedBy = [f.description ? `${id}-desc` : "", error ? `${id}-err` : ""].filter(Boolean).join(" ");
  if (f.type === "boolean") {
    return (
      <label className="flex items-start gap-2 text-xs">
        <input
          type="checkbox"
          checked={props.value === true}
          disabled={props.disabled}
          onChange={(e) => props.onChange(e.target.checked)}
          className="mt-0.5"
        />
        <span>
          {label}
          {f.description && <span className="block text-[11px] text-muted">{f.description}</span>}
        </span>
      </label>
    );
  }
  return (
    <div className="flex flex-col gap-1 text-xs">
      {/* The dropdown names itself (`ariaLabel`): it has no input to point a label at. */}
      {f.type === "enum" ? (
        <span className="font-medium">{label}</span>
      ) : (
        <label htmlFor={id} className="font-medium">
          {label}
        </label>
      )}
      {f.description && (
        <span id={`${id}-desc`} className="text-[11px] text-muted">
          {f.description}
        </span>
      )}
      <FieldInput {...props} ids={{ input: id, describedBy: describedBy || undefined }} />
      {error && (
        <span id={`${id}-err`} className="text-[11px] text-red-600 dark:text-red-400">
          {error}
        </span>
      )}
    </div>
  );
}

const TEXT_TYPES: Record<string, string> = { email: "email", uri: "url", date: "date", "date-time": "datetime-local" };

function FieldInput(props: FieldProps) {
  const { field: f, value, disabled, onChange } = props;
  if (f.type === "enum") {
    return (
      <Select
        value={typeof value === "string" ? value : ""}
        onChange={onChange}
        options={f.options.map((o) => ({ value: o.value, label: o.title }))}
        disabled={disabled}
        ariaLabel={props.error ? `${f.title}: ${props.error}` : f.title}
        size="sm"
        fullWidth
      />
    );
  }
  return f.type === "multi_enum" ? <MultiChoice {...props} /> : <TextInput {...props} />;
}

function MultiChoice({ field: f, value, error, disabled, onChange, ids }: FieldProps) {
  const chosen = Array.isArray(value) ? value : [];
  return (
    <div
      className="flex flex-wrap gap-x-3 gap-y-1"
      role="group"
      aria-label={f.title}
      aria-describedby={ids?.describedBy}
      aria-invalid={error ? true : undefined}
    >
      {f.options.map((o) => (
        <label key={o.value} className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={chosen.includes(o.value)}
            disabled={disabled}
            onChange={(e) => onChange(e.target.checked ? [...chosen, o.value] : chosen.filter((v) => v !== o.value))}
          />
          {o.title}
        </label>
      ))}
    </div>
  );
}

function TextInput({ field: f, value, error, disabled, onChange, ids }: FieldProps) {
  const numeric = f.type === "number" || f.type === "integer";
  return (
    <input
      type={numeric ? "number" : (TEXT_TYPES[f.format ?? ""] ?? "text")}
      step={f.type === "integer" ? 1 : "any"}
      id={ids?.input}
      value={typeof value === "string" ? value : ""}
      disabled={disabled}
      required={f.required}
      aria-required={f.required}
      aria-invalid={error ? true : undefined}
      aria-describedby={ids?.describedBy}
      onChange={(e) => onChange(e.target.value)}
      className={INPUT}
    />
  );
}
