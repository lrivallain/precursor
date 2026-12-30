"""The settings routes both of a satellite's surfaces answer, for an actor.

The area (``actor="area"``) and the gateway's UI on this machine
(``actor="ui"``) share these; only the area adds approving a proposal.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.asgi_util import read_json, send_json
from precursor.backend.services.satellite_node.settings_service import (
    Actor,
    Conflict,
    NoApproval,
    Outcome,
    SatelliteSettings,
    SaveFailed,
)

ConfirmUrl = Callable[[str], str | None]


async def handle(
    service: SatelliteSettings,
    route: str,
    method: str,
    receive: Any,
    send: Any,
    actor: Actor,
    confirm_url: ConfirmUrl = lambda _id: None,
) -> bool:
    """Answer ``route`` if it is one of these; whether it was.

    A proposal answers ``202`` with its id and where to approve it.
    """

    def _answer(outcome: Outcome) -> tuple[int, dict[str, Any]]:
        if outcome.proposal is None:
            return 200, outcome.state
        proposal_id = outcome.proposal.id
        return 202, {
            "proposal": proposal_id,
            "confirm_url": confirm_url(proposal_id),
            **outcome.state,
        }

    try:
        if route == "/state" and method == "GET":
            await send_json(send, 200, service.state())
        elif route == "/check-path" and method == "POST":
            raw = await read_json(receive)
            path = raw.get("path") if isinstance(raw, dict) else None
            await send_json(send, 200, {"problem": policy.check_folder(str(path or ""))})
        elif route == "/policy" and method == "PUT":
            body = await read_json(receive)
            if not isinstance(body, dict) or "policy" not in body:
                raise ValueError("Send the policy and the version it was read at.")
            await send_json(
                send, *_answer(await service.save(body["policy"], body.get("version"), actor))
            )
        elif route == "/pause" and method == "POST":
            await send_json(send, *_answer(await service.pause()))
        elif route == "/resume" and method == "POST":
            await send_json(send, *_answer(await service.resume(actor)))
        elif route.startswith("/proposals/") and route.endswith("/status") and method == "GET":
            proposal_id = route[len("/proposals/") : -len("/status")]
            await send_json(send, 200, {"status": service.status(proposal_id)})
        else:
            return False
    except (Conflict, NoApproval) as exc:
        await send_json(send, 409, {"detail": str(exc)})
    except SaveFailed as exc:
        await send_json(send, 500, {"detail": str(exc)})
    except policy.PolicyError as exc:
        await send_json(send, 422, {"detail": str(exc)})
    except ValueError as exc:
        await send_json(send, 400, {"detail": str(exc) or "Invalid JSON."})
    return True
