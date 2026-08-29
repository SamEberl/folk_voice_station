"""Project file-juggling: create/list/activate, and the copy-on-activate
/ copy-on-edit mirroring into the Folk checkout described in
docs/architecture.md's "Filesystem layout" section.

The filesystem *is* the database here — no project ever exists only in
memory. Every function in this module reads or writes through to disk so
a sidecar restart can pick up exactly where it left off.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config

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
    return ProjectMeta(slug=data["slug"], name=data["name"], created=data["created"])


def _save_meta(meta: ProjectMeta) -> None:
    _write_json(meta_path(meta.slug), {"name": meta.name, "slug": meta.slug, "created": meta.created})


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


def mirror_active_main_folk(slug: str) -> None:
    """Copy data/projects/<slug>/main.folk -> $FOLK_DIR/user-programs/
    <hostname>/vs-active.folk. Called on activation and again after every
    agent edit to the active project's source (see architecture.md's
    "Edit the active project's code" step).
    """
    config.USER_PROGRAMS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(main_folk_path(slug), config.ACTIVE_FOLK_FILE)


def activate_project(slug: str) -> ProjectMeta:
    if not project_exists(slug):
        raise ProjectError(f"no such project: {slug}")
    mirror_active_main_folk(slug)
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
