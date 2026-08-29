# folk_voice_station: architecture

Companion to [`requirements.md`](requirements.md). That doc is the spec;
this one is the build plan. Scope: push-to-talk, transcript UI on a second
monitor.

## Processes

- **Folk** (existing binary, no core changes) — runs the tuple space, drives
  the projector, on the tabletop rig (`folk-ursprung`).
- **folk_voice_station sidecar** (new, Python, single process, managed with
  `uv`) — pedal, mic, STT, agent, and the NiceGUI transcript app all live
  here, in one process using threads + an asyncio event queue (see
  "Concurrency model").

**Current deployment runs these on separate machines** (a dev laptop for
the sidecar, `folk-ursprung` for Folk), not the originally-planned single
mini-PC — so, unlike the original "no network calls" plan, the sidecar
drives Folk over HTTP: it POSTs Tcl to Folk's web server's `/` route
(`builtin-programs/web/web.folk`), which `eval`s any POST body directly —
the only API surface Folk's web server has, unauthenticated. See
`remote.py`. If the sidecar is ever deployed co-located on the rig itself
(the original plan), pointing `FOLK_VOICE_STATION_URSPRUNG_URL` at
`http://localhost:4273` makes this the same zero-network-latency shape
again with no code change. The transcript lives entirely in the sidecar's
own NiceGUI app.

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
                                            sync on edit (remote.py, HTTP POST)
                                                              ▼
                            folk-ursprung: <program-save-dir>/<tagid>.folk
                                                              │
                                     camera sees AprilTag <tagid> on the table
                                     → programs.folk Claims its code (-keep 100ms)
                                                              ▼
                                          boot.folk's generic program-loader
                                          runs it — and stops it ~100ms after
                                          the tag leaves the table
                                                              ▼
                                            projector shows it while the page is down

                                          once, at create_project only:
                                          remote.print_program() → "Notify: print code"
                                          → new AprilTag id, new page on the
                                            rig's printer (builtin-programs/print/print.folk)

 second monitor ◀── NiceGUI page (same sidecar process, served on localhost) ── transcript + status
```

**Programs are bound to AprilTags, not left running.** This is the load-bearing
decision: the station shares a room and a projector with other people, so a
project must run only while its printed page is physically on the table.
`builtin-programs/programs.folk` gives that for free:

```tcl
When tag /tag/ has detection ... { Claim -keep 100ms tag $tag has a program }
When /type/ /obj/ has a program { ... Claim $obj has program code $code }  ;# from <saveDir>/<obj>.folk
```

`-keep 100ms` is the whole mechanism — the claim expires shortly after the
camera stops seeing the tag, which retracts the program code, which stops the
program. Put the page down and it runs; pick it up and it's gone.

An earlier design mirrored the active project to
`user-programs/<hostname>/vs-active.folk` instead. That does not work in a
shared room: `boot.folk` globs that directory at startup and `Claim`s each
file as a running program *unconditionally*, with no tag involved, so
whatever the station last touched stayed on the shared projector until
someone retracted it by hand.

Either way no new `.folk` code is needed: `boot.folk` already Claims
`has program code` for any object and (re)mounts it reactively when the code
changes (`Assert! when /_this/ has program code /programCode/ { ... }`), and
`programs.folk` already loads a printed program's source from disk on every
tag detection. Folk's own machinery does the hot-reload and the teardown.

The coding agent is the Claude Agent SDK. The task ("edit this project's
Folk source based on natural language") is exactly what that SDK is for —
it gives Read/Write/Edit tools, permission control, and resumable sessions,
instead of re-implementing a file-edit tool loop against the raw Messages
API.

## Filesystem layout

The sidecar has no local Folk checkout to sit next to — it reaches
`folk-ursprung` over HTTP (`FOLK_VOICE_STATION_URSPRUNG_URL`, see
"Processes" above), not via a shared filesystem.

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
        meta.json                      # {"name": "...", "slug": "...", "created": ..., "tag_id": 26}
        session.json                   # {"agent_session_id": "..."}  — for resuming context
        chat.jsonl                     # transcript log, for redisplay after a sidecar restart
```

`tag_id` is the AprilTag the project's code is bound to on the rig, assigned
when its page is printed. A project with no `tag_id` has no way to run at
all — that's the model working, not a gap.

On `folk-ursprung` itself, code lives in Folk's own printed-program
directory (`$HOME/folk-data/program`, overridable via
`FOLK_VOICE_STATION_URSPRUNG_PROGRAM_DIR`):

```
<program-save-dir>/<tagid>.folk        # the code AprilTag <tagid> runs
```

The sidecar deliberately writes *nothing* into
`user-programs/<hostname>/`. That directory is boot.folk's
always-on startup glob; anything placed there runs permanently, which is
exactly the property this design is avoiding.

Mechanically:

- **Switch to project X:** write `X` to `data/active-project`. That's all —
  it does not touch the rig. "Active" means "the project the agent edits",
  not "the project on the projector"; what's projected is decided by which
  pages are on the table.
- **Edit the active project's code:** agent writes
  `data/projects/<slug>/main.folk` → sidecar pushes the same bytes to
  `<saveDir>/<tagid>.folk` and holds a
  `Wish program <tagid> is replaced with code ...`
  (`remote.write_program_code`). The file write is what survives the tag
  being lifted and a Folk restart; the held Wish is what hot-reloads a
  program that's running *right now*, since programs.folk otherwise only
  re-reads the file on the next tag detection.
- **Create project X:** slugify the spoken name, make the directory, seed
  `main.folk` with a minimal boilerplate program, write `meta.json`, make it
  active, then print its AprilTag (`remote.print_program`). The print is
  **not** best-effort: the tag is the only way the project can ever run, so
  a failed print is surfaced to the room rather than swallowed.

Recovering the tag id is the awkward part. Printing goes through
`Notify: print code ...`, which is fire-and-forget — the POST returns before
print.folk has picked an id, written the file, or noticed the printer is
off. So `remote.print_program` snapshots the save directory, fires the
notify, and polls for a file that wasn't there before. That poll doubles as
the only available failure detection.

Name collisions: slugify, and if `data/projects/<slug>/` exists, suffix
`-2`, `-3`, etc. `meta.json` keeps the free-form display name so collisions
don't lose the human-chosen name.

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
Folk to change anything. Whatever is running is running because its
AprilTag is on the table, and it stops when someone picks that page up —
the sidecar isn't involved either way, and an idle station projects
nothing at all. This falls out of the design rather than being a feature
to implement.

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
2. `projects.py` file-juggling + print one test tag, write code to
   `<saveDir>/<tagid>.folk`, and confirm Folk runs it when that page is on
   the table and stops when it isn't — validates the core "no new Folk
   code needed" assumption before building on top of it.
3. Wire in the Agent SDK with just `switch_project`/`create_project` and
   file edit tools, still driven by typed input.
4. NiceGUI transcript UI, replacing stdout.
5. Swap typed input for the real pedal+mic path end-to-end.
