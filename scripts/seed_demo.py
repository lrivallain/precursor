"""Seed a throwaway Precursor database with demo data for documentation screenshots.

The website's screenshots must never show real data or a real GitHub account
(see ``website/features/AGENTS.md``). This script builds a self-contained demo
database from scratch so every shot is reproducible and privacy-safe:

    PRECURSOR_DATABASE_URL=sqlite+aiosqlite:///./demo.db \\
    PRECURSOR_DATA_DIR=./demo-data \\
    uv run python scripts/seed_demo.py

It writes **only** to the database and data directory named by those variables,
and refuses to touch the default ``precursor.db`` so a stray invocation can't
overwrite a real install. Run the demo server with ``gh`` off its ``PATH`` and no
GitHub token saved, so the persona footer reads "Guest / Not connected".
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def _guard() -> None:
    """Refuse to run against anything that looks like a real install."""
    url = os.environ.get("PRECURSOR_DATABASE_URL", "")
    if not url:
        raise SystemExit("Set PRECURSOR_DATABASE_URL to a throwaway database first.")
    if "demo" not in url:
        raise SystemExit(f"Refusing to seed a database whose URL has no 'demo' in it: {url}")
    if not os.environ.get("PRECURSOR_DATA_DIR", ""):
        raise SystemExit("Set PRECURSOR_DATA_DIR to a throwaway directory first.")


_guard()

from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from precursor.backend.db import SessionLocal, init_db  # noqa: E402
from precursor.backend.models.agent_artifact import AgentArtifact  # noqa: E402
from precursor.backend.models.agent_event import AgentEventRecord  # noqa: E402
from precursor.backend.models.agent_run import AgentRun  # noqa: E402
from precursor.backend.models.agent_session import AgentSession  # noqa: E402
from precursor.backend.models.chat import Chat  # noqa: E402
from precursor.backend.models.collection import Collection  # noqa: E402
from precursor.backend.models.conversation_artifact import ConversationArtifact  # noqa: E402
from precursor.backend.models.meeting import (  # noqa: E402
    MeetingInsight,
    MeetingSegment,
    MeetingSession,
)
from precursor.backend.models.memory import Memory  # noqa: E402
from precursor.backend.models.message import (  # noqa: E402
    MESSAGE_KIND_COMPACTION,
    Message,
    MessageRole,
)
from precursor.backend.models.role import Role  # noqa: E402
from precursor.backend.models.settings import AppSetting  # noqa: E402
from precursor.backend.models.skill import Skill  # noqa: E402
from precursor.backend.models.step_plan import Step, StepArtifactVersion, StepPlan  # noqa: E402
from precursor.backend.models.topic import Topic  # noqa: E402
from precursor.backend.models.topic_schedule import TopicSchedule  # noqa: E402
from precursor.backend.models.topic_summary import TopicSummary  # noqa: E402
from precursor.backend.models.workflow import (  # noqa: E402
    Workflow,
    WorkflowRun,
    WorkflowRunStep,
    WorkflowStep,
)
from precursor.backend.models.workflow_state import WorkflowState  # noqa: E402
from precursor.backend.models.workspace import Workspace  # noqa: E402
from precursor.backend.schemas.agent import AgentEvent  # noqa: E402
from precursor.backend.services.agents.directives import (  # noqa: E402
    _CONTINUE_NUDGE,
    strip_control_directives,
)
from precursor.backend.services.schedule_timing import RecurrenceRule  # noqa: E402
from scripts.demo_canvases import seed_canvas_chat  # noqa: E402
from scripts.demo_side_chats import seed_side_chats  # noqa: E402
from scripts.demo_sub_sessions import seed_sub_sessions  # noqa: E402

NOW = datetime.now(UTC)


def ago(**kw: float) -> datetime:
    return NOW - timedelta(**kw)


# --------------------------------------------------------------------------
# Skills live on disk as <skills_dir>/<name>/SKILL.md, shared with the Copilot
# CLI. Point PRECURSOR_SKILLS_DIR at a demo folder and write fixtures into it.
# --------------------------------------------------------------------------
DEMO_SKILLS = {
    "release-notes": (
        "Turn a list of merged pull requests into release notes",
        "Group the changes by theme, lead each entry with the user-visible\n"
        "effect rather than the implementation, and keep every bullet to one\n"
        "sentence. Drop pure refactors and dependency bumps unless they change\n"
        "behaviour.",
    ),
    "rewrite": (
        "Rewrite text to be clearer and more concise",
        "Preserve the author's meaning and register. Cut hedging and filler,\n"
        "prefer the active voice, and never add a claim that wasn't there.",
    ),
    "standup": (
        "Summarise a thread as a stand-up update",
        "Answer three questions in order: what moved, what is blocked, and what\n"
        "is next. Three bullets each at most, no preamble.",
    ),
    "triage": (
        "Triage a bug report into a severity and an owner",
        "Restate the failure in one line, judge severity against user impact,\n"
        "then name the area of the codebase most likely responsible.",
    ),
}


# The "Handbook" git workspace: a local bare repository stands in for the
# remote, with a short history and a few uncommitted edits in the working copy.
_HANDBOOK_HISTORY: list[tuple[str, str, str, dict[str, str]]] = [
    (
        "Alex Chen <alex@example.com>",
        "2026-09-14T09:30:00+02:00",
        "Start the team handbook",
        {
            "README.md": "# Team handbook\n\nHow the platform team works: on-call, releases and reviews.\n\n"
            "- [On-call](on-call.md)\n- [Releases](releases.md)\n",
            "on-call.md": "# On-call\n\nThe on-call engineer owns production alerts for one week,\n"
            "Monday to Monday.\n\n## Handoff\n\n- Walk through open incidents with the next on-call.\n"
            "- Hand over the pager in the team channel.\n\n## Escalation\n\n"
            "Page the service owner after 30 minutes without progress.\n",
        },
    ),
    (
        "Sam Rivera <sam@example.com>",
        "2026-09-17T14:05:00+02:00",
        "Add the release checklist",
        {
            "releases.md": "# Releases\n\n1. Freeze the branch on Wednesday.\n"
            "2. Run the load test against staging.\n3. Publish the engineering digest.\n",
        },
    ),
    (
        "Alex Chen <alex@example.com>",
        "2026-09-22T11:40:00+02:00",
        "Page owners sooner",
        {
            "on-call.md": "# On-call\n\nThe on-call engineer owns production alerts for one week,\n"
            "Monday to Monday.\n\n## Handoff\n\n- Walk through open incidents with the next on-call.\n"
            "- Hand over the pager in the team channel.\n\n## Escalation\n\n"
            "Page the service owner after 15 minutes without progress.\n",
        },
    ),
]

# Branches only the remote has (the clone is single-branch), for the picker.
_HANDBOOK_REMOTE_BRANCHES: list[tuple[str, str, str, dict[str, str]]] = [
    (
        "release/2026.10",
        "2026-09-24T16:20:00+02:00",
        "Cut the October release notes",
        {
            "releases.md": "# Releases\n\n1. Freeze the branch on Wednesday.\n"
            "2. Run the load test against staging.\n3. Publish the engineering digest.\n"
            "4. Tag the release.\n"
        },
    ),
    (
        "drafts/incident-template",
        "2026-09-25T10:05:00+02:00",
        "Draft an incident report template",
        {
            "incident-template.md": "# Incident report\n\n## Impact\n\n## Timeline\n\n## Follow-ups\n"
        },
    ),
]

_HANDBOOK_EDITS = {
    "README.md": "# Team handbook\n\nHow the platform team works: on-call, releases and reviews.\n\n"
    "- [On-call](on-call.md)\n- [Releases](releases.md)\n- [Incident reviews](incident-review.md)\n",
    "on-call.md": "# On-call\n\nThe on-call engineer owns production alerts for one week,\n"
    "Monday to Monday.\n\n## Handoff\n\n- Walk through open incidents with the next on-call.\n"
    "- Review the error budget together.\n"
    "- Hand over the pager and post the handoff note in #platform-oncall.\n\n## Escalation\n\n"
    "Page the service owner after 15 minutes without progress.\n",
    "incident-review.md": "# Incident reviews\n\nHold a blameless review within five working days\n"
    "of any customer-facing incident.\n",
}


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> None:
    # The developer's own git config (signing, hooks, aliases) stays out of it.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **(env or {})}
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def seed_handbook_repo(data_dir: Path) -> str:
    """Create the bare remote and the working copy; return the remote's URL."""
    remotes = data_dir / "git-remotes"
    bare = remotes / "handbook.git"
    seed = remotes / "seed"
    shutil.rmtree(remotes, ignore_errors=True)
    remotes.mkdir(parents=True)
    _git(remotes, "init", "--bare", "--initial-branch=main", str(bare))
    _git(remotes, "init", "--initial-branch=main", str(seed))

    def commit(author: str, date: str, message: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            (seed / name).write_text(text, encoding="utf-8")
        who, email = author[: author.index(" <")], author[author.index("<") + 1 : -1]
        env = {
            "GIT_AUTHOR_NAME": who,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": who,
            "GIT_COMMITTER_EMAIL": email,
            "GIT_AUTHOR_DATE": date,
            "GIT_COMMITTER_DATE": date,
        }
        _git(seed, "add", "-A", env=env)
        _git(seed, "commit", "-m", message, env=env)

    for author, date, message, files in _HANDBOOK_HISTORY:
        commit(author, date, message, files)
    for branch, date, message, files in _HANDBOOK_REMOTE_BRANCHES:
        _git(seed, "switch", "-c", branch, "main")
        commit("Sam Rivera <sam@example.com>", date, message, files)
    _git(seed, "push", str(bare), "main", *(b for b, *_ in _HANDBOOK_REMOTE_BRANCHES))
    shutil.rmtree(seed)

    url = bare.resolve().as_uri()
    clone = data_dir / "workspaces" / "handbook"
    shutil.rmtree(clone, ignore_errors=True)
    _git(data_dir, "clone", "--branch", "main", "--single-branch", url, str(clone))
    # A local branch not pushed yet.
    _git(clone, "branch", "--no-track", "notes/onboarding")
    for name, text in _HANDBOOK_EDITS.items():
        (clone / name).write_text(text, encoding="utf-8")
    return url


_ESCALATION = (
    "# Escalation\n\n"
    "1. Page the on-call engineer.\n"
    "2. After 15 minutes, page the service owner.\n"
    "3. After an hour, page the engineering manager.\n"
)


def seed_runbooks_repo(data_dir: Path) -> str:
    """A clone that diverged from its remote on the same line: Pull, then Merge,
    stops on a conflict (the conflict screenshot)."""
    remotes = data_dir / "git-remotes"
    bare = remotes / "runbooks.git"
    seed = remotes / "runbooks-seed"
    _git(remotes, "init", "--bare", "--initial-branch=main", str(bare))
    _git(remotes, "init", "--initial-branch=main", str(seed))

    def commit(where: Path, who: str, email: str, date: str, message: str, text: str) -> None:
        (where / "escalation.md").write_text(text, encoding="utf-8")
        env = {
            "GIT_AUTHOR_NAME": who,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": who,
            "GIT_COMMITTER_EMAIL": email,
            "GIT_AUTHOR_DATE": date,
            "GIT_COMMITTER_DATE": date,
        }
        _git(where, "add", "-A", env=env)
        _git(where, "commit", "-m", message, env=env)

    commit(
        seed,
        "Alex Chen",
        "alex@example.com",
        "2026-09-15T10:00:00+02:00",
        "Write the escalation runbook",
        _ESCALATION,
    )
    _git(seed, "push", str(bare), "main")
    url = bare.resolve().as_uri()
    clone = data_dir / "workspaces" / "runbooks"
    shutil.rmtree(clone, ignore_errors=True)
    _git(data_dir, "clone", "--branch", "main", "--single-branch", url, str(clone))
    commit(
        seed,
        "Sam Rivera",
        "sam@example.com",
        "2026-09-26T09:10:00+02:00",
        "Page owners after 10 minutes",
        _ESCALATION.replace(
            "2. After 15 minutes, page the service owner.",
            "2. After 10 minutes, page the service owner and post in #incidents.",
        ),
    )
    _git(seed, "push", str(bare), "main")
    shutil.rmtree(seed)
    commit(
        clone,
        "Alex Chen",
        "alex@example.com",
        "2026-09-25T16:45:00+02:00",
        "Loop in the team lead",
        _ESCALATION.replace(
            "2. After 15 minutes, page the service owner.",
            "2. After 15 minutes, page the service owner and the team lead.",
        ),
    )
    return url


def write_skill_files(skills_dir: Path) -> None:
    for name, (description, instructions) in DEMO_SKILLS.items():
        folder = skills_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\n{instructions}\n",
            encoding="utf-8",
        )


