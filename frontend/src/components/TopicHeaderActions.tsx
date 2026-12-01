import { FileText, ListChecks, MessageSquarePlus, Pin, PinOff, Settings as SettingsIcon } from "lucide-react";
import { useIsNarrow } from "../lib/useMediaQuery";
import { startSideChat } from "../lib/sideChats";
import { toggleTopicSummary } from "../lib/summaryOpen";
import type { Topic } from "../lib/types";
import { OverflowMenu } from "./OverflowMenu";
import {
  STEP_PLAN_BUSY_HINT,
  StartStepPlanButton,
  StepPlanError,
  useStartStepPlan,
} from "./steps/StartStepPlanButton";

const ICON_BUTTON = "p-2 rounded hover:bg-surface shrink-0";

interface Props {
  topic: Topic;
  togglePin: () => void;
  openSettings: () => void;
}

// The open topic's header actions: a row of icon buttons, folded into one "⋯"
// menu on a narrow screen, where the row would crowd out the title.
export function TopicHeaderActions({ topic, togglePin, openSettings }: Props) {
  const narrow = useIsNarrow();
  const stepPlan = useStartStepPlan(topic.id);
  const openSummary = (): void => toggleTopicSummary(topic.id);
  const sideChat = (): void => void startSideChat(topic.id).catch(() => {});

  if (narrow) {
    return (
      <span className="relative shrink-0">
        <OverflowMenu
          label="Topic actions"
          buttonClassName={`${ICON_BUTTON} ${stepPlan.error ? "text-red-500" : ""}`}
          iconSize={18}
          onOpen={stepPlan.dismissError}
          items={[
            { label: "Topic summary", icon: FileText, onSelect: openSummary },
            { label: "New side chat", icon: MessageSquarePlus, onSelect: sideChat },
            {
              label: "Step by step",
              icon: ListChecks,
              onSelect: stepPlan.start,
              disabledReason: stepPlan.busy ? STEP_PLAN_BUSY_HINT : undefined,
            },
            {
              label: topic.pinned ? "Unpin topic" : "Pin topic",
              icon: topic.pinned ? PinOff : Pin,
              onSelect: togglePin,
            },
            { label: "Topic settings", icon: SettingsIcon, onSelect: openSettings, separated: true },
          ]}
        />
        <StepPlanError error={stepPlan.error} />
      </span>
    );
  }

  return (
    <>
      <button
        className={ICON_BUTTON}
        aria-label="Toggle topic summary"
        data-tooltip={"Topic summary\nStatus, open actions and key information"}
        onClick={openSummary}
      >
        <FileText size={18} />
      </button>
      <button
        className={ICON_BUTTON}
        aria-label="New side chat"
        data-tooltip={"New side chat\nStart a chat linked to this topic, to explore a tangent without adding it here"}
        onClick={sideChat}
      >
        <MessageSquarePlus size={18} />
      </button>
      <StartStepPlanButton plan={stepPlan} />
      <button
        className={ICON_BUTTON}
        aria-label={topic.pinned ? "Unpin topic" : "Pin topic"}
        data-tooltip={topic.pinned ? "Unpin topic" : "Pin topic"}
        onClick={togglePin}
      >
        {topic.pinned ? <PinOff size={18} className="text-accent" /> : <Pin size={18} />}
      </button>
      <button
        className={ICON_BUTTON}
        aria-label="Topic settings"
        data-tooltip="Topic settings"
        onClick={openSettings}
      >
        <SettingsIcon size={18} />
      </button>
    </>
  );
}
