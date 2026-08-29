# folk_voice_station

Voice-driven coding sidecar for the Folk common-room station: push-to-talk
mic input → speech-to-text → a Claude coding agent that creates/edits/
switches between Folk projects, plus a transcript UI for a second monitor.

Runs alongside a separate checkout of
[Folk](https://github.com/FolkComputer/folk) and drives it entirely by
reading/writing files in that checkout — no network calls between the two.

## Docs

- [`docs/requirements.md`](docs/requirements.md) — the requirements/spec for
  the station.
- [`docs/architecture.md`](docs/architecture.md) — the technical plan:
  architecture, filesystem layout, module breakdown, build order.

## Setup

```
uv sync
```

Requires the Folk checkout to exist (default: sibling `../folk`; override
with `FOLK_DIR`).

The real pedal (`pedal.py`) needs `evdev`, which has no prebuilt wheel and
needs Python headers to compile (`sudo apt-get install python3.12-dev` on
Debian/Ubuntu, then `uv add evdev`) — not yet installed on this machine,
so `evdev` isn't in `pyproject.toml` yet and `pedal.py`'s `evdev` import is
deferred so the rest of the app runs fine without it. Until then, run with
the keyboard push-to-talk substitute instead:

```
FOLK_VOICE_STATION_PEDAL_BACKEND=keyboard uv run folk-voice-station
```

This holds push-to-talk on the Control key in the browser tab (see
`ui/app.py`'s `_handle_dev_pedal_key`) instead of reading the real pedal
via evdev — same `on_press`/`on_release` codepath as the real pedal, just
triggered differently, so nothing downstream needs to change once evdev
is installed and `PEDAL_BACKEND` reverts to its default (`evdev`).
Change the key with `FOLK_VOICE_STATION_DEV_PEDAL_KEY` (any
[key name](https://developer.mozilla.org/en-US/docs/Web/API/UI_Events/Keyboard_event_key_values),
e.g. `space`).

Dev loop without a mic at all: `FOLK_VOICE_STATION_DEV_INPUT=1 uv run
folk-voice-station` adds a typed-input box to the transcript page so you
can drive the agent with text instead of talking to it (see `ui/app.py`).
Combine both flags to develop with neither a pedal nor a mic.

Run: `uv run folk-voice-station`, then point a browser at
`http://localhost:8080` (kiosk mode on the second monitor in a real
deployment: `chromium --kiosk --app=http://localhost:8080`).

### Judgment calls made during implementation (see comments in the code
for the reasoning, all easy to change via env vars):

- **Pedal device discovery** (`pedal.py`/`config.py`): explicit path via
  `FOLK_VOICE_STATION_PEDAL_DEVICE`, else autodiscovery by matching
  `evdev` device names against `config.PEDAL_NAME_HINTS`. Update the hint
  list (or set the env var) once the real pedal's device name is known.
- **Station hostname** (`config.py`): `socket.gethostname()`, which
  resolves the same way as Folk's own `boot.folk` (`[info hostname]` in
  Tcl) on the same machine — both wrap `gethostname(2)`. Overridable via
  `FOLK_VOICE_STATION_HOSTNAME`.
- **`main.folk` boilerplate** (`projects.py`): a `display-saver.folk`-style
  program that draws the project's name as text directly onto the
  display — no camera/AprilTag setup required, so a brand-new project
  shows something on the projector immediately.

## Status

Core modules implemented per `docs/architecture.md`'s "Sidecar internals"
section (pedal, recorder, transcribe, agent, projects, ui, main).
Smoke-tested: project file-juggling against the real Folk checkout, and a
full startup (`PEDAL_BACKEND=keyboard`, whisper model load, NiceGUI
serving the page). Not yet run against the real pedal/mic hardware or a
live Folk process — see "Setup" above for the one remaining install step
(`python3.12-dev`) blocking `evdev`.
