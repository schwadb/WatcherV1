"""Serve the two HTML pages with versioned links to their CSS/JS.

Phones hold on to old copies of /static/*.css and *.js. Adding ?v=<version> to those links in
the HTML (which is itself sent with no-cache) makes every update show up on the next load.
"""
from __future__ import annotations

import re
import zlib
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, Response

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
TV_PARTS = STATIC_DIR / "tv"
TV_OPEN = ('/* Watcher Dashboard front end. Polls /api/* and renders each panel. No build step, no frameworks.\n'
           ' * This file is put together by the server from the parts in static/tv/, in name order. */\n'
           '(function () {\n  "use strict";\n')
TV_CLOSE = "})();\n"
_tv_script: tuple[tuple, str] | None = None
_LINK = re.compile(r'(href|src)="(/static/[^"?]+\.(?:css|js))"')


def static_version() -> str:
    """Changes whenever any stylesheet or script changes (newest file time, in seconds)."""
    newest = 0
    for p in STATIC_DIR.rglob("*"):
        if p.suffix in (".css", ".js") and p.is_file():
            newest = max(newest, int(p.stat().st_mtime))
    return format(newest, "x")


def page_html(name: str) -> str:
    html = (STATIC_DIR / name).read_text(encoding="utf-8")
    v = static_version()
    return _LINK.sub(lambda m: f'{m.group(1)}="{m.group(2)}?v={v}"', html)


def page_response(name: str) -> HTMLResponse:
    return HTMLResponse(page_html(name), headers={"Cache-Control": "no-cache"})


def tv_script() -> str:
    """The TV page's script: the files in static/tv/ joined in name order, inside one wrapper.

    The parts share one scope, so splitting them changed nothing about how the page runs. Each part
    is announced by a comment line, so a line number in the browser's console can be traced back to
    its file. The result is kept until a part changes.
    """
    global _tv_script
    files = sorted(TV_PARTS.glob("*.js"))
    stamp = tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files)
    if _tv_script is None or _tv_script[0] != stamp:
        body = "".join(f"\n  // ======== static/tv/{f.name} ========\n{f.read_text(encoding='utf-8')}" for f in files)
        _tv_script = (stamp, TV_OPEN + body + TV_CLOSE)
    return _tv_script[1]


def tv_script_response(request: Request) -> Response:
    """Like any other static file: always re-checked by the browser, and not sent again if unchanged."""
    text = tv_script()
    tag = f'"{zlib.crc32(text.encode("utf-8")):08x}-{len(text):x}"'
    headers = {"Cache-Control": "no-cache", "ETag": tag}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(text, media_type="text/javascript", headers=headers)
