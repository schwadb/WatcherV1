"""Management API: everything the settings page (static/manage.html, on a phone or on the TV) talks to.

Changing anything needs the PIN when DASHBOARD_PIN is set in .env. The routes are split by subject:

    common.py    who may do what, where the saved lists are, names shared by the other files
    signin.py    the pages themselves and signing in with the PIN
    photos.py    list, upload and delete photos
    family.py    to-do list, notes, events, chores, messages, packages
    settings.py  read, check and save the settings and keys (config.yaml and .env)
    addons.py    ChronAlert, the globe, remote access
    lookups.py   search boxes and pick-lists: stocks, markets, news channels, scores, teams
    system.py    status, restart, update, reboot, screen on and off
    music.py     Spotify sign-in, music controls, the player program, sound output

Backups, the self-checks, the cameras and the shared album have their own files beside this folder
(app/backup.py, app/health.py, app/cameras.py, app/sources/album.py).
"""
from __future__ import annotations

from fastapi import APIRouter

from . import addons, family, lookups, music, photos, settings, signin, system
from .common import HEIC_SUPPORTED, SECRET_KEYS, STATIC_DIR, require_pin  # noqa: F401  (used by the rest of the app)
from .settings import (  # noqa: F401
    _CONFIG_LOCK, clear_secret, editable_config, keep_private, save_secret, secret_problem, validate_config, write_config,
)
from .system import _git_head, update_plan  # noqa: F401

router = APIRouter()
# The order matters where two addresses could both match, so it is the order the routes were written in.
for _part in (signin, photos, family, settings, addons, lookups, system, music):
    router.include_router(_part.router)
