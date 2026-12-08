"""Authenticated dashboard controls for the active profile."""

import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictInt, StrictStr

# Hermes imports dashboard modules by filename. Load our own adjacent distribution module.
source = spec_from_file_location(
    "brain_local_memory_storage", Path(__file__).resolve().parents[1] / "storage.py"
)
storage = module_from_spec(source)
source.loader.exec_module(storage)
router = APIRouter()


class Decision(BaseModel):
    generation: StrictInt
    profile: StrictStr | None = None
    reviewed_route: StrictStr | None = None


def private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/status")
def status():
    return private({**storage.status(), "profile": storage.import_profile_key()})


@router.post("/control/{action}")
def change(action: str, decision: Decision):
    try:
        profile = storage.import_profile_key()
        if (decision.profile is not None or action in {"approve", "approve_conversation"}) and decision.profile != profile:
            raise ValueError("The profile changed. Review its current state.")
        state = storage.change(action, decision.generation, reviewed_route=decision.reviewed_route)
        return private({**state, "profile": profile})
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
