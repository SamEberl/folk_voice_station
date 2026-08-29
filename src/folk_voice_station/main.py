"""Wiring/entrypoint, per docs/architecture.md's "Concurrency model":
one asyncio event loop (NiceGUI's) plus plain threading.Thread for the
pedal listener, recorder, and transcription/agent-turn work. All
cross-thread communication goes through the TranscriptUI's
`queue.Queue`, drained by its own `ui.timer`; the one other cross-thread
hop this module owns is scheduling the (async) agent turn onto the main
loop from a worker thread via `asyncio.run_coroutine_threadsafe`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Callable

import numpy as np
from nicegui import app, ui

from . import agent, config, pedal, projects, recorder, remote, transcribe
from .ui import app as ui_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


class Station:
    def __init__(self) -> None:
        self.recorder = recorder.Recorder()
        self.transcriber = transcribe.Transcriber()

        # PEDAL_BACKEND="keyboard" is a dev-only substitute for the real
        # evdev pedal (see config.py) -- lets development continue on a
        # machine without the Python headers evdev needs to compile, or
        # without a pedal plugged in at all. Both adapters drive the same
        # on_pedal_press/on_pedal_release callbacks; only *how* they get
        # triggered differs, so exactly one of the two is ever built.
        if config.PEDAL_BACKEND == "keyboard":
            self.dev_pedal = pedal.DevKeyboardPedal(self.on_pedal_press, self.on_pedal_release)
            self.pedal_listener = None
        else:
            self.dev_pedal = None
            self.pedal_listener = pedal.PedalListener(self.on_pedal_press, self.on_pedal_release)

        self.transcript_ui = ui_app.build(
            on_dev_submit=self.on_dev_submit,
            on_model_change=self.on_model_change,
            dev_pedal=self.dev_pedal,
        )
        self.agent_runtime = agent.AgentRuntime(on_event=self.transcript_ui.event_queue.put)
        self._main_loop: asyncio.AbstractEventLoop | None = None

    def _post(self, event: dict) -> None:
        self.transcript_ui.event_queue.put(event)

    def _set_status(self, value: str) -> None:
        self._post({"type": "status", "value": value})

    def _spawn(self, target: Callable[..., None], *args) -> None:
        threading.Thread(target=target, args=args, daemon=True).start()

    # --- pedal callbacks: run on the pedal thread, must be fast ---

    def on_pedal_press(self) -> None:
        self._set_status("recording")
        self.recorder.start()

    def on_pedal_release(self) -> None:
        audio = self.recorder.stop()
        if audio is None:
            self._set_status("idle")
            return
        self._spawn(self._process_utterance, audio)

    # --- dev text input: runs on the NiceGUI loop thread (UI callback) ---

    def on_dev_submit(self, text: str) -> None:
        self._post({"type": "user_text", "text": text})
        self._spawn(self._run_agent_turn, text)

    def on_model_change(self, model_size: str) -> None:
        self._spawn(self.transcriber.set_model_size, model_size)

    # --- worker-thread bodies: the blocking whisper/agent calls live here ---

    def _process_utterance(self, audio: np.ndarray) -> None:
        self._set_status("transcribing")
        project_names = [meta.name for meta in projects.list_projects()]
        try:
            text = self.transcriber.transcribe(audio, project_names)
        except Exception:
            logger.exception("transcription failed")
            self._post({"type": "error", "text": "Transcription failed."})
            self._set_status("idle")
            return

        if not text.strip():
            self._set_status("idle")
            return

        self._post({"type": "user_text", "text": text})
        self._run_agent_turn(text)

    def _run_agent_turn(self, text: str) -> None:
        self._set_status("thinking")
        assert self._main_loop is not None, "agent turn requested before startup completed"
        future = asyncio.run_coroutine_threadsafe(
            self.agent_runtime.handle_utterance(text), self._main_loop
        )
        try:
            future.result()
        except Exception:
            logger.exception("agent turn failed")
            self._post({"type": "error", "text": "Something went wrong talking to the agent."})
        self._set_status("idle")

    # --- lifecycle, run on the main loop ---

    async def on_startup(self) -> None:
        self._main_loop = asyncio.get_running_loop()
        if self.pedal_listener is not None:
            self.pedal_listener.start()
        try:
            remote.check_reachable()
            reachable = "reachable"
        except remote.RemoteError as e:
            reachable = f"UNREACHABLE ({e})"
        logger.info(
            "folk_voice_station ready: ursprung=%s (%s) pedal_backend=%s",
            config.URSPRUNG_URL,
            reachable,
            config.PEDAL_BACKEND,
        )

    async def on_shutdown(self) -> None:
        if self.pedal_listener is not None:
            self.pedal_listener.stop()
        await self.agent_runtime.aclose()


def run() -> None:
    config.ensure_data_dirs()
    # Before anything can spawn the agent CLI (see config.use_subscription_auth
    # for why this is an os.environ mutation and not a ClaudeAgentOptions arg).
    scrubbed = config.use_subscription_auth()
    if scrubbed:
        logger.info("agent auth: using Claude subscription login, ignoring %s", ", ".join(scrubbed))
    elif config.KEEP_AGENT_ENV:
        logger.info("agent auth: FOLK_VOICE_STATION_KEEP_AGENT_ENV=1, using the ambient environment")
    station = Station()
    app.on_startup(station.on_startup)
    app.on_shutdown(station.on_shutdown)

    ui.run(
        host="127.0.0.1",
        port=config.NICEGUI_PORT,
        title="folk_voice_station",
        reload=False,
        show=False,
    )


if __name__ in {"__main__", "__mp_main__"}:
    run()