# --------------------------------------------------------------------------
# An autonomous agent whose deliverable was refined over two follow-ups, so the
# cockpit shows a result with three versions and three folded turns.
# --------------------------------------------------------------------------
_GUIDE_SERVICES = (
    "- **Gateway** — every request enters here; it owns rate limiting.\n"
    "- **Ledger** — the source of truth for billing events.\n"
    "- **Notifier** — email and push, driven by the event bus.\n"
)
_GUIDE_V1 = (
    "# Platform onboarding guide\n\n"
    "## Week one\n"
    "1. Request access to the cloud console, the deploy pipeline and the on-call rota.\n"
    "2. Clone the service catalogue and run `make dev` for the gateway.\n"
    "3. Pair with your buddy on one small fix and ship it.\n\n"
    "## The services you'll touch first\n" + _GUIDE_SERVICES + "\n"
    "## How we ship\n"
    "Small pull requests, reviewed within a day. A merge to `main` deploys to staging; "
    "production releases go out every Tuesday."
)
_GUIDE_V2 = (
    _GUIDE_V1 + "\n\n## Joining on-call\n"
    "- Shadow two rotations before you carry the pager.\n"
    "- Every alert links a runbook. If one doesn't, write it after the incident.\n"
    "- Hand over at 10:00 on Mondays with a written summary in #platform-oncall."
)
_GUIDE_V3 = (
    "# Platform onboarding guide\n\n"
    "## First-week checklist\n"
    "- [ ] Access: cloud console, deploy pipeline, on-call rota\n"
    "- [ ] Run the gateway locally with `make dev`\n"
    "- [ ] Ship one small fix with your buddy\n"
    "- [ ] Read the Gateway, Ledger and Notifier runbooks\n"
    "- [ ] Shadow one on-call handover\n\n"
    "## The services\n" + _GUIDE_SERVICES + "\n"
    "## Shipping and on-call\n"
    "Small pull requests, reviewed within a day. `main` deploys to staging and production "
    "ships on Tuesdays. Shadow two on-call rotations before you carry the pager."
)
_GUIDE_TURNS = [
    {
        "at": {"hours": 3},
        "prompt": (
            "Write an onboarding guide for engineers joining the platform team, "
            "from the handbook and the service catalogue."
        ),
        "steps": [
            ("say", "I'll start from the team handbook, then map the services a newcomer meets."),
            ("tool", "workspace-read_file", '{"path": "handbook/README.md"}', "412 lines read."),
            ("say", "PROGRESS: 40 | Read the handbook; mapping the services next."),
            ("nudge",),
            ("tool", "workspace-search", '{"query": "owner: platform"}', "3 services match."),
            ("think", "Lead with access and tooling, then the services, then how we ship."),
        ],
        "prose": "",
        "title": "Platform onboarding guide",
        "body": _GUIDE_V1,
        "complete": (
            "Drafted a first onboarding guide: week-one access and setup, the three "
            "services a newcomer touches first, and how the team ships."
        ),
    },
    {
        "at": {"hours": 2, "minutes": 30},
        "prompt": "Add a section on joining on-call.",
        "steps": [
            ("tool", "workspace-read_file", '{"path": "runbooks/oncall.md"}', "96 lines read."),
            ("say", "The on-call runbook covers shadowing and handover, so I'll draw on it."),
        ],
        "prose": "",
        "title": "Platform onboarding guide (with on-call)",
        "body": _GUIDE_V2,
        "complete": (
            "Added a Joining on-call section, drawn from the on-call runbook: shadowing "
            "first, runbooks for every alert, and the Monday handover."
        ),
    },
    {
        "at": {"hours": 2},
        "prompt": "Too long for day one. Make it shorter and lead with a first-week checklist.",
        "steps": [
            ("think", "Newcomers skim: move every action into a checklist, merge the prose."),
            ("say", "PROGRESS: 70 | Folded the actions into a checklist; tightening the rest."),
        ],
        "prose": (
            "I cut the guide by about half. Everything a newcomer has to *do* is now a "
            "checklist at the top; shipping and on-call share one short section."
        ),
        "title": "Platform onboarding guide — first-week checklist",
        "body": _GUIDE_V3,
        "complete": (
            "Shortened the guide by half and led with a first-week checklist; shipping "
            "and on-call now share one section."
        ),
    },
]


