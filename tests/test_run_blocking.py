"""Unit tests for Socket.IO hub offload helpers (gevent / eventlet / sync)."""

from __future__ import annotations

import threading
from unittest import mock

import pytest

import run_blocking
from run_blocking import configure_gevent_threadpool
from run_blocking import run_blocking as run_blocking_fn
from run_blocking import socketio_async_mode, spawn_blocking


def _add(a, b):
    return a + b


@pytest.fixture(autouse=True)
def _reset_gevent_pool_flag():
    run_blocking._GEVENT_POOL_CONFIGURED = False
    yield
    run_blocking._GEVENT_POOL_CONFIGURED = False


def test_socketio_async_mode_defaults_to_gevent(monkeypatch):
    monkeypatch.delenv("SOCKETIO_ASYNC_MODE", raising=False)
    assert socketio_async_mode() == "gevent"


def test_run_blocking_direct_mode(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "threading")
    assert run_blocking_fn(_add, 2, 3) == 5


def test_configure_gevent_threadpool_default_size(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "gevent")
    monkeypatch.delenv("GEVENT_THREADPOOL_SIZE", raising=False)
    gevent = pytest.importorskip("gevent")

    class FakePool:
        def __init__(self):
            self.maxsize = 10

    pool = FakePool()

    class FakeHub:
        threadpool = pool

    monkeypatch.setattr(gevent, "get_hub", lambda: FakeHub())
    assert configure_gevent_threadpool() == 20
    assert pool.maxsize == 20
    # Second call is a no-op for mutation but still reports size.
    pool.maxsize = 99
    assert configure_gevent_threadpool() == 20
    assert pool.maxsize == 99


def test_configure_gevent_threadpool_env_override(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "gevent")
    monkeypatch.setenv("GEVENT_THREADPOOL_SIZE", "32")
    gevent = pytest.importorskip("gevent")

    class FakePool:
        def __init__(self):
            self.maxsize = 10

    pool = FakePool()

    class FakeHub:
        threadpool = pool

    monkeypatch.setattr(gevent, "get_hub", lambda: FakeHub())
    assert configure_gevent_threadpool() == 32
    assert pool.maxsize == 32


def test_run_blocking_gevent_uses_threadpool(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "gevent")
    gevent = pytest.importorskip("gevent")

    applied = {}

    class FakePool:
        def __init__(self):
            self.maxsize = 10

        def apply(self, fn, args):
            applied["fn"] = fn
            applied["args"] = args
            return fn(*args)

    pool = FakePool()

    class FakeHub:
        threadpool = pool

    monkeypatch.setattr(gevent, "get_hub", lambda: FakeHub())
    assert run_blocking_fn(_add, 4, 5) == 9
    assert applied["fn"] is _add
    assert applied["args"] == (4, 5)
    assert pool.maxsize == 20


def test_run_blocking_eventlet_uses_tpool(monkeypatch):
    monkeypatch.setenv("SOCKETIO_ASYNC_MODE", "eventlet")
    fake_tpool = mock.Mock()
    fake_tpool.execute.side_effect = lambda fn, *args: fn(*args)

    with mock.patch.dict(
        "sys.modules",
        {"eventlet": mock.Mock(tpool=fake_tpool), "eventlet.tpool": fake_tpool},
    ):
        result = run_blocking_fn(_add, 1, 6)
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
