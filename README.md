# folk_voice_station

Voice-driven coding sidecar for the Folk common-room station: push-to-talk
mic input → speech-to-text → a Claude coding agent that creates/edits/
switches between Folk projects, plus a transcript UI for a second monitor.

Drives a running [Folk](https://github.com/FolkComputer/folk) rig over
HTTP — POSTing Tcl to its web server's unauthenticated eval-on-POST route
(see `docs/architecture.md`'s "Processes" section and `remote.py`).
Defaults to `http://folk-ursprung.local:4273`; override with
`FOLK_VOICE_STATION_URSPRUNG_URL`.

**Every project is bound to a printed AprilTag.** Creating a project
prints a page; the project's code runs only while a camera can see that
page, and stops within ~100ms of it leaving the table. Nothing this
station makes is permanently resident on the shared projector — put your
page down to run your thing, take it away to stop it.

## Docs

- [`docs/requirements.md`](docs/requirements.md) — the requirements/spec for
  the station.
- [`docs/architecture.md`](docs/architecture.md) — the technical plan:
  architecture, filesystem layout, module breakdown, build order.

## Setup

```
uv sync
```

Requires network access to the Folk rig (default:
`http://folk-ursprung.local:4273`; override with
`FOLK_VOICE_STATION_URSPRUNG_URL`), and that its hostname there
(`[info hostname]` on that machine) match `FOLK_VOICE_STATION_URSPRUNG_HOSTNAME`
(default: `folk-ursprung`).

The agent authenticates with your Claude subscription: the Claude Agent SDK
spawns the `claude` CLI, so a `claude /login` on this machine is all the
setup there is (no `ANTHROPIC_API_KEY`). Because that subprocess inherits
this process's environment, startup also clears the provider overrides a
shell may have set globally — `CLAUDE_CODE_USE_BEDROCK`, `ANTHROPIC_API_KEY`,
`ANTHROPIC_DEFAULT_*_MODEL`, and friends — so the station can't silently
end up on someone's Bedrock or Vertex account (see
`config.use_subscription_auth`; it logs whatever it removed at startup).
To keep the ambient environment instead — a deployment that genuinely does
want Bedrock or an API key — run with `FOLK_VOICE_STATION_KEEP_AGENT_ENV=1`.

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
- **Rig hostname** (`config.py`): `FOLK_VOICE_STATION_URSPRUNG_HOSTNAME`
  must match the target Folk process's own `[info hostname]` (queried
  directly against the live rig, not assumed).
- **Printed-program directory** (`config.py`): where the rig keeps
  `<tagid>.folk` for each printed page. Defaults to
  `$::env(HOME)/folk-data/program`, evaluated on the rig; override with
  `FOLK_VOICE_STATION_URSPRUNG_PROGRAM_DIR`. Folk itself learns this from
  a `the program save directory is /saveDir/` statement, but the web eval
  endpoint can't run statement queries, so it's configured here.
- **`main.folk` boilerplate** (`projects.py`): a `display-saver.folk`-style
  program that draws the project's name as text directly onto the
  display, so a brand-new project shows something the first time its tag
  is put down.

## Status

Core modules implemented per `docs/architecture.md`'s "Sidecar internals"
section (pedal, recorder, transcribe, agent, projects, ui, main).
Smoke-tested: project file-juggling against the real Folk checkout, and a
full startup (`PEDAL_BACKEND=keyboard`, whisper model load, NiceGUI
serving the page). Not yet run against the real pedal/mic hardware or a
live Folk process — see "Setup" above for the one remaining install step
(`python3.12-dev`) blocking `evdev`.
