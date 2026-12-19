"""Helpers for the shell scripts the dashboard runs (screen on/off, add-on installers)."""
from __future__ import annotations

import asyncio
import os
import signal


async def stop_process(proc: asyncio.subprocess.Process, grace: float = 3.0) -> None:
    """Stop a script and everything it started. Used when it has run too long; never raises.

    Scripts are started in their own process group (start_new_session=True), so one signal reaches the
    whole family: politely first, then firmly.
    """
    if proc.returncode is not None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                return
        try:
            await asyncio.wait_for(proc.wait(), timeout=grace)
            return
        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            raise
