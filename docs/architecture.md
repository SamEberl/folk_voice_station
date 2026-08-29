# folk_voice_station: architecture

Companion to [`requirements.md`](requirements.md). That doc is the spec;
this one is the build plan. Scope: push-to-talk, transcript UI on a second
monitor.

## Processes

Two things run on the mini-PC:

- **Folk** (existing binary, no core changes) — runs the tuple space, drives
  the projector.
- **folk_voice_station sidecar** (new, Python, single process, managed with
  `uv`) — pedal, mic, STT, agent, and the NiceGUI transcript app all live
  here, in one process using threads + an asyncio event queue (see
  "Concurrency model").

They **do not talk over the network**. The sidecar drives Folk purely by
writing files into paths Folk already watches — no `.folk` web route, no
HTTP bridge between the sidecar and Folk. The transcript lives entirely in
the sidecar's own NiceGUI app.

The pedal is read directly via `evdev` in the sidecar process, not via
browser keyboard capture — Folk's own install docs already add the `folk`
user to the `input` group, so raw `evdev` access is already provisioned
for. This keeps push-to-talk working regardless of window focus, dialogs,
or what's on screen, which browser keydown/keyup capture would not
guarantee.

```
 pedal ──▶ sidecar: recorder ──▶ sidecar: whisper ──▶ sidecar: agent (Claude Agent SDK)
                                                              │
                                            writes/edits      │  tool calls
                                            project file       ▼
                                     folk_voice_station/data/projects/<slug>/main.folk
                                                              │
                                          copy on activate/edit
                                                              ▼
                                     $FOLK_DIR/user-programs/<hostname>/vs-active.folk
                                                              │
                                   fswatch.folk notices change, Claims new code
                                                              ▼
                                          boot.folk's generic program-loader
                                          reactively swaps the running program
                                                              ▼
                                                  projector shows new/updated app

 second monitor ◀── NiceGUI page (same sidecar process, served on localhost) ── transcript + status
```

Project switching needs no new `.folk` code: `boot.folk` already Claims
`has program code` for any file and (re)mounts it reactively when the code
changes (`Assert! when /_this/ has program code /programCode/ { ... }` in
`boot.folk:33`), and `fswatch.folk` already watches `user-programs/`
recursively and re-Claims code on file changes
(`builtin-programs/fswatch.folk`). So "switch project" reduces to the
sidecar overwriting one well-known file — Folk's own hot-reload machinery
does the rest, including tearing down the old program's state.

The coding agent is the Claude Agent SDK. The task ("edit this project's
Folk source based on natural language") is exactly what that SDK is for —
it gives Read/Write/Edit tools, permission control, and resumable sessions,
instead of re-implementing a file-edit tool loop against the raw Messages
API.

## Filesystem layout

The sidecar is its own checkout, next to (not nested inside) the Folk
checkout it drives:

```
some-parent-dir/
  folk/                    # separate Folk checkout
  folk_voice_station/      # this repo
```

The sidecar locates the Folk checkout via a config value (env var
`FOLK_DIR`), defaulting to the sibling path `../folk` — a config value
rather than a hardcoded relative path so a deployment with a different
layout doesn't require code changes.

Everything voice-station-related that isn't a live Folk program lives under
`data/` inside the sidecar's own checkout (gitignored — this is generated
state, not source):

```
folk_voice_station/
  data/
    active-project                     # plain text, one line: current slug (or empty)
    projects/
      <slug>/
        main.folk                      # canonical source — sidecar's agent edits THIS
        meta.json                      # {"name": "Traffic Light Demo", "slug": "...", "created": ...}
        session.json                   # {"agent_session_id": "..."}  — for resuming context
        chat.jsonl                     # transcript log, for redisplay after a sidecar restart
```

The one file Folk's machinery actually watches, inside the Folk checkout
(`$FOLK_DIR`):

```
$FOLK_DIR/user-programs/<station-hostname>/vs-active.folk   # mirror of the active project's main.folk
```

