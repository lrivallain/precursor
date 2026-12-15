import type { ComponentType } from "react";
import {
  AlignLeft,
  AudioLines,
  Lightbulb,
  MessageSquare,
  NotebookText,
  Paperclip,
  Shapes,
  Sparkles,
  StickyNote,
  Type,
  User,
} from "lucide-react";
import type { IQField } from "../lib/types";

export type FieldIcon = ComponentType<{ size?: number; className?: string }>;

// Which field an IQ hit matched → badge label + icon, shared by the ⌘K palette
// and the IQ page so a hit reads the same in both.
export const IQ_FIELD_META: Record<IQField, { label: string; icon: FieldIcon }> = {
  title: { label: "Title", icon: Type },
  description: { label: "Description", icon: AlignLeft },
  message: { label: "Message", icon: MessageSquare },
  prompt: { label: "Prompt", icon: User },
  answer: { label: "Answer", icon: Sparkles },
  transcript: { label: "Transcript", icon: AudioLines },
  insight: { label: "Insight", icon: Lightbulb },
  notes: { label: "Notes", icon: StickyNote },
  summary: { label: "Summary", icon: Sparkles },
  brief: { label: "Brief", icon: NotebookText },
  attachment: { label: "Attachment", icon: Paperclip },
  memory: { label: "Memory", icon: StickyNote },
  canvas: { label: "Canvas", icon: Shapes },
};