async def _seed_refined_agent(s: AsyncSession) -> None:
    """Add "Onboarding guide writer": one run, three prompts, three result versions."""
    last = _GUIDE_TURNS[-1]
    agent = AgentSession(
        title="Onboarding guide writer",
        task_prompt=_GUIDE_TURNS[0]["prompt"],
        status="completed",
        autonomy_enabled=True,
        max_steps=12,
        progress=100,
        model="gpt-5",
        result_summary=last["complete"],
        total_input_tokens=212_400,
        total_output_tokens=9_800,
        finished_at=ago(hours=1, minutes=56),
        last_activity_at=ago(hours=1, minutes=56),
        last_read_at=NOW,
    )
    s.add(agent)
    await s.flush()
    run = AgentRun(
        agent_id=agent.id,
        status="completed",
        model=agent.model,
        progress=100,
        result_summary=agent.result_summary,
        total_input_tokens=agent.total_input_tokens,
        total_output_tokens=agent.total_output_tokens,
        started_at=ago(hours=3),
        finished_at=agent.finished_at,
        last_activity_at=agent.finished_at,
    )
    s.add(run)
    await s.flush()
    agent.current_run_id = run.id

    events: list[AgentEvent] = []
    for n, turn in enumerate(_GUIDE_TURNS):
        start: datetime = ago(**turn["at"])
        clock = [start]

        def tick(seconds: float, clock: list[datetime] = clock) -> datetime:
            clock[0] = clock[0] + timedelta(seconds=seconds)
            return clock[0]

        # Prompts carry an SDK id, as live ones do, so the demo can preview a rewind.
        events.append(
            AgentEvent(
                kind="UserMessageData",
                text=turn["prompt"],
                at=start,
                event_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"demo-guide-{n}")),
            )
        )
        events.append(AgentEvent(kind="turn_start", at=tick(1)))
        for i, step in enumerate(turn["steps"]):
            if step[0] == "say":
                events.append(AgentEvent(kind="assistant_message", text=step[1], at=tick(6)))
            elif step[0] == "think":
                events.append(AgentEvent(kind="reasoning", text=step[1], at=tick(9)))
            elif step[0] == "nudge":
                events.append(AgentEvent(kind="turn_end", at=tick(1)))
                events.append(AgentEvent(kind="AssistantIdleData", at=tick(1)))
                events.append(AgentEvent(kind="UserMessageData", text=_CONTINUE_NUDGE, at=tick(1)))
                events.append(AgentEvent(kind="turn_start", at=tick(1)))
            else:
                _, tool, args, result = step
                request_id = f"demo-{n}-{i}"
                events.append(
                    AgentEvent(
                        kind="ToolExecutionStartData",
                        tool_name=tool,
                        request_id=request_id,
                        data={"arguments": args},
                        at=tick(4),
                    )
                )
                events.append(
                    AgentEvent(
                        kind="ToolExecutionCompleteData",
                        tool_status="done",
                        request_id=request_id,
                        data={"result": result},
                        at=tick(18),
                    )
                )
        final = "\n\n".join(
            part
            for part in (
                turn["prose"],
                f"ARTIFACT: {turn['title']}\n{turn['body']}\nEND_ARTIFACT",
                f"OBJECTIVE_COMPLETE: {turn['complete']}",
            )
            if part
        )
        events.append(
            AgentEvent(kind="usage", data={"model": "gpt-5", "output_tokens": 1800}, at=tick(20))
        )
        final_at = tick(24)
        events.append(AgentEvent(kind="assistant_message", text=final, at=final_at))
        events.append(AgentEvent(kind="turn_end", at=tick(1)))
        events.append(AgentEvent(kind="AssistantIdleData", at=tick(0.2)))
        events.append(AgentEvent(kind="idle", at=tick(0.1)))
        # What the goal loop publishes when the turn settles: the ARTIFACT block as
        # an output, and the completion as the auto-captured result.
        s.add_all(
            [
                AgentArtifact(
                    agent_id=agent.id,
                    agent_run_id=run.id,
                    key="output",
                    kind="text",
                    title=turn["title"],
                    content=turn["body"],
                    created_at=tick(0.1),
                ),
                AgentArtifact(
                    agent_id=agent.id,
                    agent_run_id=run.id,
                    key="result",
                    kind="text",
                    title="Result",
                    content=strip_control_directives(final),
                    created_at=tick(0.1),
                ),
            ]
        )

    for event in events:
        event.agent_run_id = run.id
        s.add(
            AgentEventRecord(
                agent_session_id=agent.id,
                agent_run_id=run.id,
                payload=event.model_dump_json(),
                created_at=event.at,
            )
        )


async def _seed_compacted_topic(s: AsyncSession, collection_id: int) -> None:
    topic = Topic(
        title="Hosting options for the reporting stack",
        slug="hosting-options-review",
        description="Where the nightly reporting jobs should run next year.",
        collection_id=collection_id,
    )
    s.add(topic)
    await s.flush()
    call = {
        "id": "call_pricing",
        "type": "function",
        "function": {
            "name": "fetch__fetch",
            "arguments": '{"url": "https://example.com/pricing/batch"}',
        },
    }
    rows = [
        Message(
            role=MessageRole.USER,
            content=(
                "Compare running the nightly reporting jobs on managed batch versus "
                "our own Kubernetes cluster. Cost first, then operations."
            ),
            created_at=ago(hours=5),
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=json.dumps([call]),
            created_at=ago(hours=5),
        ),
        Message(
            role=MessageRole.TOOL,
            content=(
                "Batch pricing — pay per vCPU-hour, spot capacity at up to 80% off, "
                "no charge while idle. Low-priority nodes can be evicted."
            ),
            tool_calls=json.dumps(
                {
                    "tool_call_id": "call_pricing",
                    "name": "fetch__fetch",
                    "arguments": call["function"]["arguments"],
                }
            ),
            created_at=ago(hours=5),
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content=(
                "On cost, managed batch wins for a job that runs 2 hours a night: "
                "you pay for about 60 vCPU-hours a month instead of a cluster that "
                "idles 22 hours a day. Spot capacity cuts it further, as long as the "
                "jobs checkpoint so an eviction only loses the current step."
            ),
            prompt_tokens=6_450,
            completion_tokens=310,
            model="mock",
            created_at=ago(hours=5),
        ),
        Message(
            role=MessageRole.USER,
            content="And operationally? We have one person on call.",
            created_at=ago(hours=4),
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content=(
                "With one person on call, managed batch removes node upgrades, "
                "autoscaler tuning and cluster certificates from their list. What "
                "stays is the job definitions and alerting on failed runs."
            ),
            prompt_tokens=7_020,
            completion_tokens=240,
            model="mock",
            created_at=ago(hours=4),
        ),
        Message(
            role=MessageRole.SYSTEM,
            kind=MESSAGE_KIND_COMPACTION,
            content=(
                "## Goal and context\n"
                "Choose where the nightly reporting jobs (about 2 h a night) run next "
                "year: managed batch or the team's own Kubernetes cluster. One person "
                "is on call.\n\n"
                "## Key facts and decisions\n"
                "- Batch bills per vCPU-hour, nothing while idle; spot is up to 80% off "
                "but can be evicted.\n"
                "- About 60 vCPU-hours a month on batch versus a cluster idle 22 h a "
                "day.\n\n"
                "## Current state and next step\n"
                "Leaning towards managed batch with spot and checkpointing. Next: "
                "decide how failed runs are retried and alerted."
            ),
            prompt_tokens=5_200,
            completion_tokens=380,
            model="mock",
            created_at=ago(hours=3),
        ),
        Message(
            role=MessageRole.USER,
            content="How should a failed nightly run be retried?",
            created_at=ago(hours=2),
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content=(
                "Retry each step up to 3 times with backoff, resuming from its last "
                "checkpoint so a spot eviction doesn't restart the whole night. After "
                "the third failure, page the on-call person with the step and its log."
            ),
            prompt_tokens=1_960,
            completion_tokens=150,
            model="mock",
            created_at=ago(hours=2),
        ),
    ]
    for row in rows:
        row.topic_id = topic.id
        s.add(row)
        # One at a time so ids follow transcript order.
        await s.flush()

    # A chat that has filled most of the window, so the stats panel shows the
    # nudge to compact.
    chat = Chat(title="Quarterly capacity plan", slug="quarterly-capacity-plan")
    s.add(chat)
    await s.flush()
    for row in (
        Message(
            role=MessageRole.USER,
            content="Draft the Q3 capacity plan from the usage exports I pasted above.",
            created_at=ago(hours=1),
        ),
        Message(
            role=MessageRole.ASSISTANT,
            content=(
                "Here is a first cut: storage grows 14% a quarter and compute stays "
                "flat, so the plan adds two storage nodes in July and holds compute."
            ),
            prompt_tokens=6_930,
            completion_tokens=420,
            model="mock",
            created_at=ago(hours=1),
        ),
    ):
        row.chat_id = chat.id
        s.add(row)
        await s.flush()


