import type { ElicitationContent, ElicitationField } from "./elicitationStore";

/** What the form's inputs hold: text for text and number fields. */
export type FormValue = string | boolean | string[];
export type FormValues = Record<string, FormValue>;

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** Length as the server counts it (`maxLength` is in code points, not UTF-16 units). */
function chars(text: string): number {
  return [...text].length;
}

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

/** An RFC 3339 timestamp as a `datetime-local` input shows it (local time), or "". */
export function localInput(value: string): string {
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return "";
  const date = `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())}`;
  return `${date}T${pad(when.getHours())}:${pad(when.getMinutes())}`;
}

/** The inputs' starting values, from the server's defaults. */
export function initialValues(fields: ElicitationField[]): FormValues {
  const values: FormValues = {};
  for (const f of fields) {
    const d = f.default;
    if (f.type === "boolean") values[f.name] = typeof d === "boolean" ? d : false;
    else if (f.type === "multi_enum") values[f.name] = Array.isArray(d) ? d : [];
    else if (d == null || Array.isArray(d)) values[f.name] = "";
    // What the input shows is what Submit sends: a timestamp is shown local.
    else values[f.name] = f.format === "date-time" ? localInput(String(d)) : String(d);
  }
  return values;
}

function isEmpty(value: FormValue | undefined): boolean {
  return value === undefined || value === "" || (Array.isArray(value) && value.length === 0);
}

function numberError(f: ElicitationField, text: string): string | null {
  const n = Number(text);
  if (text.trim() === "" || !Number.isFinite(n)) return "Enter a number.";
  if (f.type === "integer" && !Number.isInteger(n)) return "Enter a whole number.";
  if (f.minimum != null && n < f.minimum) return `At least ${f.minimum}.`;
  if (f.maximum != null && n > f.maximum) return `At most ${f.maximum}.`;
  return null;
}

function textError(f: ElicitationField, text: string): string | null {
  if (f.min_length != null && chars(text) < f.min_length) return `At least ${f.min_length} characters.`;
  if (f.max_length != null && chars(text) > f.max_length) return `At most ${f.max_length} characters.`;
  if (f.format === "email" && !EMAIL.test(text)) return "Enter an email address.";
  if (f.format === "uri" && !/^[A-Za-z][A-Za-z0-9+.-]*:/.test(text)) return "Enter a full address (https://…).";
  return null;
}

/**
 * A required field left empty. Required means present, not nonempty: an empty
 * text or choice list is an answer where the schema allows it; a number, a
 * single choice or a formatted text has no empty value that fits.
 */
function emptyError(f: ElicitationField): string | null {
  if (!f.required) return null;
  if (f.type === "string") return f.format || textError(f, "") ? "Required." : null;
  if (f.type === "multi_enum") return f.min_items ? `Pick at least ${f.min_items}.` : null;
  return "Required.";
}

function fieldError(f: ElicitationField, value: FormValue | undefined): string | null {
  if (isEmpty(value)) return emptyError(f);
  if (f.type === "number" || f.type === "integer") return numberError(f, String(value));
  if (f.type === "string") return textError(f, String(value));
  if (f.type === "multi_enum" && Array.isArray(value)) {
    if (f.min_items != null && value.length < f.min_items) return `Pick at least ${f.min_items}.`;
    if (f.max_items != null && value.length > f.max_items) return `Pick at most ${f.max_items}.`;
  }
  return null;
}

/** One message per field that isn't right yet; empty when the form can be sent. */
export function formErrors(fields: ElicitationField[], values: FormValues): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const f of fields) {
    const error = fieldError(f, values[f.name]);
    if (error) errors[f.name] = error;
  }
  return errors;
}

/** A `datetime-local` value ("2026-12-30T14:05", local time) as RFC 3339 with its offset. */
function dateTime(text: string): string {
  const when = new Date(text);
  return Number.isNaN(when.getTime()) ? text : when.toISOString();
}

/** The answer to send: typed values, empty optional fields left out. */
export function toContent(fields: ElicitationField[], values: FormValues): ElicitationContent {
  const content: ElicitationContent = {};
  for (const f of fields) {
    const value = values[f.name];
    if (f.type === "boolean") content[f.name] = value === true;
    else if (isEmpty(value)) {
      // A required field's empty answer is sent: leaving it out would be no answer.
      if (f.required && f.type === "string") content[f.name] = "";
      else if (f.required && f.type === "multi_enum") content[f.name] = [];
    }
    else if (f.type === "number" || f.type === "integer") content[f.name] = Number(value);
    else if (f.format === "date-time" && typeof value === "string") content[f.name] = dateTime(value);
    else content[f.name] = value;
  }
  return content;
}
