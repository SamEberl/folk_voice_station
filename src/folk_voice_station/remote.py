"""HTTP client for the live folk-ursprung rig.

Folk's web server (`builtin-programs/web/web.folk`) `eval`s the body of any
POST to `/` directly, unauthenticated -- that's the only API surface it
has, so it's also this module's entire integration point. File content is
never spliced into the Tcl script as a literal (a project's Folk source can
contain braces, `$`, brackets, quotes -- anything that would break naive
string embedding); instead it's base64-encoded in Python and decoded on the
server with `binary decode base64`, which is immune to all of that because
the base64 alphabet has no Tcl-special characters.

Programs are bound to AprilTags, so a project only runs while its printed
page is physically on the table. This station shares a room and a
projector with other people, and the previous approach -- mirroring the
active project to `user-programs/<hostname>/vs-active.folk` -- could not
express that: boot.folk globs that directory once at startup and claims
each file as a running program unconditionally, so whatever the station
last touched stayed on the projector until someone retracted it by hand.
The tag path (`builtin-programs/programs.folk`) is the opposite by
construction:

    When tag /tag/ has detection ... { Claim -keep 100ms tag $tag has a program }

`-keep 100ms` means the claim expires shortly after the camera stops
seeing the tag, which retracts the program code, which stops the program.
Put the page down and it runs; pick it up and it's gone.
"""

from __future__ import annotations

import base64
import time
import urllib.error
import urllib.request

from . import config


class RemoteError(Exception):
    """The folk-ursprung rig was unreachable, or the Tcl it ran raised."""


def _post(tcl_code: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(
        config.URSPRUNG_URL,
        data=tcl_code.encode(),
        headers={"Content-Type": "text/plain"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode(errors="replace")
    except (urllib.error.URLError, TimeoutError) as e:
        raise RemoteError(f"couldn't reach {config.URSPRUNG_URL}: {e}") from e

    # web.folk's POST handler writes exactly this prefix when the eval'd
    # Tcl raises (see handleRead's `on error e { puts -nonewline $chan
    # "Error: $e" }}`).
    if body.startswith("Error:"):
        raise RemoteError(body)
    return body


def check_reachable() -> None:
    """Cheap read-only round-trip, for a startup log line -- doesn't
    block startup on failure (see main.py), just tells the operator the
    rig is unreachable before anyone talks to the agent and hits it for
    real.
    """
    _post("info hostname", timeout=5.0)


def list_program_ids() -> set[int]:
    """Every printed-program id currently on the rig.

    Ids are the AprilTag numbers: print.folk names each printed page
    <id>.folk in the program save directory, and programs.folk loads that
    same file when a camera sees tag <id>. Sidecar files (<id>.meta.folk,
    <id>.pdf, ...) are skipped -- `file rootname` of "26.meta.folk" is
    "26.meta", which isn't an integer.
    """
    out = _post(f"""
        set saveDir "{config.URSPRUNG_PROGRAM_DIR}"
        set ids {{}}
        foreach f [glob -nocomplain -directory $saveDir *.folk] {{
            set t [file rootname [file tail $f]]
            if {{[string is integer -strict $t]}} {{ lappend ids $t }}
        }}
        join $ids " "
    """)
    return {int(tok) for tok in out.split()}


def print_program(code: str) -> int:
    """Print `code` as a new physical AprilTag page and return its tag id.

    Each call mints a new tag and a new printed page, so this is a
    once-per-project operation, not something to run on every edit.

    Printing is driven by `Notify: print code ...`, which is
    fire-and-forget: the POST returns as soon as the notification is
    queued, long before print.folk has picked an id, written the file, or
    discovered the printer is off. So the id is recovered by watching the
    save directory for a file that wasn't there before. That poll is also
    the only way to notice a print that never happened -- the previous
    `except RemoteError` around this could not catch a failure, because
    no failure was ever reported back through the POST.
    """
    before = list_program_ids()
    b64 = base64.b64encode(code.encode()).decode()
    _post(f"Notify: print code [binary decode base64 {{{b64}}}]")

    deadline = time.monotonic() + config.PRINT_TIMEOUT_S
    while time.monotonic() < deadline:
        time.sleep(1.0)
        new_ids = list_program_ids() - before
        if new_ids:
            # Lowest, in case an unrelated print landed in the same window;
            # print.folk allocates ids in increasing order, so ours is the
            # first one to appear after the snapshot.
            return min(new_ids)

    raise RemoteError(
        f"printed no new program within {config.PRINT_TIMEOUT_S:.0f}s -- the rig "
        "accepted the request but nothing reached the save directory (printer "
        "off, out of paper, or no default printer claimed?)"
    )


def write_program_code(tag_id: int, code: str) -> None:
    """Update the code bound to AprilTag `tag_id`, hot-reloading it if the
    tag happens to be on the table right now.

    Two writes, because they cover different moments:

    - `<id>.folk` in the save directory is the durable one. programs.folk
      re-reads it every time a camera picks the tag up, so this is what
      makes the change survive both walking away and a Folk restart.
    - The held `Wish program <id> is replaced with code ...` is what
      boot.folk consults for a program that is *already* running, so an
      edit shows up without lifting and replacing the page.

    Neither write makes the program always-on. boot.folk only runs a
    program while `<id> has program code ...` is claimed, and
    programs.folk only claims that while the tag is actually visible
    (`Claim -keep 100ms tag $tag has a program`) -- so the program still
    stops within ~100ms of the tag leaving the table.
    """
    b64 = base64.b64encode(code.encode()).decode()
    _post(f"""
        set saveDir "{config.URSPRUNG_PROGRAM_DIR}"
        set id {int(tag_id)}
        set code [binary decode base64 {{{b64}}}]
        file mkdir $saveDir
        set fp [open $saveDir/$id.folk w]
        puts -nonewline $fp $code
        close $fp
        Hold! -on folk-voice-station -key [list vs-program $id] \\
            Wish program $id is replaced with code $code editedTime [clock seconds]
    """)


def read_program_code(tag_id: int) -> str:
    """The code currently bound to `tag_id` on the rig, for verification."""
    out = _post(f"""
        set saveDir "{config.URSPRUNG_PROGRAM_DIR}"
        set fp [open $saveDir/{int(tag_id)}.folk r]
        set d [read $fp]
        close $fp
        binary encode base64 $d
    """)
    return base64.b64decode(out.strip()).decode(errors="replace")