Why the mirror file instead of pointing Folk straight at
`data/projects/<slug>/main.folk`: `fswatch.folk` ignores any file whose
extension isn't `.folk`, so non-active project sources must **not** end in
`.folk` — otherwise boot.folk's generic loader would pick up and run
*every* project simultaneously the moment fswatch notices them, which
breaks the one-active-project-at-a-time model. Keeping the real `.folk`
extension on exactly one mirrored file is what gives us "only one thing
runs" for free. (`data/projects/.../main.folk` living outside `$FOLK_DIR`
entirely is what keeps it out of fswatch's watch list in the first place.)

Switching or editing, mechanically:

- **Switch to project X:** copy `data/projects/X/main.folk` →
  `$FOLK_DIR/user-programs/<hostname>/vs-active.folk`. Write `X` to
  `data/active-project`.
- **Edit the active project's code:** agent writes
  `data/projects/<slug>/main.folk` (via its normal Edit tool, cwd-scoped —
  see below) → sidecar copies the same bytes to `vs-active.folk` right
  after the tool call returns. Folk hot-reloads within its normal
  reactive-update latency (sub-second).
- **Create project X:** slugify the spoken name, make the directory, seed
  `main.folk` with a minimal boilerplate program, write `meta.json`, then
  switch to it as above.

Name collisions: slugify, and if `data/projects/<slug>/` exists, suffix
`-2`, `-3`, etc. `meta.json` keeps the free-form display name so collisions
don't lose the human-chosen name.

`boot.folk`'s startup glob only picks up `user-programs/<hostname>/*.folk`
(flat, not recursive) — but that's exactly where `vs-active.folk` lives, so
a full Folk process restart correctly re-loads whatever was last active. No
change to `boot.folk` needed.

## Sidecar internals

Single `uv` project:

```
folk_voice_station/
  pyproject.toml
  src/folk_voice_station/
    main.py           # wiring/entrypoint
    pedal.py           # evdev listener -> queue events (pressed/released)
    recorder.py         # sounddevice capture, gated by pedal state
    transcribe.py       # faster-whisper wrapper
    agent.py             # Claude Agent SDK client + custom tools
    projects.py           # slugify/create/list/activate, the file-juggling above
    ui/app.py               # NiceGUI page
```

Dependencies (`uv add ...`): `faster-whisper`, `sounddevice`, `evdev`,
`nicegui`, `claude-agent-sdk`. No database library — the filesystem *is*
the database, per the spec doc's own instinct.

### `pedal.py` + `recorder.py` — reusing the LLM_DM pattern

