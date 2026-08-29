"""Central configuration: paths, hostname resolution, tunables.

Everything here is a plain module-level value read from the environment
once at import time, so a different deployment (a different rig, a GPU
box, a differently-named pedal) only needs different env vars, never a
code change.
"""

from __future__ import annotations

import os
from pathlib import Path

# Root of this checkout (folk_voice_station/), computed from this file's
# location rather than cwd, so it's correct regardless of where the
# process is launched from.
REPO_ROOT = Path(__file__).resolve().parents[2]

# Generated state lives under data/ inside this checkout (gitignored).
DATA_DIR = REPO_ROOT / "data"
PROJECTS_DIR = DATA_DIR / "projects"
ACTIVE_PROJECT_FILE = DATA_DIR / "active-project"

# --- Remote Folk rig (folk-ursprung) ---
#
# The sidecar and the Folk process it drives are on separate machines
# (this laptop vs. the tabletop rig), so unlike docs/architecture.md's
# original "same mini-PC, no network calls" plan, the mirror write and
# tag-printing both go over the network -- see remote.py, which POSTs Tcl
# to Folk's unauthenticated eval-on-POST web endpoint
# (builtin-programs/web/web.folk). If this sidecar is ever deployed
# co-located on the rig itself (the original plan), point URSPRUNG_URL at
# localhost and this still works unchanged.
URSPRUNG_URL = os.environ.get("FOLK_VOICE_STATION_URSPRUNG_URL", "http://folk-ursprung.local:4273")
# folk-ursprung's own `[info hostname]` (confirmed via `info hostname`
# against the live rig -- it's literally "folk-ursprung"), used to build
# the user-programs/<hostname>/ path Folk's fswatch.folk/boot.folk watch
# on that machine. Override if pointed at a different station.
URSPRUNG_HOSTNAME = os.environ.get("FOLK_VOICE_STATION_URSPRUNG_HOSTNAME", "folk-ursprung")

# Folk's printed-program directory on the rig -- where builtin-programs/
# print/print.folk writes <tagid>.folk for every page it prints, and where
# builtin-programs/programs.folk reads the code back from when a camera
# sees that tag. This is the directory a project's code lives in now that
# programs are tag-bound rather than always-on (see remote.py).
#
# Folk itself gets this from a `the program save directory is /saveDir/`
# statement, but the web eval endpoint can't run statement queries (they
# need a match context), so it's configured here instead. The default is
# a Tcl expression evaluated on the rig, not a local path -- it is
# interpolated into a double-quoted Tcl string, so `$::env(HOME)` expands
# there. A plain absolute path works as an override.
URSPRUNG_PROGRAM_DIR = os.environ.get(
    "FOLK_VOICE_STATION_URSPRUNG_PROGRAM_DIR", "$::env(HOME)/folk-data/program"
)

# How long to wait for a printed page to materialise as <id>.folk in that
# directory before giving up. Printing goes through a fire-and-forget
# `Notify:`, so this poll is the only way to learn the tag id -- or to
# notice the print never happened at all.
PRINT_TIMEOUT_S = float(os.environ.get("FOLK_VOICE_STATION_PRINT_TIMEOUT_S", "90"))

# --- Pedal ---
#
# Which push-to-talk backend to use. "evdev" (default, matches
# architecture.md) reads the real foot pedal directly via evdev. evdev
# has no prebuilt wheel and needs Python headers (python3.12-dev on
# Debian/Ubuntu) to compile its C extension; on a machine without those
# headers yet, set this to "keyboard" to push-to-talk with a held key in
# the browser instead (see ui/app.py) — dev-only, since it relies on
# browser key capture rather than a global evdev grab (the exact tradeoff
# architecture.md's "Processes" section explains the real pedal avoids).
PEDAL_BACKEND = os.environ.get("FOLK_VOICE_STATION_PEDAL_BACKEND", "evdev")
# Which browser key acts as the pedal when PEDAL_BACKEND=keyboard. Matches
# nicegui's KeyboardKey convenience properties (e.g. "control", "space").
DEV_PEDAL_KEY = os.environ.get("FOLK_VOICE_STATION_DEV_PEDAL_KEY", "control")