# A long chat for the transcript timeline and rewind shots: enough turns that the
# rail shows a run of dashes and the transcript scrolls well past one screen.
_TIMELINE_TURNS = [
    (
        "I want to automate watering for a 60 m² vegetable garden. Where do I start?",
        "Start by zoning: group plants with similar water needs. For 60 m² that is "
        "likely three zones — raised beds, berries and a lawn strip. Then measure the "
        "tap's flow rate with a bucket and a stopwatch.",
    ),
    (
        "Flow is about 14 L/min at the outdoor tap.",
        "Enough for one drip zone at a time, but not drip and sprinklers together. "
        "Plan the zones to run one after another.",
    ),
    (
        "Drip or soaker hose for the raised beds?",
        "Drip line with inline emitters every 30 cm. Soaker hoses are cheaper but water "
        "unevenly over long runs and clog with hard water.",
    ),
    (
        "What controller should I buy?",
        "A 4-zone controller is plenty. For weather skips, pick one with a rain-sensor "
        "input or a Wi-Fi model with a local API.",
    ),
    (
        "Is Wi-Fi worth it?",
        "Mostly for remote rain delays and run logs. Without Wi-Fi in the garden, a rain "
        "sensor gets you most of the benefit.",
    ),
    (
        "Let's go with Wi-Fi. How do I protect the valves in winter?",
        "Fit a drain valve at the lowest point and blow the lines out before the first "
        "frost. Keep the controller indoors or in an insulated box.",
    ),
    (
        "Draft a shopping list for zone 1, the beds.",
        '- 1 solenoid valve, 3/4"\n- 25 m of 16 mm drip line, 30 cm spacing\n'
        "- Pressure reducer (1.5 bar) and a 120-mesh filter\n"
        "- End caps, tees and 30 stakes\n- Backflow preventer",
    ),
    (
        "And zone 2, the berries?",
        "Point-source emitters (4 L/h) on a 16 mm header, two per bush, under a mulch "
        "layer — berries don't like wet leaves.",
    ),
    (
        "What about the lawn strip?",
        "Two pop-up rotors on their own valve, early morning, 20 minutes twice a week in summer.",
    ),
    (
        "Schedule for July?",
        "Beds daily for 25 min at 06:00, berries every other day for 40 min, lawn on "
        "Tuesday and Saturday for 20 min. Skip any run after more than 5 mm of rain.",
    ),
    (
        "I travel in August, adjust for that.",
        "Raise the beds to 30 min, add a mid-week deep run for the berries and turn on "
        "valve-fault notifications.",
    ),
    (
        "Total budget estimate?",
        "Roughly €330: controller €120, valves €75, drip line and fittings €90, rotors "
        "€40, the rest in small parts.",
    ),
    (
        "Summarise everything in five bullets.",
        "- Three zones: beds on drip, berries on emitters, lawn on rotors\n"
        "- Wi-Fi 4-zone controller with weather skip\n"
        "- July schedule plus an August travel profile\n"
        "- Drain valve and blow-out before frost\n- Budget about €330",
    ),
]


async def _seed_timeline_chat(s: AsyncSession) -> None:
    chat = Chat(title="Garden irrigation plan", slug="garden-irrigation-plan")
    s.add(chat)
    await s.flush()
    for i, (prompt, answer) in enumerate(_TIMELINE_TURNS):
        hours = 30 - i * 2
        for row in (
            Message(role=MessageRole.USER, content=prompt, created_at=ago(hours=hours)),
            Message(
                role=MessageRole.ASSISTANT,
                content=answer,
                prompt_tokens=900 + 140 * i,
                completion_tokens=120,
                model="mock",
                created_at=ago(hours=hours - 0.1),
            ),
        ):
            row.chat_id = chat.id
            s.add(row)
            await s.flush()


_BREAKDOWN_TURNS: list[tuple[str, str, int]] = [
    (
        "We need a capacity plan for the reporting stack next year. Start from the "
        "current peak of 180 concurrent jobs and a 35% yearly growth rate.",
        "At 35% growth the peak reaches roughly **243 concurrent jobs** by the end of "
        "next year. Planning for 20% headroom on top of that gives **~290 slots**.\n\n"
        "- Today: 180 slots (peak)\n- Year end: 243 slots\n- With headroom: 290 slots",
        4_700,
    ),
    (
        "Now compare running those 290 slots on managed batch versus our own cluster, "
        "cost first and then operational load.",
        "Managed batch is cheaper below ~200 slots and the cluster wins above that, "
        "provided one engineer owns upgrades.\n\n"
        "| Option | Monthly cost | Ops load |\n| --- | --- | --- |\n"
        "| Managed batch | $18.4k | Low |\n| Own cluster | $14.1k | Medium |",
        5_600,
    ),
]


async def _seed_breakdown_chat(s: AsyncSession) -> None:
    chat = Chat(title="Reporting stack capacity plan", slug="reporting-capacity-plan")
    s.add(chat)
    await s.flush()
    for i, (prompt, answer, prompt_tokens) in enumerate(_BREAKDOWN_TURNS):
        hours = 3 - i
        for row in (
            Message(role=MessageRole.USER, content=prompt, created_at=ago(hours=hours)),
            Message(
                role=MessageRole.ASSISTANT,
                content=answer,
                prompt_tokens=prompt_tokens,
                completion_tokens=420,
                model="mock",
                created_at=ago(hours=hours - 0.1),
            ),
        ):
            row.chat_id = chat.id
            s.add(row)
            await s.flush()


_EMAIL_PROMPT = "Draft a short email telling the vendor we need the renewal quote by Friday."
_EMAIL_ORIGINAL = (
    "**Subject:** Renewal quote needed by Friday\n\n"
    "Hi Dana,\n\n"
    "I hope you're doing well. We're finalising next year's budget and need the "
    "renewal quote for our support contract **by Friday**.\n\n"
    "Could you include:\n\n"
    "- the price for 50 seats,\n"
    "- any multi-year discount.\n\n"
    "Thanks,\nAlex"
)
# The user's in-place edit: a later deadline and one more line item.
_EMAIL_EDITED = (
    "**Subject:** Renewal quote needed by Monday\n\n"
    "Hi Dana,\n\n"
    "We're finalising next year's budget and need the renewal quote for our "
    "support contract **by Monday noon**.\n\n"
    "Could you include:\n\n"
    "- the price for 50 seats,\n"
    "- any multi-year discount,\n"
    "- the premium SLA option.\n\n"
    "Thanks,\nAlex"
)


async def _seed_edited_reply_chat(s: AsyncSession) -> None:
    """A chat whose drafted email the user edited, for the reply-edit shot."""
    chat = Chat(title="Vendor renewal email", slug="vendor-renewal-email")
    s.add(chat)
    await s.flush()
    s.add(
        Message(
            chat_id=chat.id, role=MessageRole.USER, content=_EMAIL_PROMPT, created_at=ago(hours=3)
        )
    )
    s.add(
        Message(
            chat_id=chat.id,
            role=MessageRole.ASSISTANT,
            content=_EMAIL_EDITED,
            original_content=_EMAIL_ORIGINAL,
            edited_at=ago(hours=2.5),
            prompt_tokens=620,
            completion_tokens=110,
            model="mock",
            created_at=ago(hours=2.9),
        )
    )
    await s.flush()


_STEP_PLAN_ASK = (
    "Hi team,\n\nBefore we renew we need answers on five points: (1) the p95 latency "
    "regression on search, (2) a data-residency statement for the EU region, (3) the "
    "price impact of moving to the reserved tier, (4) the SSO migration timeline, and "
    "(5) who our escalation contact is during the cut-over.\n\nThanks, Morgan"
)

# (title, instruction, status, artifact, parent index in this list)
_STEP_PLAN_STEPS: list[tuple[str, str, str, str, int | None]] = [
    (
        "Explain the search latency regression",
        "Say what changed, how bad it is and when it is fixed.",
        "validated",
        "p95 doubled after the 2026.7 indexing change: the new analyzer re-tokenises "
        "every query. A fix is in review and ships in 2026.8; until then, enabling the "
        "query cache brings p95 back to its previous level.",
        None,
    ),
    (
        "Confirm EU data residency",
        "State where customer data is stored and processed.",
        "to_validate",
        "All customer data for EU tenants stays in `westeurope` and `northeurope`; "
        "backups are replicated between the two. Support access is logged and limited "
        "to EU-based staff.",
        None,
    ),
    (
        "Price the reserved tier",
        "Compare the current plan with the reserved tier over 12 months.",
        "in_progress",
        "",
        None,
    ),
    (
        "Plan the SSO migration",
        "Give the customer a realistic timeline.",
        "open",
        "",
        None,
    ),
    (
        "Name the cut-over escalation contact",
        "Who they call, and when.",
        "open",
        "",
        None,
    ),
    (
        "Inventory the identity providers in use",
        "List the providers and which tenants use each.",
        "validated",
        "Two providers: Entra ID (14 tenants) and a legacy SAML IdP (3 tenants).",
        3,
    ),
    (
        "Schedule the SAML cut-over",
        "Pick a window that avoids the release freeze.",
        "open",
        "",
        3,
    ),
]


