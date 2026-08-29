"""faster-whisper wrapper. Same library and CUDA-with-CPU-fallback
strategy as the LLM_DM reference cited in docs/architecture.md, except
the default device is CPU outright (the Beelink-class mini-PC Folk
recommends has no discrete GPU), so we skip paying a failed-CUDA-init
cost on every boot unless a station actually opts into config.WHISPER_DEVICE=cuda.
"""

from __future__ import annotations

import logging

import numpy as np
from faster_whisper import WhisperModel

from . import config

logger = logging.getLogger(__name__)


def build_initial_prompt(project_names: list[str]) -> str | None:
    """Biases whisper's decoder toward existing project names before the
    agent ever sees the text, per architecture.md's "proper nouns" note.
    """
    if not project_names:
        return None
    return "Project names that may be mentioned: " + ", ".join(project_names) + "."


class Transcriber:
    def __init__(self, model_size: str | None = None):
        self.model_size = model_size or config.WHISPER_MODEL_SIZE
        self.model = self._load_model(self.model_size)

    def _load_model(self, model_size: str) -> WhisperModel:
        if config.WHISPER_DEVICE == "cuda":
            try:
                return WhisperModel(model_size, device="cuda", compute_type="float16")
            except Exception as e:
                logger.warning("transcribe: CUDA init failed (%s), falling back to CPU", e)
        return WhisperModel(model_size, device="cpu", compute_type="int8")

    def set_model_size(self, model_size: str) -> None:
        """Swap models at runtime (the UI's STT model picker calls this)."""
        if model_size == self.model_size:
            return
        self.model_size = model_size
        self.model = self._load_model(model_size)

    def transcribe(self, audio: np.ndarray, project_names: list[str] | None = None) -> str:
        segments, _info = self.model.transcribe(
            audio,
            language="en",
            initial_prompt=build_initial_prompt(project_names or []),
        )
        return " ".join(segment.text.strip() for segment in segments).strip()
