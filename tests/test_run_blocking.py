"""Unit tests for Socket.IO hub offload helpers (gevent / eventlet / sync)."""

from __future__ import annotations

import threading
from unittest import mock

import pytest

from run_blocking import run_blocking, spawn_blocking, socketio_async_mode


def _add(a, b):
    return a + b


def test_socketio_async_mode_defaults_to_gevent(monkeypatch):
    monkeypatch.delenv("SOCKETIO_ASYNC_MODE", raising=False)
    assert socketio_async_mode() == "gevent"


def test_run_blocking_direct_mode(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "threading")
    assert run_blocking(_add, 2, 3) == 5


def test_run_blocking_gevent_uses_threadpool(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "gevent")
    gevent = pytest.importorskip("gevent")

    applied = {}

    class FakePool:
        def apply(self, fn, args):
            applied["fn"] = fn
            applied["args"] = args
            return fn(*args)

    class FakeHub:
        threadpool = FakePool()

    monkeypatch.setattr(gevent, "get_hub", lambda: FakeHub())
    assert run_blocking(_add, 4, 5) == 9
    assert applied["fn"] is _add
    assert applied["args"] == (4, 5)


def test_run_blocking_eventlet_uses_tpool(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "eventlet")
    fake_tpool = mock.Mock()
    fake_tpool.execute.side_effect = lambda fn, *args: fn(*args)

    import builtins

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "eventlet" or (name == "eventlet.tpool"):
            if name == "eventlet.tpool" or (name == "eventlet" and fromlist and "tpool" in fromlist):
                return fake_tpool if name == "eventlet.tpool" else mock.Mock(tpool=fake_tpool)
            return mock.Mock(tpool=fake_tpool)
        return real_import(name, globals, locals, fromlist, level)

    with mock.patch("builtins.__import__", side_effect=fake_import):
        # Prefer patching the exact import used inside run_blocking
        with mock.patch.dict("sys.modules", {"eventlet": mock.Mock(tpool=fake_tpool), "eventlet.tpool": fake_tpool}):
            result = run_blocking(_add, 1, 6)
    assert result == 7
    fake_tpool.execute.assert_called_once_with(_add, 1, 6)


def test_spawn_blocking_direct_mode_starts_thread(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "threading")
    done = threading.Event()
    seen = {}

    def work(value):
        seen["value"] = value
        done.set()

    handle = spawn_blocking(work, 42)
    assert isinstance(handle, threading.Thread)
    assert done.wait(2.0)
    assert seen["value"] == 42