# Judgment call: architecture.md doesn't pin an exact device path (it
# can't — that's hardware-specific and will vary by which pedal gets
# bought). Two knobs, in priority order:
#  1. FOLK_VOICE_STATION_PEDAL_DEVICE: an explicit /dev/input/eventN (or
#     any evdev-openable path). Set this once the real pedal's node is
#     known (check `ls /dev/input/by-id/` after plugging it in) for a
#     deployment that doesn't depend on autodiscovery at all.
#  2. Autodiscovery: scan /dev/input for a device whose name contains one
#     of PEDAL_NAME_HINTS (case-insensitive substring match). Most USB
#     foot pedals enumerate as HID keyboards with a product name
#     containing one of these. Add to the list if a specific pedal's name
#     doesn't match.
PEDAL_DEVICE_PATH = os.environ.get("FOLK_VOICE_STATION_PEDAL_DEVICE")
PEDAL_NAME_HINTS = ("pedal", "footswitch", "foot switch", "foot pedal")
# Which key counts as the pedal press. A dedicated single-button pedal
# only ever sends one key, so the default (None) treats *any* key event
# on the matched device as press/release. Set this if the device shares
# its node with other keys (e.g. testing against a spare keyboard) and
# only one key should arm recording.
PEDAL_KEY = os.environ.get("FOLK_VOICE_STATION_PEDAL_KEY") or None

# --- Audio / STT ---
SAMPLE_RATE_HZ = 16_000
MIN_CLIP_MS = 500

WHISPER_MODEL_SIZE = os.environ.get("FOLK_VOICE_STATION_WHISPER_MODEL", "base")
# Beelink-class mini-PCs (what Folk recommends) have no discrete GPU, so
# default to CPU and skip the CUDA probe cost entirely. Set
# FOLK_VOICE_STATION_WHISPER_DEVICE=cuda on a station that actually has a
# GPU.
WHISPER_DEVICE = os.environ.get("FOLK_VOICE_STATION_WHISPER_DEVICE", "cpu")

# --- Agent ---
CLAUDE_MODEL = os.environ.get("FOLK_VOICE_STATION_CLAUDE_MODEL")  # None = SDK default

# The Claude Agent SDK doesn't talk to Anthropic itself -- it spawns the
# `claude` CLI as a subprocess, which inherits this process's environment.
# Whatever provider that CLI resolves is the provider the station talks to,
# and on a laptop whose shell defaults Claude Code to Bedrock or Vertex (an
# `export CLAUDE_CODE_USE_BEDROCK=1` in ~/.bashrc, say) the station would
# silently inherit that default and fail against whichever cloud account
# the shell happens to point at. This station is meant to run on the
# operator's Claude subscription, so we drop those variables from our own
# os.environ before the first connect and let the CLI fall back to the
# OAuth login in ~/.claude/.credentials.json (`claude /login`).
#
# Popping from os.environ is the only way to do this: the SDK builds the
# subprocess environment as `{**os.environ, **options.env}`, so
# ClaudeAgentOptions' `env` can override a variable but never remove one.
#
# Set FOLK_VOICE_STATION_KEEP_AGENT_ENV=1 to skip the scrub entirely and
# use whatever the environment already selects -- a deployment that really
# does want Bedrock, Vertex, or a plain ANTHROPIC_API_KEY.
KEEP_AGENT_ENV = os.environ.get("FOLK_VOICE_STATION_KEEP_AGENT_ENV", "") == "1"

_NON_SUBSCRIPTION_ENV_VARS = (
    # Provider switches: either one routes the CLI away from the OAuth login.
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    # Credentials that take precedence over the OAuth login if present.
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    # Provider-scoped model ids (e.g. "eu.anthropic.claude-opus-4-6-v1").
    # These outlive the switches above: left set, they'd be sent verbatim to
    # the first-party API, which doesn't know them.
    "ANTHROPIC_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
)


def use_subscription_auth() -> list[str]:
    """Drop provider/credential overrides from os.environ so the agent CLI
    authenticates with the operator's Claude subscription.

    Returns the names of the variables actually removed, so startup can log
    what it changed -- on an unattended station, "which account is this
    talking to" should be answerable from the log alone.
    """
    if KEEP_AGENT_ENV:
        return []
    return [name for name in _NON_SUBSCRIPTION_ENV_VARS if os.environ.pop(name, None) is not None]

# --- UI ---
NICEGUI_PORT = int(os.environ.get("FOLK_VOICE_STATION_PORT", "8080"))
# Dev-only typed-input box as a faster loop than talking to a mic every
# time (see docs/architecture.md, ui/app.py section). Off by default so
# the deployed kiosk view stays voice-only.
DEV_TEXT_INPUT = os.environ.get("FOLK_VOICE_STATION_DEV_INPUT", "") == "1"


def ensure_data_dirs() -> None:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
