"""Push-to-talk sources: the real pedal, read directly via evdev (not
browser keyboard capture — see docs/architecture.md's "Processes" section
for why), plus a dev-only keyboard substitute for machines without the
real hardware. Both expose the same on_press()/on_release() shape, so
callers (main.py) don't care which one is driving them.

PedalListener runs its own thread; its on_press/on_release are called
synchronously from that thread, so callers must be fast (see
recorder.py) rather than doing real work inline. DevKeyboardPedal has no
thread of its own -- it's driven by NiceGUI key events on the UI's own
event loop instead (see ui/app.py).

The `evdev` import is deferred to inside the functions that need it, so
this module (and everything that imports it) still loads fine on a
machine where `evdev` isn't installed -- e.g. when
config.PEDAL_BACKEND="keyboard" is in use instead, because the Python
headers `evdev` needs to compile aren't installed yet.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

from . import config

if TYPE_CHECKING:
    import evdev

logger = logging.getLogger(__name__)

RETRY_DELAY_S = 5.0


class PedalNotFoundError(Exception):
    pass


def find_pedal_device() -> evdev.InputDevice:
    """Locate the pedal's evdev device node.

    Judgment call (architecture.md doesn't pin an exact device path,
    since that's hardware that hasn't been bought/plugged in yet):
    prefer an explicit path via FOLK_VOICE_STATION_PEDAL_DEVICE if set,
    otherwise scan /dev/input for a device whose name matches one of
    config.PEDAL_NAME_HINTS. Easy to change: adjust the env var or the
    hint list in config.py once the real pedal's device name is known
    (`python3 -m evdev.evtest` or `cat /proc/bus/input/devices` after
    plugging it in will show it).
    """
    import evdev  # deferred: only needed when PEDAL_BACKEND=evdev is actually used

    if config.PEDAL_DEVICE_PATH:
        return evdev.InputDevice(config.PEDAL_DEVICE_PATH)

    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        name = dev.name.lower()
        if any(hint in name for hint in config.PEDAL_NAME_HINTS):
            return dev
        dev.close()

    raise PedalNotFoundError(
        "no evdev device matched PEDAL_NAME_HINTS "
        f"{config.PEDAL_NAME_HINTS!r}; set FOLK_VOICE_STATION_PEDAL_DEVICE "
        "to an explicit /dev/input/eventN"
    )


class PedalListener:
    """Runs `find_pedal_device()` + the read loop on a background thread.

    If the device disappears (unplugged) or was never found, retries
    on a fixed delay rather than crashing the sidecar — this drives a
    physical button in a common room, so "someone kicked the USB cable
    out" needs to self-heal rather than take the whole station down.
    """

    def __init__(self, on_press: Callable[[], None], on_release: Callable[[], None]):
        self._on_press = on_press
        self._on_release = on_release
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="pedal", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._listen_until_disconnected()
            except (PedalNotFoundError, OSError) as e:
                logger.warning("pedal: %s; retrying in %.0fs", e, RETRY_DELAY_S)
            if not self._stop.is_set():
                time.sleep(RETRY_DELAY_S)

    def _listen_until_disconnected(self) -> None:
        import evdev

        dev = find_pedal_device()
        logger.info("pedal: listening on %s (%s)", dev.path, dev.name)
        try:
            for event in dev.read_loop():
                if self._stop.is_set():
                    return
                if event.type != evdev.ecodes.EV_KEY:
                    continue
                key_event = evdev.categorize(event)
                if config.PEDAL_KEY and key_event.keycode != config.PEDAL_KEY:
                    continue
                if key_event.keystate == key_event.key_down:
                    self._on_press()
                elif key_event.keystate == key_event.key_up:
                    self._on_release()
        finally:
            dev.close()


class DevKeyboardPedal:
    """Dev-only push-to-talk substitute for PedalListener, used when
    config.PEDAL_BACKEND="keyboard" (no evdev/pedal hardware needed).
    Wire `handle_key` up to a NiceGUI `ui.keyboard(on_key=...)` element;
    it debounces key repeats itself and calls on_press/on_release just
    like the real pedal does.
    """

    def __init__(self, on_press: Callable[[], None], on_release: Callable[[], None]):
        self._on_press = on_press
        self._on_release = on_release
        self._held = False

    def handle_key(self, e: Any) -> None:
        if e.action.repeat or e.key.name.lower() != config.DEV_PEDAL_KEY.lower():
            return
        if e.action.keydown and not self._held:
            self._held = True
            self._on_press()
        elif e.action.keyup and self._held:
            self._held = False
            self._on_release()
