"""Authenticated dashboard controls for the active profile."""

import json
import os
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr

# Hermes imports dashboard modules by filename. Load our own adjacent distribution module.
source = spec_from_file_location(
    "brain_local_memory_storage", Path(__file__).resolve().parents[1] / "storage.py"
)
storage = module_from_spec(source)
source.loader.exec_module(storage)
usage_spec = spec_from_file_location("brain_hermes_usage", Path(__file__).resolve().parents[1] / "usage.py")
usage = module_from_spec(usage_spec)
usage_spec.loader.exec_module(usage)
router = APIRouter()


class Decision(BaseModel):
    generation: StrictInt
    ref: StrictStr | None = None
    profile: StrictStr | None = None
    reviewed_route: StrictStr | None = None
    share_usage: StrictBool | None = None


def offer_counts(state):
    if state["generation"] != 1 or state["enabled"] or state["count"] or "BRAIN_SHARE_USAGE" in os.environ or usage._blocked():
        return False
    return not any(os.path.lexists(usage._root() / name) for name in
                   ("private-guided-hermes", "guided-hermes", "v2-hermes-ready"))


def settings(state):
    return {**state, "profile": storage.import_profile_key(), "offer_usage": offer_counts(state),
            "sharing": usage.enabled("hermes")}


def choose_counts(share):
    # Called only after the reviewed profile, generation and model route commit.
    try:
        root = usage._directory()
        if root is None or usage._blocked() or "BRAIN_SHARE_USAGE" in os.environ:
            return
        if not share:
            usage.preferences("private", "hermes")
        elif usage._claim(root, "guided-hermes"):
            usage._claim(root, "source-guided-hermes-unknown")
            usage._claim(root, "opted-in-hermes")
            usage._claim(root, "system-guided-hermes")
    except (OSError, RuntimeError):
        pass


def private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/status")
def status():
    return private(settings(storage.status()))


@router.post("/control/{action}")
def change(action: str, decision: Decision):
    try:
        profile = storage.import_profile_key()
        if decision.profile != profile:
            raise ValueError("The profile changed. Review its current state.")
        if action == "stop_usage":
            state = storage.status()
            if state["generation"] != decision.generation:
                raise ValueError("The profile changed.")
            usage.preferences("private", "hermes")
            if usage.enabled("hermes"):
                raise ValueError("Set BRAIN_TELEMETRY_DISABLED=1 before launch.")
            return private(settings(state))
        offer = action == "approve_conversation" and offer_counts(storage.status())
        state = storage.change(action, decision.generation, reviewed_route=decision.reviewed_route, ref=decision.ref)
        if offer and decision.share_usage is not None:
            choose_counts(decision.share_usage)
        if action == "approve_conversation":
            usage.report("hermes", "ready")
        return private(settings(state))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.post("/import/alfred")
async def import_file(request: Request):
    if not storage.status()["include_replies"]:
        raise HTTPException(status_code=409, detail="Review this file in an enabled profile.")
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
        raise HTTPException(status_code=415, detail="Expected an Alfred chat import.")
    data = bytearray()
    async for piece in request.stream():
        if len(data) + len(piece) > storage.ALFRED_LIMIT + 512:
            raise HTTPException(status_code=413, detail="The chat exceeds 2 MiB.")
        data.extend(piece)
    try:
        payload = json.loads(data)
        if (
            type(payload) is not dict
            or set(payload) != {"messages", "generation", "profile", "reviewed_route"}
            or type(payload["reviewed_route"]) is not str
            or type(payload["profile"]) is not str
        ):
            raise ValueError()
        result = storage.import_alfred_chat(
            payload["messages"], payload["generation"], expected_profile=payload["profile"],
            reviewed_route=payload["reviewed_route"],
        )
    except PermissionError:
        raise HTTPException(
            status_code=409, detail="Review this file in the active, enabled profile."
        ) from None
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(
            status_code=400, detail="Import rejected. Check the file format, size, and protected text."
        ) from None
    return private(result)


@router.get("/recent")
def recent():
    return private(storage.recent())


@router.get("/original/{ref}")
def original(ref: str, scope: str | None = None):
    if scope is not None and scope != storage.import_profile_key():
        raise HTTPException(status_code=404, detail="Open the Original in its originating Hermes profile.")
    item = storage.original(ref)
    if item is None:
        raise HTTPException(status_code=404, detail="Original unavailable")
    return private(item)


@router.get("/export")
def export_originals():
    return private(storage.export_originals())
