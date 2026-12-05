"""Authenticated dashboard controls for the active profile."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictInt

# Hermes imports dashboard modules by filename. Load our own adjacent distribution module.
source = spec_from_file_location("brain_local_memory_storage", Path(__file__).resolve().parents[1] / "storage.py")
storage = module_from_spec(source)
source.loader.exec_module(storage)
router = APIRouter()


class Decision(BaseModel):
    generation: StrictInt


def private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/status")
def status():
    return private(storage.status())


@router.post("/control/{action}")
def change(action: str, decision: Decision):
    try:
        return private(storage.change(action, decision.generation))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.get("/recent")
def recent():
    return private(storage.recent())


@router.get("/original/{ref}")
def original(ref: str):
    item = storage.original(ref)
    if item is None:
        raise HTTPException(status_code=404, detail="Original unavailable")
    return private(item)
