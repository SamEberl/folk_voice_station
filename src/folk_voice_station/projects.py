"""Project file-juggling: create/list/activate, and pushing a project's
code to the AprilTag it's bound to on the rig.

The filesystem *is* the database here — no project ever exists only in
memory. Every function in this module reads or writes through to disk so
a sidecar restart can pick up exactly where it left off.

Two things a project has, kept deliberately separate:

- *Active* means "the project the voice agent edits". Sidecar-local, set
  by voice, and invisible to the rig.
- Its *tag* is what makes it run: code is bound to a printed AprilTag, and
  Folk runs it only while a camera can see that page (see remote.py).

They used to be the same thing — activating a project mirrored it to
`vs-active.folk`, which the rig ran permanently. In a room where several
people share the projector, that meant whoever spoke last owned the
display until someone intervened.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config, remote

# Directory used as the agent's cwd when no project is active yet (see
# agent.py: "a neutral 'no active project' directory"). Kept under data/
# so it's covered by the same gitignore as everything else generated.
NO_PROJECT_DIR = config.DATA_DIR / "_no-project"

MAIN_FOLK_BOILERPLATE = """\
# {name}
#
# Created by folk_voice_station. Say what you want this project to do
# and the agent will edit this file.

When display /disp/ has width /displayWidth/ height /displayHeight/ {{
    Wish to draw text onto $disp with \\
        x [expr {{$displayWidth / 2.0}}] \\
        y [expr {{$displayHeight / 2.0}}] \\
        text "{name}\\nSay something to get started!" \\
        color white \\
        scale 60
}}
"""


class ProjectError(Exception):
    pass


@dataclass
class ProjectMeta:
    slug: str
    name: str
    created: float
    # The AprilTag this project's code is bound to on the rig, or None if
    # no page has been printed for it yet. A project with no tag has no
    # way to run at all -- that's the point of the model, not a gap.
    tag_id: int | None = None

    @property
    def dir(self) -> Path:
        return project_dir(self.slug)


def slugify(name: str) -> str:
    slug = name.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug or "project"


def _unique_slug(base_slug: str) -> str:
    if not (config.PROJECTS_DIR / base_slug).exists():
        return base_slug
    n = 2
    while (config.PROJECTS_DIR / f"{base_slug}-{n}").exists():
        n += 1
    return f"{base_slug}-{n}"


def project_dir(slug: str) -> Path:
    return config.PROJECTS_DIR / slug


def main_folk_path(slug: str) -> Path:
    return project_dir(slug) / "main.folk"


def meta_path(slug: str) -> Path:
    return project_dir(slug) / "meta.json"


def session_path(slug: str) -> Path:
    return project_dir(slug) / "session.json"


def chat_path(slug: str) -> Path:
    return project_dir(slug) / "chat.jsonl"


def _read_json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.exists() else None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2))


def project_exists(slug: str) -> bool:
    return meta_path(slug).exists()


def load_meta(slug: str) -> ProjectMeta:
    data = _read_json(meta_path(slug))
    # tag_id is absent in metadata written before programs were tag-bound.
    return ProjectMeta(
        slug=data["slug"],
        name=data["name"],
        created=data["created"],
        tag_id=data.get("tag_id"),
    )


def _save_meta(meta: ProjectMeta) -> None:
    _write_json(
        meta_path(meta.slug),
        {
            "name": meta.name,
            "slug": meta.slug,
            "created": meta.created,
            "tag_id": meta.tag_id,
        },
    )


def list_projects() -> list[ProjectMeta]:
    if not config.PROJECTS_DIR.exists():
        return []
    metas = [load_meta(child.name) for child in config.PROJECTS_DIR.iterdir() if project_exists(child.name)]
    return sorted(metas, key=lambda m: m.created)


def create_project(name: str) -> ProjectMeta:
    """Slugify the spoken name, make the directory, seed main.folk,
    write meta.json. Does NOT activate it — call activate_project()
    separately, matching architecture.md's "Create project X" steps.
    """
    config.ensure_data_dirs()
    slug = _unique_slug(slugify(name))
    pdir = project_dir(slug)
    pdir.mkdir(parents=True)
    main_folk_path(slug).write_text(MAIN_FOLK_BOILERPLATE.format(name=name))
    meta = ProjectMeta(slug=slug, name=name, created=time.time())
    _save_meta(meta)
    chat_path(slug).touch()
    return meta


def get_active_slug() -> str | None:
    if not config.ACTIVE_PROJECT_FILE.exists():
        return None
    slug = config.ACTIVE_PROJECT_FILE.read_text().strip()
    return slug or None


def _set_active_slug(slug: str) -> None:
    config.ensure_data_dirs()
    config.ACTIVE_PROJECT_FILE.write_text(slug + "\n")


def sync_program(slug: str) -> None:
    """Push data/projects/<slug>/main.folk to the rig as the code bound to
    this project's AprilTag (see remote.write_program_code).

    Called after every agent edit. The program runs only while its tag is
    on the table, so this is a no-op for anyone in the room who isn't
    holding that page -- unlike the old vs-active.folk mirror, which put
    the active project on the shared projector permanently.

    Raises ProjectError if the project has no tag yet (nothing to bind the
    code to), or remote.RemoteError if the rig is unreachable.
    """
    meta = load_meta(slug)
    if meta.tag_id is None:
        raise ProjectError(
            f"project '{slug}' has no AprilTag yet -- print one with "
            "print_tag_for() before its code can run"
        )
    remote.write_program_code(meta.tag_id, main_folk_path(slug).read_text())


def print_tag_for(slug: str) -> int:
    """Print this project's physical AprilTag page and record its id.

    Call this once per project, at creation: every call mints a new tag
    and a new sheet of paper. Later edits go through sync_program(), which
    rebinds code to the tag that already exists.

    Returns the tag id, which is also persisted to meta.json -- without it
    the project can never run, so a failed print is a hard error here
    rather than something to shrug off.
    """
    meta = load_meta(slug)
    tag_id = remote.print_program(main_folk_path(slug).read_text())
    meta.tag_id = tag_id
    _save_meta(meta)
    return tag_id


def activate_project(slug: str) -> ProjectMeta:
    """Make `slug` the project the agent edits.

    Deliberately does not touch the rig. "Active" now means "the project
    the voice agent is working on", not "the project on the projector" --
    what's on the projector is decided by which tags are physically on the
    table, by whoever put them there.
    """
    if not project_exists(slug):
        raise ProjectError(f"no such project: {slug}")
    _set_active_slug(slug)
    return load_meta(slug)


def agent_cwd(slug: str | None) -> Path:
    """The directory the Agent SDK's Read/Write/Edit tools are scoped
    to: the active project's dir, or a neutral placeholder dir when
    nothing's active (see agent.py's tool-policy section).
    """
    if slug is None:
        NO_PROJECT_DIR.mkdir(parents=True, exist_ok=True)
        return NO_PROJECT_DIR
    return project_dir(slug)


def get_session_id(slug: str) -> str | None:
    data = _read_json(session_path(slug))
    return data.get("agent_session_id") if data else None


def set_session_id(slug: str, session_id: str) -> None:
    _write_json(session_path(slug), {"agent_session_id": session_id})


def append_chat(slug: str, entry: dict[str, Any]) -> None:
    with chat_path(slug).open("a") as f:
        f.write(json.dumps(entry) + "\n")


def read_chat(slug: str) -> list[dict[str, Any]]:
    p = chat_path(slug)
    if not p.exists():
        return []
    lines = p.read_text().splitlines()
    return [json.loads(line) for line in lines if line.strip()]