async def _seed_step_prompt_traces(s: AsyncSession, collection_id: int) -> None:
    from precursor.backend.models.step_plan import StepPlanFinalVersion
    from precursor.backend.schemas.step_plan import StepPlanTraceData
    from precursor.backend.services.step_plan_llm import topic_note_content

    topic = Topic(
        title="Step by step prompt audit",
        slug="step-prompt-audit",
        collection_id=collection_id,
    )
    s.add(topic)
    await s.flush()
    long_prompt = (
        "Prepare a small release-readiness plan using only this synthetic example.\n\n"
        "1. Summarise the change: a demo search endpoint now returns results in pages.\n"
        "2. List the checks: empty results, the last page, and a repeated request.\n"
        "3. Draft a short rollout note with an owner and a rollback condition.\n"
        "4. Keep assumptions separate from confirmed facts.\n\n"
        "Use plain language. Do not invent dates, customer names, or production metrics. "
        "For each step, state the expected deliverable and how a reviewer can check it. "
        "Finish with a concise go/no-go checklist."
    )
    s.add(Message(topic_id=topic.id, role=MessageRole.USER, content=long_prompt))
    for title, prompt, source in (
        ("Count from 1 to 3", "Count from 1 to 3, with one number per step.", "submitted"),
        ("Prepare the demo release", long_prompt, "topic_message"),
    ):
        plan = StepPlan(
            title=title,
            source_text=prompt,
            source_topic_id=topic.id,
            status="active" if source == "submitted" else "drafting",
        )
        s.add(plan)
        await s.flush()
        steps = (
            [("Write 1", "validated", "1"), ("Write 2", "validated", "2"), ("Write 3", "open", "")]
            if source == "submitted"
            else [
                ("Summarise the change", "proposed", ""),
                ("List the checks", "proposed", ""),
                ("Draft a rollout note", "proposed", ""),
            ]
        )
        for position, (step_title, status, artifact) in enumerate(steps):
            step = Step(
                plan_id=plan.id,
                position=position,
                title=step_title,
                instruction=step_title,
                status=status,
                artifact=artifact,
                artifact_version=1 if artifact else 0,
                created_by="model",
            )
            s.add(step)
            await s.flush()
            if artifact:
                s.add(
                    StepArtifactVersion(
                        step_id=step.id, version=1, content=artifact, author="model"
                    )
                )
        snapshot = StepPlanTraceData(plan_id=plan.id, title=title, prompt=prompt, source=source)
        s.add(
            Message(
                topic_id=topic.id,
                role=MessageRole.SYSTEM,
                kind="step_plan",
                content=snapshot.model_dump_json(),
            )
        )
        if source == "submitted":
            output = "# Counting from 1 to 3\n\n1, 2, 3"
            plan.final_output = output
            plan.final_version = 2
            plan.final_provisional = True
            note = Message(
                topic_id=topic.id,
                role=MessageRole.USER,
                content=topic_note_content(plan, output, version=2, provisional=True),
            )
            s.add(note)
            await s.flush()
            s.add_all(
                [
                    StepPlanFinalVersion(
                        plan_id=plan.id, version=1, content="1, 2, 3", author="user"
                    ),
                    StepPlanFinalVersion(
                        plan_id=plan.id,
                        version=2,
                        content=output,
                        author="user",
                        posted_at=NOW,
                        posted_message_id=note.id,
                    ),
                ]
            )
    legacy = StepPlan(title="An older demo plan", status="active", source_topic_id=topic.id)
    s.add(legacy)
    await s.flush()
    s.add(
        Step(
            plan_id=legacy.id,
            title="Review the older plan",
            instruction="Review the work already captured by this plan.",
            status="open",
        )
    )
    s.add(
        Message(
            topic_id=topic.id,
            role=MessageRole.SYSTEM,
            kind="step_plan",
            content=f"Started step by step: [{legacy.title}](/steps/{legacy.id})",
        )
    )


async def _seed_step_plan(s: AsyncSession, topic_id: int) -> None:
    """A plan mid-way: one step validated, one awaiting review, three to go."""
    plan = StepPlan(
        title="Answer the renewal questions",
        source_text=_STEP_PLAN_ASK,
        status="active",
        automation_mode="assisted",
        source_topic_id=topic_id,
        output_instructions="A short, friendly reply, one section per question.",
    )
    s.add(plan)
    await s.flush()
    ids: list[int] = []
    positions: dict[int | None, int] = {}
    for title, instruction, status, artifact, parent in _STEP_PLAN_STEPS:
        position = positions.get(parent, 0)
        positions[parent] = position + 1
        step = Step(
            plan_id=plan.id,
            parent_step_id=None if parent is None else ids[parent],
            position=position,
            title=title,
            instruction=instruction,
            status=status,
            artifact=artifact,
            artifact_version=1 if artifact else 0,
            created_by="model",
        )
        s.add(step)
        await s.flush()
        ids.append(step.id)
        if artifact:
            s.add(StepArtifactVersion(step_id=step.id, version=1, content=artifact, author="model"))
    await s.flush()

    # Scores are fixtures, tied to the current content so they read as fresh.
    from precursor.backend.schemas.step_plan import Assessment
    from precursor.backend.services import step_plans as step_svc

    steps = await step_svc.plan_steps(s, plan.id)
    by_title = {st.title: st for st in steps}
    for title, assessment in (
        (
            "Explain the search latency regression",
            Assessment(
                score=91,
                summary="Answers what changed, how bad it is and when it is fixed.",
                covered=["What changed", "Severity (p95 doubled)", "Fix date"],
                evidence=["Release notes for 2026.7"],
                gaps=[],
            ),
        ),
        (
            "Confirm EU data residency",
            Assessment(
                score=68,
                summary="Clear on storage; thin on processing and subprocessors.",
                covered=["Storage regions", "Backup replication"],
                evidence=["Support access policy"],
                assumptions=["Processing happens in the same regions as storage"],
                gaps=["Subprocessors are not named"],
            ),
        ),
    ):
        step = by_title[title]
        step.assessment_json = assessment.model_dump_json()
        step.assessed_sig = step_svc.step_signature(plan, step)
    plan.assessment_json = Assessment(
        score=54,
        summary="Two of five questions answered; the rest are still open.",
        covered=["Latency regression", "EU data residency"],
        evidence=["Steps 1 and 2"],
        assumptions=["The reserved tier is priced per seat"],
        gaps=["SSO timeline", "Escalation contact", "Reserved tier pricing"],
    ).model_dump_json()
    plan.assessed_sig = step_svc.plan_signature(plan, steps)
    await s.flush()


