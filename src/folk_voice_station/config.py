"""Central configuration: paths, hostname resolution, tunables.

Everything here is a plain module-level value read from the environment
once at import time, so a different deployment (different FOLK_DIR, a GPU
box, a differently-named pedal) only needs different env vars, never a
code change.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path

# Root of this checkout (folk_voice_station/), computed from this file's
# location rather than cwd, so it's correct regardless of where the
# process is launched from.
REPO_ROOT = Path(__file__).resolve().parents[2]

# The Folk checkout this sidecar drives, per docs/architecture.md's
# "Filesystem layout": a sibling directory by default, overridable via
# FOLK_DIR for deployments with a different layout.
FOLK_DIR = Path(os.environ.get("FOLK_DIR", str(REPO_ROOT.parent / "folk"))).resolve()

# Generated state lives under data/ inside this checkout (gitignored).
DATA_DIR = REPO_ROOT / "data"
PROJECTS_DIR = DATA_DIR / "projects"
ACTIVE_PROJECT_FILE = DATA_DIR / "active-project"

# The mirror file Folk's fswatch.folk/boot.folk machinery actually
# watches. Judgment call: which hostname to key user-programs/<hostname>/
# on. Folk's own boot.folk uses Tcl's `[info hostname]` to build this same
# glob (`user-programs/[info hostname]/*.folk`); on Linux both `info
# hostname` and Python's socket.gethostname() are thin wrappers around the
# same gethostname(2) syscall, so this matches what Folk itself resolves
# to on the same machine. Override via FOLK_VOICE_STATION_HOSTNAME if a
# deployment ever needs to point at a different station's directory (e.g.
# testing against another station's checkout).
STATION_HOSTNAME = os.environ.get("FOLK_VOICE_STATION_HOSTNAME", socket.gethostname())

USER_PROGRAMS_DIR = FOLK_DIR / "user-programs" / STATION_HOSTNAME
ACTIVE_FOLK_FILE = USER_PROGRAMS_DIR / "vs-active.folk"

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

# --- UI ---
NICEGUI_PORT = int(os.environ.get("FOLK_VOICE_STATION_PORT", "8080"))
# Dev-only typed-input box as a faster loop than talking to a mic every
# time (see docs/architecture.md, ui/app.py section). Off by default so
# the deployed kiosk view stays voice-only.
DEV_TEXT_INPUT = os.environ.get("FOLK_VOICE_STATION_DEV_INPUT", "") == "1"


def ensure_data_dirs() -> None:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
