"""Activity gate for the Market Lab loops (owner rule: nothing runs unattended when the app is not in use).

Every /lab request calls touch(). The loops call wait_active() at the top of each pass: while nobody has had a
Lab page open for IDLE_AFTER seconds (and no live stream is connected) they block on an Event, with no timer and
no network traffic, until the next request. stop() (server shutdown) releases every wait and ends the loops."""
import threading
import time

IDLE_AFTER = 120          # the Lab pages poll every few seconds, so two quiet minutes means nobody is watching
STOP = threading.Event()
_WAKE = threading.Event()
_lock = threading.Lock()
_state = {"last": 0.0, "streams": 0}


def touch():
    _state["last"] = time.time()
    _WAKE.set()


def stream_open():
    with _lock:
        _state["streams"] += 1
    touch()


def stream_closed():
    with _lock:
        _state["streams"] = max(0, _state["streams"] - 1)
    _state["last"] = time.time()


def active():
    return not STOP.is_set() and (_state["streams"] > 0 or time.time() - _state["last"] < IDLE_AFTER)


def wait_active():
    """Block while the Lab is idle. Returns False once the server is stopping."""
    while not STOP.is_set() and not active():
        _WAKE.clear()
        if active():
            break
        _WAKE.wait()
    return not STOP.is_set()


def wait_wake():
    """Block until the next Lab request (or shutdown). Returns False once the server is stopping."""
    _WAKE.clear()
    _WAKE.wait()
    return not STOP.is_set()


def sleep(secs):
    """time.sleep that ends early on shutdown. Returns False once the server is stopping."""
    return not STOP.wait(secs)


def stop():
    STOP.set()
    _WAKE.set()


def status():
    return {"active": active(), "streams": _state["streams"], "idle_s": round(time.time() - _state["last"]) if _state["last"] else None}
