"""NiceGUI transcript page for the second monitor, per docs/architecture.md's
"ui/app.py" section.

All state changes reach the UI as small dicts pushed onto
`TranscriptUI.event_queue` from worker threads, drained by a `ui.timer`
callback running on NiceGUI's own event loop (see "Concurrency model" in
architecture.md) -- nothing here is ever called directly from a
non-loop thread.
"""

from __future__ import annotations

import queue
from typing import Callable

from nicegui import ui

from .. import config, pedal, projects

# Model sizes offered in the STT picker; matches transcribe.py's
# understanding that this is a latency/accuracy tradeoff, not a fixed
# choice (architecture.md's "transcribe.py" section).
WHISPER_MODEL_CHOICES = ["tiny", "base", "small", "medium"]

_STATUS_LABELS = {
    "idle": "idle",
    "recording": "recording...",
    "transcribing": "transcribing...",
    "thinking": "thinking...",
}


class TranscriptUI:
    """One instance for the whole process. A single kiosk browser on the
    second monitor is the only client this is designed for (per
    requirements.md's "Display" section) -- if more than one browser
    connects, they'll share and stomp on the same widget references,
    which is fine for the intended single-kiosk deployment but not a
    general multi-client UI.
    """

    def __init__(
        self,
        *,
        on_dev_submit: Callable[[str], None],
        on_model_change: Callable[[str], None],
        dev_pedal: pedal.DevKeyboardPedal | None = None,
    ):
        self.event_queue: queue.Queue = queue.Queue()
        self._on_dev_submit = on_dev_submit
        self._on_model_change = on_model_change
        # Only set when config.PEDAL_BACKEND="keyboard" (main.py doesn't
        # construct one when the real evdev pedal is in use).
        self._dev_pedal = dev_pedal
        # Widgets, assigned once by build(); every method below that uses
        # them only ever runs after build() has, so they're never None
        # in practice by the time they're read.
        self._status_label: ui.label
        self._active_project_label: ui.label
        self._project_list: ui.column
        self._transcript_column: ui.column
        self._transcript_scroll: ui.scroll_area

    def build(self) -> None:
        with ui.row().classes("w-full h-screen no-wrap m-0"):
            with ui.column().classes("w-72 h-full p-4 gap-2 border-r overflow-auto"):
                ui.label("folk_voice_station").classes("text-lg font-bold")
                self._active_project_label = ui.label().classes("text-sm text-gray-500")
                self._status_label = ui.label().classes("text-sm font-mono")
                ui.select(
                    WHISPER_MODEL_CHOICES,
                    value=config.WHISPER_MODEL_SIZE,
                    label="STT model",
                    on_change=lambda e: self._on_model_change(e.value),
                ).classes("w-full")
                if self._dev_pedal is not None:
                    ui.keyboard(on_key=self._dev_pedal.handle_key)
                    ui.label(f"Dev push-to-talk: hold {config.DEV_PEDAL_KEY}").classes(
                        "text-xs text-gray-400"
                    )
                ui.separator()
                ui.label("Projects").classes("font-semibold")
                self._project_list = ui.column().classes("gap-1")

            with ui.column().classes("flex-grow h-full p-4 gap-2"):
                self._transcript_scroll = ui.scroll_area().classes("flex-grow w-full")
                with self._transcript_scroll:
                    self._transcript_column = ui.column().classes("gap-2 w-full")

                if config.DEV_TEXT_INPUT:
                    with ui.row().classes("w-full items-center"):
                        dev_input = ui.input(
                            placeholder="type a fake transcript (dev only)"
                        ).classes("flex-grow")
                        dev_input.on(
                            "keydown.enter", lambda: self._submit_dev_text(dev_input)
                        )
                        ui.button("Send", on_click=lambda: self._submit_dev_text(dev_input))

        self.set_status("idle")
        self.refresh_projects()
        self._load_history()
        ui.timer(0.2, self._pump)

    def _submit_dev_text(self, dev_input: ui.input) -> None:
        text = (dev_input.value or "").strip()
        if not text:
            return
        dev_input.value = ""
        self._on_dev_submit(text)

    def set_status(self, status: str) -> None:
        self._status_label.set_text(_STATUS_LABELS.get(status, status))

    def refresh_projects(self) -> None:
        active_slug = projects.get_active_slug()
        metas = projects.list_projects()
        self._project_list.clear()
        with self._project_list:
            for meta in metas:
                classes = "text-sm"
                if meta.slug == active_slug:
                    classes += " font-bold text-primary"
                ui.label(meta.name).classes(classes)

        active_meta = next((m for m in metas if m.slug == active_slug), None)
        text = f"Active: {active_meta.name}" if active_meta else "No active project"
        self._active_project_label.set_text(text)

    def _load_history(self) -> None:
        active = projects.get_active_slug()
        if not active:
            return
        with self._transcript_column:
            for entry in projects.read_chat(active):
                self._render_bubble(entry["role"], entry["text"])
        self._scroll_to_bottom()

    def _render_bubble(self, role: str, text: str) -> None:
        is_user = role == "user"
        with ui.row().classes("w-full " + ("justify-end" if is_user else "justify-start")):
            classes = "rounded-lg px-3 py-2 max-w-[85%] whitespace-pre-wrap "
            classes += "bg-primary text-white" if is_user else "bg-gray-100 text-black"
            ui.label(text).classes(classes)

    def _scroll_to_bottom(self) -> None:
        self._transcript_scroll.scroll_to(percent=1.0)

    def _pump(self) -> None:
        # Cap per-tick drain so a burst can't stall the UI loop.
        for _ in range(100):
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                return
            self._handle_event(event)

    def _handle_event(self, event: dict) -> None:
        etype = event.get("type")
        if etype == "status":
            self.set_status(event["value"])
        elif etype in ("user_text", "agent_text"):
            role = "user" if etype == "user_text" else "agent"
            with self._transcript_column:
                self._render_bubble(role, event["text"])
            self._scroll_to_bottom()
        elif etype == "project_switched":
            self.refresh_projects()
            self._transcript_column.clear()
            self._load_history()
        elif etype == "error":
            with self._transcript_column:
                self._render_bubble("agent", f"⚠ {event['text']}")
            self._scroll_to_bottom()


def build(
    *,
    on_dev_submit: Callable[[str], None],
    on_model_change: Callable[[str], None],
    dev_pedal: pedal.DevKeyboardPedal | None = None,
) -> TranscriptUI:
    """Registers the "/" page and returns the (not-yet-running)
    TranscriptUI. The caller (main.py) still needs to call `ui.run()`
    itself -- this only builds the page definition, since main.py needs
    `transcript_ui.event_queue` to exist before the blocking server
    starts.
    """
    transcript_ui = TranscriptUI(
        on_dev_submit=on_dev_submit,
        on_model_change=on_model_change,
        dev_pedal=dev_pedal,
    )

    @ui.page("/")
    def index() -> None:
        transcript_ui.build()

    return transcript_ui
