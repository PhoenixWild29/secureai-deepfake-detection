"""Offload blocking work from the Socket.IO / gunicorn async hub.

Used by api.py as _run_blocking / _spawn_blocking. Gunicorn 26+ dropped the
eventlet worker; production runs gevent. eventlet.tpool and gevent's hub
threadpool both schedule real OS threads so CPU/IO does not freeze health
checks or Socket.IO pings.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Callable


def socketio_async_mode() -> str:
    return os.getenv("SOCKETIO_ASYNC_MODE", "gevent").lower()


def run_blocking(fn: Callable[..., Any], *args: Any) -> Any:
    """Run fn(*args) on a real OS thread when using eventlet/gevent async mode."""
    mode = socketio_async_mode()
    if mode == "eventlet":
        from eventlet import tpool  # type: ignore

        return tpool.execute(fn, *args)
    if mode == "gevent":
        import gevent  # type: ignore

        return gevent.get_hub().threadpool.apply(fn, args)
    return fn(*args)


def spawn_blocking(fn: Callable[..., Any], *args: Any, daemon: bool = True) -> Any:
    """Start fn(*args) on a real OS thread; return immediately (fire-and-forget)."""
    mode = socketio_async_mode()
    if mode == "eventlet":
        import eventlet  # type: ignore
        from eventlet import tpool  # type: ignore

        # Greenthread waits on tpool so the work itself uses a real OS thread.
        return eventlet.spawn(tpool.execute, fn, *args)
    if mode == "gevent":
        import gevent  # type: ignore

        return gevent.get_hub().threadpool.spawn(fn, *args)
    thread = threading.Thread(target=fn, args=args, daemon=daemon)
    thread.start()
    return thread