async def seed() -> None:
    await init_db()

    async with SessionLocal() as s:
        # Screenshots render archived fixtures, never a real Copilot session.
        await s.merge(AppSetting(key="agents_enabled", value="false"))
        await s.merge(AppSetting(key="llm_provider", value='"mock"'))
        await s.merge(AppSetting(key="llm_model", value='"mock"'))
        # Built-in servers only: they spawn locally, so the context breakdown
        # sees a real system-tools vs MCP-tools split without any network.
        await s.merge(
            AppSetting(
                key="mcp_enabled",
                value='{"precursor": true, "fetch": true, "drawio": true, "cmd-runner": true}',
            )
        )

        # ---------------- roles ----------------
        # The built-in `default` role is seeded by a migration; only add extras.
        s.add_all(
            [
                Role(
                    name="Reviewer",
                    system_prompt=(
                        "You review work critically but kindly. Lead with what is wrong "
                        "and why it matters, then say what you would do instead."
                    ),
                ),
                Role(
                    name="Technical writer",
                    system_prompt=(
                        "You write documentation. Prefer the shortest sentence that is "
                        "still precise, explain the why before the how, and never invent "
                        "an option that does not exist."
                    ),
                ),
            ]
        )

        # ---------------- collections ----------------
        platform = Collection(name="Platform", slug="platform")
        personal = Collection(name="Personal", slug="personal")
        s.add_all([platform, personal])
        await s.flush()

        # ---------------- topics ----------------
        t_release = Topic(
            title="Release 2026.8 — cut the notes",
            slug="release-2026-8",
            description="Everything that has to happen before the August build ships.",
            collection_id=platform.id,
            github_repo="acme/widget-platform",
            github_issue_number=482,
            pinned=True,
        )
        t_onboarding = Topic(
            title="Onboarding checklist for new hires",
            slug="onboarding-checklist",
            description="The list we hand someone on day one.",
            collection_id=platform.id,
        )
        t_perf = Topic(
            title="Search latency regression",
            slug="search-latency-regression",
            description="p95 doubled after the indexing change.",
            collection_id=platform.id,
            github_repo="acme/widget-platform",
            github_issue_number=511,
        )
        t_digest = Topic(
            title="Weekly engineering digest",
            slug="weekly-engineering-digest",
            description="Runs itself every Monday morning and posts the week's summary.",
            kind="scheduled",
            collection_id=platform.id,
        )
        t_reading = Topic(
            title="Reading list",
            slug="reading-list",
            description="Papers and posts worth a second pass.",
            collection_id=personal.id,
        )
        s.add_all([t_release, t_onboarding, t_perf, t_digest, t_reading])
        await s.flush()

        # A child topic, so the tree shows nesting.
        s.add(
            Topic(
                title="Migration notes",
                slug="release-2026-8-migration-notes",
                description="Breaking changes that need a callout in the notes.",
                parent_id=t_release.id,
                collection_id=platform.id,
            )
        )

        # ---------------- an edited topic summary awaiting review ----------------
        # The release topic carries a hand-edited brief plus a proposal, so the
        # screenshot shows the per-change review the panel is built around.
        s.add(
            TopicSummary(
                topic_id=t_release.id,
                visible=True,
                user_edited=True,
                model="gpt-4.1",
                generated_at=ago(days=1),
                content=(
                    "## Status\n"
                    "- Release branch cut; QA is running the regression pass.\n"
                    "- Migration notes still missing the storage callout.\n\n"
                    "## Actions\n"
                    "- [ ] Ask @dana for the signing certificate\n"
                    "- [ ] Write the storage migration callout\n"
                    "- [x] Tag rc2\n\n"
                    "## Key information\n"
                    "- Ship window closes Friday 18:00 CET\n"
                    "- Rollback is `widget-platform@2026.7.3`"
                ),
                pending_model="gpt-4.1",
                pending_generated_at=NOW,
                pending_content=(
                    "## Status\n"
                    "- Release branch cut; QA finished the regression pass with 2 "
                    "known issues.\n"
                    "- Migration notes still missing the storage callout.\n\n"
                    "## Actions\n"
                    "- [x] Ask @dana for the signing certificate\n"
                    "- [ ] Write the storage migration callout\n"
                    "- [x] Tag rc2\n\n"
                    "## Key information\n"
                    "- Ship window closes Friday 18:00 CET\n"
                    "- Rollback is `widget-platform@2026.7.3`"
                ),
            )
        )

        # ---------------- a scheduled topic ----------------
        # Two recurrence rules, so the screenshot shows a schedule that combines
        # cadences: the Monday morning digest plus a Friday wrap-up.
        digest_schedule = TopicSchedule(
            topic_id=t_digest.id,
            enabled=True,
            clear_context=True,
            prompt=(
                "Summarise what changed in the platform this week: merged pull "
                "requests, closed issues, and anything still blocked. Lead with the "
                "things a reader has to act on."
            ),
            next_run_at=NOW + timedelta(days=2, hours=3),
            last_run_at=ago(days=5),
            status="idle",
        )
        digest_schedule.set_recurrence_rules(
            [
                RecurrenceRule(
                    interval_seconds=604_800,
                    run_at_minute=9 * 60,
                    timezone="Europe/Paris",
                    days_of_week=1,  # Monday
                ),
                RecurrenceRule(
                    interval_seconds=604_800,
                    run_at_minute=17 * 60,
                    timezone="Europe/Paris",
                    days_of_week=1 << 4,  # Friday
                ),
            ]
        )
        s.add(digest_schedule)

        # ---------------- messages ----------------
        s.add_all(
            [
                Message(
                    topic_id=t_release.id,
                    role=MessageRole.USER,
                    content=(
                        "We branch for 2026.8 on Thursday. What still has to land, and "
                        "what should the release notes lead with?"
                    ),
                    created_at=ago(hours=3),
                ),
                Message(
                    topic_id=t_release.id,
                    role=MessageRole.ASSISTANT,
                    content=(
                        "Three things are still open on the milestone:\n\n"
                        "- **#488 — per-step tool scoping.** Merged behind a flag; the "
                        "flag still defaults off, so either flip it or leave it out of "
                        "the notes.\n"
                        "- **#502 — token meter on the run header.** In review, small.\n"
                        "- **#511 — search latency.** Not a blocker for the branch, but "
                        "it is the regression people will ask about.\n\n"
                        "For the notes, I would lead with tool scoping: it is the only "
                        "change that alters what a run costs, and the measured drop was "
                        "large enough that people will notice it on their bill."
                    ),
                    created_at=ago(hours=3),
                ),
                Message(
                    topic_id=t_digest.id,
                    role=MessageRole.USER,
                    content=(
                        "Summarise what changed in the platform this week: merged pull "
                        "requests, closed issues, and anything still blocked."
                    ),
                    created_at=ago(days=5),
                ),
                Message(
                    topic_id=t_digest.id,
                    role=MessageRole.ASSISTANT,
                    content=(
                        "**Week of 11 August**\n\n"
                        "- **Per-step tool scoping (#488)** — a workflow step can now name "
                        "the MCP servers it may use. Measured on the six-step briefing "
                        "run, this cut tool-turn tokens by roughly 95%.\n"
                        "- **Replay a single step (#497)** — re-run one step on the exact "
                        "input it first saw, without re-driving the pipeline around it.\n"
                        "- **Search latency (#511)** — still open. The cause is a "
                        "synonym-expansion pass that moved above the cache lookup; the "
                        "fix is not merged yet.\n\n"
                        "Nothing is blocked on a decision this week."
                    ),
                    created_at=ago(days=5),
                ),
                Message(
                    topic_id=t_perf.id,
                    role=MessageRole.USER,
                    content="p95 went from 180ms to 410ms after the indexing change. Where do I look first?",
                    created_at=ago(days=1, hours=2),
                ),
                Message(
                    topic_id=t_perf.id,
                    role=MessageRole.ASSISTANT,
                    content=(
                        "The shape of that jump — roughly 2.3x, flat across query types — "
                        "points at a per-query fixed cost rather than a worse plan. The "
                        "indexing change added a synonym-expansion pass that runs before "
                        "the cache lookup, so every query pays for it even on a hit.\n\n"
                        "Check `search/expand.py` first: if the expansion moved above the "
                        "cache check, moving it back below should recover most of it."
                    ),
                    # The collapsed "Thinking" area in the docs screenshot.
                    reasoning=(
                        "**Reading the numbers**\n\n"
                        "180ms to 410ms is about 2.3x, and the user says it is flat "
                        "across query types. A worse plan would hurt some queries far "
                        "more than others, so this reads like a cost every query pays.\n\n"
                        "**Matching it to the change**\n\n"
                        "The indexing change added a synonym-expansion pass. If it now "
                        "runs before the cache lookup, even cache hits pay for it — "
                        "that fits a uniform slowdown.\n\n"
                        "**Choosing where to look first**\n\n"
                        "Point at `search/expand.py` and the order of expansion versus "
                        "the cache check before suggesting any profiling."
                    ),
                    created_at=ago(days=1, hours=2),
                ),
            ]
        )

        # ---------------- a compacted topic ----------------
        # A long research thread summarised with /compact: the older turns stay
        # (dimmed) above the marker, one exchange follows it. Token counts are
        # sized against the mock model's 8k window so the stats bar reads true.
        await _seed_compacted_topic(s, platform.id)
        await _seed_timeline_chat(s)
        await _seed_breakdown_chat(s)
        await _seed_edited_reply_chat(s)
        await seed_side_chats(s, platform.id)  # side chats from a topic and its replies
        await seed_canvas_chat(s)
        await seed_sub_sessions(s)  # a parent chat and the chats it spawned
        await _seed_step_plan(s, t_release.id)
        await _seed_step_prompt_traces(s, platform.id)

        # ---------------- chats ----------------
        c_regex = Chat(title="Regex for semver tags", slug="regex-for-semver-tags")
        c_sql = Chat(title="Postgres index for a range query", slug="postgres-range-index")
        c_rewrite = Chat(
            title="Rewrite anything I paste",
            slug="rewrite-anything-i-paste",
            description="For every message I send: /rewrite",
            description_as_system_prompt=True,
        )
        s.add_all([c_regex, c_sql, c_rewrite])
        await s.flush()
        s.add_all(
            [
                Message(
                    chat_id=c_regex.id,
                    role=MessageRole.USER,
                    content="Regex that matches a semver tag like v2026.8.1 but not v2026.8",
                    created_at=ago(hours=6),
                ),
                Message(
                    chat_id=c_regex.id,
                    role=MessageRole.ASSISTANT,
                    content=(
                        "```\n^v\\d+\\.\\d+\\.\\d+$\n```\n\n"
                        "Anchoring both ends is what rejects `v2026.8` — without `$` the "
                        "two-part tag would match as a prefix."
                    ),
                    created_at=ago(hours=6),
                ),
            ]
        )

        # ---------------- memories ----------------
        s.add_all(
            [
                Memory(kind="preference", content="Prefer British spelling in anything published."),
                Memory(
                    kind="context",
                    content="The platform team owns acme/widget-platform; releases are CalVer.",
                ),
                Memory(
                    kind="preference",
                    content="Keep summaries under 150 words unless I ask for the long version.",
                ),
                Memory(
                    kind="fact",
                    content="Our staging environment is rebuilt nightly, so never treat its data as durable.",
                ),
            ]
        )

        # ---------------- skills (DB enablement mirrors the files) ----------------
        for name, (description, instructions) in DEMO_SKILLS.items():
            s.add(
                Skill(
                    name=name,
                    description=description,
                    instructions=instructions,
                    enabled=name != "triage",  # one disabled, so the toggle reads
                    migrated=True,
                )
            )

        # ---------------- the workflow (all four step kinds) ----------------
        # Reusable agents the pipeline's steps point at. A step showing "Agent
        # missing" is what you get without these, so they matter for the shot.
        a_survey = AgentSession(
            title="Surveyor",
            task_prompt=(
                "Survey a subject and report what you find as a compact, factual list. "
                "Prefer specifics (names, dates, identifiers) over prose."
            ),
            status="idle",
            model="gpt-5",
            total_input_tokens=96_400,
            total_output_tokens=12_800,
            last_activity_at=ago(days=1),
        )
        a_writer = AgentSession(
            title="Digest writer",
            task_prompt=(
                "Turn a list of findings into a short written digest. Lead with what "
                "changed for the reader, then the detail."
            ),
            status="idle",
            model="gpt-5",
            total_input_tokens=141_900,
            total_output_tokens=24_300,
            last_activity_at=ago(days=1),
        )
        a_editor = AgentSession(
            title="Editor",
            task_prompt=(
                "Check a draft against its source material. Vote PASS only when every "
                "claim traces to the source."
            ),
            status="idle",
            model="gpt-5-mini",
            total_input_tokens=63_100,
            total_output_tokens=3_200,
            last_activity_at=ago(days=1),
        )
        a_owner = AgentSession(
            title="Code owner finder",
            task_prompt="Given a failure, name the area of the codebase most likely responsible.",
            status="idle",
            model="gpt-5-mini",
            total_input_tokens=18_700,
            total_output_tokens=2_100,
            last_activity_at=ago(hours=5),
        )
        a_standalone = AgentSession(
            title="Release notes helper",
            task_prompt="Summarise the user-facing changes in a release.",
            status="completed",
            model="gpt-5-mini",
            result_summary="The release notes are ready, grouped by user impact.",
            last_activity_at=ago(hours=2),
        )
        # Private vessels behind the two inline steps — hidden from the roster.
        v_publish = AgentSession(
            title="Publish",
            task_prompt="Post the approved digest to the engineering topic.",
            inline=True,
            status="idle",
            model="gpt-5-mini",
        )
        v_classify = AgentSession(
            title="Classify",
            task_prompt="Restate the failure in one line and judge its severity.",
            inline=True,
            status="idle",
            model="gpt-5-mini",
        )
        v_reply = AgentSession(
            title="Draft the reply",
            task_prompt="Write a reply that acknowledges the report and states the next step.",
            inline=True,
            status="idle",
            model="gpt-5-mini",
        )
        s.add_all(
            [a_survey, a_writer, a_editor, a_owner, a_standalone, v_publish, v_classify, v_reply]
        )
        await s.flush()

        writer_run = AgentRun(
            agent_id=a_writer.id,
            status="idle",
            model=a_writer.model,
            started_at=ago(days=1, minutes=2),
            finished_at=ago(days=1),
            last_activity_at=ago(days=1),
        )
        s.add(writer_run)
        await s.flush()
        a_writer.current_run_id = writer_run.id

        for event in [
            AgentEvent(
                kind="user_message",
                text="Draft this week's engineering digest from the release survey.",
                at=ago(days=1, minutes=2),
            ),
            AgentEvent(
                kind="assistant_message",
                text=(
                    "## This week in the platform\n\n"
                    "- **Tool scoping:** each agent can now use a focused set of MCP servers.\n"
                    "- **Workflow replay:** revisit a step without advancing the pipeline.\n"
                    "- **Search performance:** the regression is diagnosed; a fix is still "
                    "in progress.\n\n"
                    "The draft is ready for review before publishing.\n\n"
                    "```suggest\nMake it shorter\nAdd a next-steps section\n```"
                ),
                at=ago(days=1),
            ),
            AgentEvent(
                kind="context_usage",
                data={
                    "current_tokens": 52_400,
                    "token_limit": 200_000,
                    "conversation_tokens": 31_200,
                    "system_tokens": 8_900,
                    "tool_definitions_tokens": 12_300,
                },
                at=ago(days=1),
            ),
            # The SDK sends a round's thinking right after its message; the
            # timeline shows it collapsed on that message.
            AgentEvent(
                kind="reasoning",
                text=(
                    "**Grouping by user impact**\n\n"
                    "The survey mixes shipped changes with open investigations. Readers "
                    "care about what changed for them, so lead with shipped work and "
                    "flag the search regression as still in progress.\n\n"
                    "**Keeping it short**\n\n"
                    "Three bullets cover it; anything longer belongs in the release notes."
                ),
                at=ago(days=1),
            ),
        ]:
            event.agent_run_id = writer_run.id
            s.add(
                AgentEventRecord(
                    agent_session_id=a_writer.id,
                    agent_run_id=writer_run.id,
                    payload=event.model_dump_json(),
                    created_at=event.at,
                )
            )

        await _seed_refined_agent(s)

        wf = Workflow(
            name="Weekly release digest",
            description=(
                "Survey what merged, draft the digest, have it checked, get a human "
                "sign-off, then publish it."
            ),
            icon="📰",
            color="indigo",
            status="idle",
            run_count=7,
            last_run_at=ago(days=1),
            finished_at=ago(days=1),
            max_loops=3,
            step_timeout_seconds=1800,
            schedule_enabled=True,
            interval_seconds=604_800,
            run_at_minute=8 * 60 + 30,
            timezone="Europe/Paris",
            days_of_week=1,
            next_run_at=NOW + timedelta(days=6),
            result_summary="Published the 2026.8 digest after one editorial loop-back.",
        )
        s.add(wf)
        await s.flush()

        steps = [
            WorkflowStep(
                workflow_id=wf.id,
                position=0,
                kind="task",
                agent_id=a_survey.id,
                name="Survey what merged",
                instructions=(
                    "List everything merged since {{state.last_digest_at | the beginning "
                    "of time}}. Facts only — number, title, author."
                ),
                on_error="retry",
                max_retries=2,
                context_mode="none",
            ),
            WorkflowStep(
                workflow_id=wf.id,
                position=1,
                kind="task",
                agent_id=a_writer.id,
                name="Draft the digest",
                instructions=(
                    "Turn {{step.0.output}} into a digest for "
                    "{{state.audience | a general technical audience}}. Lead with what "
                    "readers must act on."
                ),
                on_error="fail",
                context_mode="auto",
            ),
            WorkflowStep(
                workflow_id=wf.id,
                position=2,
                kind="gate",
                agent_id=a_editor.id,
                name="Check it is accurate",
                instructions=(
                    "Verify every claim traces to the survey. FAIL if anything is "
                    "asserted that the survey does not support."
                ),
                on_fail_position=1,
                context_mode="auto",
            ),
            WorkflowStep(
                workflow_id=wf.id,
                position=3,
                kind="approval",
                name="Sign off before publishing",
                instructions="Last read before this goes to the whole engineering list.",
                on_reject="rework",
            ),
            WorkflowStep(
                workflow_id=wf.id,
                position=4,
                kind="inline",
                agent_id=v_publish.id,
                name="Publish",
                instructions="Post the approved digest to the engineering topic.",
                on_error="continue",
                context_mode="auto",
            ),
        ]
        s.add_all(steps)

        # Pipeline state — the cursor plus an operator-tunable knob.
        s.add_all(
            [
                WorkflowState(
                    workflow_id=wf.id,
                    key="last_digest_at",
                    value="2026-08-11T08:30:00Z",
                ),
                WorkflowState(
                    workflow_id=wf.id,
                    key="audience",
                    value="platform engineers who did not follow the week's PRs",
                ),
                WorkflowState(
                    workflow_id=wf.id,
                    key="seen_pr_ids",
                    value='["488","492","497","502","508"]',
                ),
            ]
        )

        # A finished run whose gate looped back once, so the trace shows an
        # `attempt 2` badge next to a normal sequence.
        run = WorkflowRun(
            workflow_id=wf.id,
            run_number=7,
            status="completed",
            trigger="schedule",
            started_at=ago(days=1, minutes=14),
            finished_at=ago(days=1),
            result_summary="Published the 2026.8 digest after one editorial loop-back.",
            total_input_tokens=48_210,
            total_output_tokens=6_940,
        )
        s.add(run)
        await s.flush()

        trace = [
            (
                "Survey what merged",
                "task",
                1,
                "completed",
                "Run brief: none (scheduled).",
                "17 pull requests merged since 11 Aug: #488 per-step tool scoping, "
                "#492 run token meter, #497 replay a single step, #502 …",
                None,
                6_120,
                980,
            ),
            (
                "Draft the digest",
                "task",
                1,
                "completed",
                "Survey of 17 merged pull requests.",
                "**This week in the platform** — tool scoping lands, replay arrives, "
                "and search gets slower before it gets faster…",
                None,
                9_450,
                1_610,
            ),
            (
                "Check it is accurate",
                "gate",
                1,
                "completed",
                "The drafted digest plus the survey it came from.",
                None,
                "FAIL: the draft claims search latency was fixed; the survey only "
                "shows the diagnosis merged.",
                7_880,
                240,
            ),
            (
                "Draft the digest",
                "task",
                2,
                "completed",
                "Gate critique: the draft claims search latency was fixed…",
                "**This week in the platform** — tool scoping lands, replay arrives, "
                "and we found the cause of the search regression…",
                None,
                10_240,
                1_720,
            ),
            (
                "Check it is accurate",
                "gate",
                2,
                "completed",
                "The revised digest plus the survey it came from.",
                None,
                "PASS: every claim traces to the survey.",
                8_010,
                250,
            ),
            (
                "Sign off before publishing",
                "approval",
                1,
                "completed",
                "Last read before this goes to the whole engineering list.",
                "Approved — 'ship it, but call the search item a diagnosis not a fix'.",
                None,
                0,
                0,
            ),
            (
                "Publish",
                "inline",
                1,
                "completed",
                "The approved digest, plus the reviewer's note.",
                "Posted to the engineering digest topic.",
                None,
                6_510,
                2_140,
            ),
        ]
        base = ago(days=1, minutes=14)
        agent_for_label = {
            "Survey what merged": a_survey.id,
            "Draft the digest": a_writer.id,
            "Check it is accurate": a_editor.id,
            "Publish": v_publish.id,
        }
        for i, (label, kind, attempt, status, ctx, out, verdict, tin, tout) in enumerate(trace):
            s.add(
                WorkflowRunStep(
                    run_id=run.id,
                    position=[st.name for st in steps].index(label),
                    kind=kind,
                    label=label,
                    agent_id=agent_for_label.get(label),
                    attempt=attempt,
                    status=status,
                    input_context=ctx,
                    output_summary=out,
                    gate_verdict=verdict,
                    input_tokens=tin,
                    output_tokens=tout,
                    started_at=base + timedelta(minutes=2 * i),
                    finished_at=base + timedelta(minutes=2 * i + 1, seconds=40),
                )
            )

        # A second workflow so the gallery isn't a single card.
        wf2 = Workflow(
            name="Triage inbound bug reports",
            description="Classify a new report, find the likely owner, and draft the reply.",
            icon="🐞",
            color="rose",
            status="idle",
            run_count=23,
            last_run_at=ago(hours=5),
            max_loops=3,
        )
        s.add(wf2)
        await s.flush()
        s.add_all(
            [
                WorkflowStep(
                    workflow_id=wf2.id,
                    position=0,
                    kind="inline",
                    agent_id=v_classify.id,
                    name="Classify",
                    instructions="Restate the failure in one line and judge its severity.",
                ),
                WorkflowStep(
                    workflow_id=wf2.id,
                    position=1,
                    kind="task",
                    agent_id=a_owner.id,
                    name="Find the owner",
                    instructions="Name the area of the codebase most likely responsible.",
                ),
                WorkflowStep(
                    workflow_id=wf2.id,
                    position=2,
                    kind="inline",
                    agent_id=v_reply.id,
                    name="Draft the reply",
                    instructions="Write a reply that acknowledges the report and states the next step.",
                ),
            ]
        )

        meeting = MeetingSession(
            title="Weekly platform sync",
            slug="weekly-platform-sync",
            status="ended",
            language="en-US",
            started_at=ago(hours=2),
            ended_at=ago(hours=1),
            speaker_names_json='{"Guest-1":"Alex","Guest-2":"Sam"}',
            summary=(
                "## Summary\n"
                "The team reviewed the latency regression: retries amplify load when the "
                "gateway is slow. They agreed to bound retries and add jitter.\n\n"
                "## Attendees\n- Alex\n- Sam\n\n"
                "## Decisions\n- Cap the retries and add jitter to the backoff.\n\n"
                "## Action items\n"
                "- **Sam** — add a bounded-retry regression test.\n"
                "- **Sam** — update the release checklist."
            ),
        )
        s.add(meeting)
        await s.flush()
        for offset, speaker, text in [
            (0, "Guest-1", "Let's review the latency regression and agree on next steps."),
            (14000, "Guest-2", "The retries amplify load when the gateway is slow."),
            (41000, "Guest-1", "Let's cap the retries and add jitter to the backoff."),
            (55000, "Guest-2", "I'll add the regression test and update the release checklist."),
        ]:
            s.add(
                MeetingSegment(
                    session_id=meeting.id, speaker_label=speaker, text=text, offset_ms=offset
                )
            )
        s.add(
            MeetingInsight(
                session_id=meeting.id,
                kind="action_item",
                content="Sam: add a bounded-retry regression test and update the release checklist.",
            )
        )
        workspace_dir = Path(os.environ["PRECURSOR_DATA_DIR"]) / "workspaces" / "design-notes"
        workspace_dir.mkdir(parents=True, exist_ok=True)
        (workspace_dir / "README.md").write_text(
            "# Design notes\n\n"
            "Working notes for the platform, kept alongside the topics that drive decisions.\n\n"
            "## Release checklist\n\n"
            "- Review the latency regression.\n"
            "- Bound retries and add jitter.\n"
            "- Publish the engineering digest.\n",
            encoding="utf-8",
        )
        s.add(Workspace(name="Design notes", slug="design-notes", kind="local"))

        # The built-in "Definitions" workspace (created at startup once
        # Agents mode is on), with a workflow whose first step names an agent
        # file that doesn't exist: the Files editor marks it. And a summary
        # template of our own, next to the built-in ones in the Live picker.
        definitions_dir = Path(os.environ["PRECURSOR_DATA_DIR"]) / "workspaces" / "definitions"
        (definitions_dir / "agents").mkdir(parents=True, exist_ok=True)
        (definitions_dir / "workflows").mkdir(parents=True, exist_ok=True)
        (definitions_dir / "summaries").mkdir(parents=True, exist_ok=True)
        (definitions_dir / "summaries" / "customer-call.summary.yaml").write_text(
            "kind: summary\n"
            "id: customer-call\n"
            "name: Customer call notes\n"
            "description: What the customer needs, what each side committed to, and what's next.\n"
            "prompt: |\n"
            "  You are an account manager writing up a call with a customer. Write\n"
            "  markdown notes: context, needs & pain points, commitments (us / the\n"
            "  customer) and next steps. Never invent figures, dates or commitments.\n",
            encoding="utf-8",
        )
        (definitions_dir / "agents" / "digest-writer.agent.yaml").write_text(
            "kind: agent\n"
            "id: digest-writer\n"
            "title: Digest writer\n"
            "prompt: |\n"
            "  Turn the week's merged pull requests and incident notes into a short\n"
            "  engineering digest: highlights first, then risks, then thanks.\n"
            "autonomy:\n"
            "  enabled: true\n"
            "  max_steps: 6\n",
            encoding="utf-8",
        )
        (definitions_dir / "workflows" / "weekly-digest.workflow.yaml").write_text(
            "kind: workflow\n"
            "id: weekly-digest\n"
            "name: Weekly engineering digest\n"
            "description: Gather the week's changes, write the digest, and wait for an OK.\n"
            "steps:\n"
            "  - key: gather\n"
            "    agent: agents/change-collector.agent.yaml\n"
            "  - key: write\n"
            "    agent: agents/digest-writer.agent.yaml\n"
            "    context:\n"
            "      mode: selected\n"
            "      from: [gather]\n"
            "  - key: review\n"
            "    kind: approval\n"
            "    instructions: Read the digest before it goes out.\n"
            "    on_fail: write\n",
            encoding="utf-8",
        )
        s.add(Workspace(name="Definitions", slug="definitions", kind="local"))

        handbook_url = seed_handbook_repo(Path(os.environ["PRECURSOR_DATA_DIR"]))
        runbooks_url = seed_runbooks_repo(Path(os.environ["PRECURSOR_DATA_DIR"]))
        s.add(
            Workspace(
                name="Runbooks",
                slug="runbooks",
                kind="git",
                repo_url=runbooks_url,
                branch="main",
                cloned_at=ago(days=13),
                last_synced_at=ago(days=3),
            )
        )
        handbook = Workspace(
            name="Team handbook",
            slug="handbook",
            kind="git",
            repo_url=handbook_url,
            branch="main",
            cloned_at=ago(days=6),
            last_synced_at=ago(hours=3),
        )
        s.add(handbook)
        await s.flush()

        # Chats that attach handbook files: they fill the workspace's
        # "continue a discussion" list and show an Artifacts section.
        c_oncall = Chat(title="Tighten the on-call handoff", slug="tighten-the-on-call-handoff")
        c_release = Chat(title="Release notes wording", slug="release-notes-wording")
        s.add_all([c_oncall, c_release])
        await s.flush()
        s.add_all(
            [
                Message(
                    chat_id=c_oncall.id,
                    role=MessageRole.USER,
                    content="Make the on-call handoff steps shorter.",
                    created_at=ago(hours=2),
                ),
                Message(
                    chat_id=c_oncall.id,
                    role=MessageRole.ASSISTANT,
                    content="I trimmed the handoff to three steps in `on-call.md`.",
                    created_at=ago(hours=2),
                ),
                ConversationArtifact(
                    chat_id=c_oncall.id,
                    workspace_id=handbook.id,
                    path="on-call.md",
                    source="assistant",
                ),
                ConversationArtifact(
                    chat_id=c_oncall.id,
                    workspace_id=handbook.id,
                    path="incident-review.md",
                    source="manual",
                ),
                ConversationArtifact(
                    chat_id=c_release.id,
                    workspace_id=handbook.id,
                    path="releases.md",
                    source="opened",
                ),
            ]
        )

        await s.commit()

    print("Seeded the demo database.")


if __name__ == "__main__":
    if skills_dir := os.environ.get("PRECURSOR_SKILLS_DIR", ""):
        write_skill_files(Path(skills_dir))
    asyncio.run(seed())
