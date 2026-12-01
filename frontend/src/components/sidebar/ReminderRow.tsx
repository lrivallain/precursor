import { Check, MessageSquare, MessagesSquare } from "lucide-react";
import type { ReminderItem } from "../../lib/types";

interface ReminderRowProps {
  item: ReminderItem;
  onSelect: (item: ReminderItem) => void;
  onDone: (item: ReminderItem) => void;
}
export function ReminderRow({ item, onSelect, onDone }: ReminderRowProps) {
  const Icon = item.container === "chat" ? MessageSquare : MessagesSquare;
  return (
    <li>
      <div
        className="group flex items-center gap-1.5 px-2 py-1 rounded cursor-pointer text-sm hover:bg-surface text-text/90"
        onClick={() => onSelect(item)}
        title={item.note?.trim() || "Reminder"}
      >
        <Icon size={12} className="text-accent shrink-0" />
        <span className="flex-1 truncate font-semibold">{item.title}</span>
        <button
          type="button"
          className="hover-reveal shrink-0 p-0.5 rounded text-muted hover:text-text hover:bg-border opacity-0 group-hover:opacity-100"
          aria-label="Mark reminder done"
          data-tooltip="Done"
          onClick={(e) => {
            e.stopPropagation();
            onDone(item);
          }}
        >
          <Check size={13} />
        </button>
      </div>
    </li>
  );
}
