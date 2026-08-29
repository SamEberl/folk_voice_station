"""Mic capture, gated by pedal state — the LLM_DM `Voice` pattern
referenced in docs/architecture.md: explicit start() on press, stop() on
release, reject clips under ~500ms as misclicks.

start()/stop() are called synchronously from the pedal thread (see
pedal.py), so both need to be fast: the audio itself accumulates in an
InputStream callback on its own thread, and stop() just tears the stream
down and hands back whatever was buffered.
"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np
import sounddevice as sd

from . import config

logger = logging.getLogger(__name__)


class Recorder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._start_time: float | None = None

    def start(self) -> None:
        with self._lock:
            if self._stream is not None:
                return  # already recording; ignore a spurious double-press
            self._frames = []
            self._start_time = time.monotonic()
            self._stream = sd.InputStream(
                samplerate=config.SAMPLE_RATE_HZ,
                channels=1,
                dtype="float32",
                callback=self._on_audio,
            )
            self._stream.start()

    def _on_audio(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.warning("recorder: input stream status: %s", status)
        with self._lock:
            self._frames.append(indata.copy())

    def stop(self) -> np.ndarray | None:
        """Tears down the stream and returns the captured mono float32
        samples, or None if nothing was recorded or the clip was too
        short to be a real utterance.
        """
        with self._lock:
            stream, self._stream = self._stream, None
            frames, self._frames = self._frames, []
            start_time = self._start_time

        if stream is None:
            return None
        stream.stop()
        stream.close()

        if not frames or start_time is None:
            return None
        duration_ms = (time.monotonic() - start_time) * 1000
        if duration_ms < config.MIN_CLIP_MS:
            logger.info(
                "recorder: rejecting %.0fms clip (< %dms), likely a misclick",
                duration_ms,
                config.MIN_CLIP_MS,
            )
            return None
        return np.concatenate(frames, axis=0).reshape(-1)