Push-to-talk (not toggle) maps directly onto the `Voice` class pattern from
[LLM_DM's `engine/voice.py`](https://github.com/SamEberl/LLM_DM): explicit
`start()` on press, `stop()` on release, reject clips under ~500ms as
misclicks. The button-click trigger is swapped for an `evdev` keydown/keyup
event from the pedal's device node; everything downstream is the same
shape:

- `sounddevice.InputStream`, 16kHz mono float32, callback appends to a
  thread-safe buffer.
- On release, transcription runs in a worker thread so it never blocks the
  pedal listener or the UI loop.

### `transcribe.py` — faster-whisper

Same library and fallback strategy as the reference: try CUDA
(`float16`), catch any failure, demote to CPU (`int8`) and reload. The
mini-PC Folk recommends (Beelink-class, no discrete GPU) will run CPU-only
from the start, so `device="cpu"` is the default, skipping the CUDA probe
entirely unless the station actually has a GPU — this avoids paying a
failed-CUDA-init cost on every boot.

Model size is configurable rather than fixed: `base`/`small` for latency,
`medium` if accuracy on project-name-sounding words turns out to matter
more once this is in use. Also carried over from the reference: a
`proper_nouns()` / `initial_prompt` trick, seeded from the current list of
project names, to bias whisper's decoder toward recognizing existing
project names before the LLM ever sees the text.

### `agent.py` — Claude Agent SDK

One agent client at a time, `cwd` set to
`folk_voice_station/data/projects/<active-slug>/` (or a neutral "no active
project" directory when nothing's active yet). Tool policy:

- **Allow**: `Read`, `Write`, `Edit` (scoped to `cwd` by the SDK itself).
- **Deny**: `Bash` and anything else that isn't file I/O.
- **Custom tools** (in-process, via the SDK's local tool support):
  `list_projects()`, `create_project(name)`, `switch_project(name)`.

The Bash denial is a deliberate trust-boundary call: this is a shared,
unauthenticated, always-on machine (per the spec's own "no identity/auth
system" stance). Letting a voice prompt run arbitrary shell on it is a much
bigger blast radius than letting it edit one project's Folk source, for no
real gain in capability the spec asks for.

System prompt carries the ambiguous-reference behavior from the spec
directly: *if the transcript seems to reference a different project than
the active one, ask in your reply instead of calling `switch_project`.*
That's a prompting concern, not infrastructure — no separate "confirm" tool
needed.

Session persistence: `session.json` stores the SDK's session id per
project. Re-activating a project after days/weeks resumes that session (the
SDK supports this natively — the same mechanism Claude Code uses for
`--resume`), so the agent still has context on what it built there without
hand-rolled summarization.

### `ui/app.py` — NiceGUI

Layout, deliberately simpler than LLM_DM's three-pane DM screen — no
right-hand "thoughts" panel for v1, since there's no equivalent thing to
show:

- **Left**: current project name, list of all projects (display names from
  `meta.json`), push-to-talk status (idle / recording / transcribing /
  thinking), STT model picker.
- **Center**: scrolling transcript — user utterances and agent replies —
  same worker-thread → `asyncio.Queue` → batched UI-update pump pattern as
  the reference (`sim_code/ui/app.py`'s `_post()`/`pump()`), so the blocking
  whisper/agent calls never stall the UI.
- No footer text-input/send button in the deployed kiosk view (voice-only
  per the spec), but kept behind a flag during development — typing a fake
  transcript is a much faster dev loop than talking to a microphone every
  time.

This is a normal NiceGUI app (`ui.run()`), served on localhost; the second
monitor just points a browser at it in kiosk mode (e.g. `chromium
--kiosk --app=http://localhost:8080`), launched by whatever process
supervisor starts the sidecar.

## Concurrency model

One process, `asyncio` event loop for NiceGUI, plain `threading.Thread` for
the pedal listener, recorder, and transcription/agent-turn work — matching
the reference's approach. All cross-thread communication goes through a
single `queue.Queue`, drained by a NiceGUI `ui.timer` callback on the event
loop. This avoids two harder problems: calling NiceGUI/asyncio APIs from a
non-loop thread, and blocking the UI on a multi-second whisper or Claude
call.

## Idle behavior

Needs no code: once the sidecar stops posting pedal events, nothing tells
Folk to change anything, so the last-activated `vs-active.folk` just keeps
running exactly as Folk left it. This falls out of the design rather than
being a feature to implement.

## What's explicitly out of scope for v1

- Multi-file projects — one project is one `main.folk`. If someone
  eventually needs assets/multiple files, revisit; not worth the
  complexity now for an estimated 10–30 real projects.
- TTS / spoken agent replies — text transcript only, per the spec's
  display section.
- Toggle-to-talk — push-to-talk only.
- Any cloud STT fallback — local faster-whisper only; add later only if
  accuracy turns out to be a real problem, not preemptively.

## Suggested build order

1. Pedal → recorder → whisper → print transcript to stdout. Get the
   hardware loop solid before anything else touches it.
2. `projects.py` file-juggling + manually drop a test project's
   `main.folk` and confirm Folk actually picks it up and runs it via the
   `vs-active.folk` mirror — validates the core "no new Folk code needed"
   assumption before building on top of it.
3. Wire in the Agent SDK with just `switch_project`/`create_project` and
   file edit tools, still driven by typed input.
4. NiceGUI transcript UI, replacing stdout.
5. Swap typed input for the real pedal+mic path end-to-end.
