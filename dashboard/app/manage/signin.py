"""The pages themselves and signing in with the PIN."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .. import auth
from ..pages import page_response

from .common import _locked, _settings

log = logging.getLogger("dashboard")
router = APIRouter()

# ---------------------------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------------------------
@router.get("/manage")
async def manage_page():
    return page_response("manage.html")


@router.get("/upload")
async def upload_redirect():
    return RedirectResponse("/manage#photos", status_code=307)


@router.get("/lists")
async def lists_redirect():
    return RedirectResponse("/manage#todo", status_code=307)


@router.get("/api/session")
async def api_session(request: Request):
    """For the settings page: is a PIN set, is this browser signed in, and did it come from outside the house."""
    pin = _settings(request).pin
    return {"pin_set": bool(pin), "signed_in": bool(pin) and request.app.state.auth.signed_in(request), "remote": auth.is_remote(request.headers)}


@router.post("/api/pin")
async def api_pin(request: Request):
    """Sign in. The browser gets a random sign-in token, never the PIN itself."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    pin = _settings(request).pin
    if not pin:
        return {"ok": True}
    gate: auth.Auth = request.app.state.auth
    ok, wait = gate.try_pin(request, str(body.get("pin", "") if isinstance(body, dict) else "").strip(), pin)
    if not ok:
        raise _locked(wait) if wait > 0 else HTTPException(401, "wrong PIN")
    resp = JSONResponse({"ok": True})
    gate.give_cookie(resp, request)
    return resp
