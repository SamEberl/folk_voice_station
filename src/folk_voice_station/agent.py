"""Claude Agent SDK client + custom tools, per docs/architecture.md's
"agent.py" section.

One AgentRuntime owns "one agent client at a time": a ClaudeSDKClient
whose `cwd` is scoped to the active project's directory. When the active
project changes (via the switch_project/create_project tools below), the
next utterance reconnects the client against the new cwd.

That cwd is a convenience, not a boundary: the SDK's builtin Write/Edit
accept absolute paths and `../` escapes, so cwd alone does not keep an
edit inside the right project — `_guard_write_path` below is what
actually enforces that. Nor does cwd track the active project *within* a
turn: a turn that starts with no project active and then calls
create_project keeps the cwd it connected with until the next utterance.
Everything the agent is told about where to write is therefore an
absolute path (see `_build_system_prompt` and the tool results), never
"./main.folk".
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    SdkMcpTool,
    TextBlock,
    create_sdk_mcp_server,
    tool,
)

from . import config, projects, remote

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "folk_voice_station"

# Tool policy (architecture.md's "agent.py" section, a deliberate
# trust-boundary call): Read/Write/Edit only, scoped to cwd by the SDK
# itself. `tools=` restricts the base set so Bash and everything else is
# unavailable outright, not merely unapproved -- and everything that
# remains is pre-approved via `allowed_tools` since there's no human
# present to click through a permission prompt on an unattended station.
BUILTIN_TOOLS = ["Read", "Write", "Edit"]


def _mcp_tool_name(name: str) -> str:
    return f"mcp__{MCP_SERVER_NAME}__{name}"


def _resolve_project(name_or_slug: str) -> projects.ProjectMeta | None:
    candidates = projects.list_projects()
    slug = projects.slugify(name_or_slug)  # idempotent, so this also covers an already-slugified match
    for meta in candidates:
        if meta.slug == slug:
            return meta
    for meta in candidates:
        if meta.name.strip().lower() == name_or_slug.strip().lower():
            return meta
    return None


# Folk drawing rules, verified against the live rig's own handlers
# (builtin-programs/draw/*.folk). Every one of these is here because
# getting it wrong produces a *silent* failure -- an unmatched Wish is a
# no-op, so the projector just stays blank with nothing logged anywhere.
# That already happened once: an agent wrote `Wish to draw a circle with
# center ...`, omitting `onto $disp`, and nothing ever rendered.
FOLK_DRAWING_GUIDE = """\
Drawing in Folk (get these exactly right -- a malformed Wish matches no \
handler and silently draws nothing, with no error anywhere):

- Every draw wish names the surface it draws onto:
      Wish to draw <thing> onto $surface with <options>
  Omitting `onto $surface` is the most common cause of a blank projection.
- Get the display surface and its size with:
      When display /disp/ has width /w/ height /h/ { ... }
- Animate by conjoining the clock with `&`, and use $disp as the surface:
      When the clock time is /t/ & display /disp/ has width /w/ height /h/ {
          set x [expr {$w / 2.0 + 300 * sin($t)}]
          Wish to draw a circle onto $disp with \\
              center [list $x [expr {$h / 2.0}]] radius 60 color red filled true
      }
- Shapes: circle, text, line, dashed line, curve, arc, polygon, quad, \
triangle, image, AprilTag.
- circle options: center (a [list $x $y]) or x/y, radius, color, filled, thickness.
- text options: x, y, text, color, scale.
"""


def _build_system_prompt(slug: str | None) -> str:
    if slug:
        meta = projects.load_meta(slug)
        # The absolute path, not "./main.folk": the tools below can move
        # the active project mid-turn, after which the client's cwd is
        # stale until the next reconnect, so a cwd-relative instruction
        # would point at the wrong project for the rest of the turn.
        project_line = (
            f'The active project is "{meta.name}" (slug: {meta.slug}). '
            f"Its Folk source is exactly this file:\n    {projects.main_folk_path(slug)}\n"
            "Read and edit that absolute path. Never write outside its directory -- "
            "only files in there are mirrored to the Folk rig, so an edit anywhere "
            "else is silently discarded."
        )
    else:
        project_line = (
            "No project is currently active. Create one with create_project, "
            "or switch to an existing one with switch_project, before editing "
            "any code. Both tools return the absolute path of that project's "
            "main.folk in their result -- write to that exact path. Do not "
            "guess a project path, and do not assume it is under your current "
            "working directory (it is not)."
        )

    return f"""You are the coding agent for folk_voice_station, a voice-driven \
communal Folk programming station in a shared room. People speak requests \
through a push-to-talk mic; what you receive is a speech-to-text \
transcript, so expect occasional mis-transcriptions of names.

{project_line}

Folk is a Tcl-flavored reactive/Datalog language (Claim/Wish/When \
statements over a shared tuple space) -- the file you edit, main.folk, is \
Folk source, not Python. Keep changes minimal and focused on what was \
asked; the file is hot-reloaded onto a shared projector moments after you \
save it, so working code matters more than style.

This is a shared, unauthenticated machine with no login -- anyone in the \
room can be talking to you, and other projects exist beside this one. If a \
request seems to reference a different project than the one currently \
active, say so and ask which project they mean in your reply, rather than \
guessing or calling switch_project on a hunch. Only call switch_project \
when someone clearly names a project switch ("switch to...", "open...", \
"let's work on..."). Only call create_project when someone clearly wants a \
new, distinct project.

{FOLK_DRAWING_GUIDE}
Keep replies short -- they're read off a small transcript screen next to \
the mic, not a chat window.
"""


class AgentRuntime:
    """Owns the single live ClaudeSDKClient and the custom project tools.

    `on_event` is called synchronously from whatever asyncio loop drives
    this runtime (see main.py) with small dicts describing things worth
    showing in the UI: {"type": "agent_text", "text": ...} or
    {"type": "project_switched", "slug": ...}. Cross-thread delivery to
    NiceGUI is main.py's job, not this module's (see "Concurrency model"
    in architecture.md).
    """

    def __init__(self, on_event: Callable[[dict[str, Any]], None] | None = None):
        self._on_event = on_event or (lambda event: None)
        self._client: ClaudeSDKClient | None = None
        self._client_slug: str | None = None
        self._mcp_server = create_sdk_mcp_server(
            name=MCP_SERVER_NAME, tools=self._build_tools()
        )

    def _build_tools(self) -> list[SdkMcpTool[Any]]:
        @tool("list_projects", "List every Folk project that exists, noting which one (if any) is currently active.", {})
        async def list_projects_tool(_args: dict[str, Any]) -> dict[str, Any]:
            metas = projects.list_projects()
            active = projects.get_active_slug()
            if not metas:
                text = "No projects exist yet."
            else:
                text = "\n".join(
                    f"- {m.name} (slug: {m.slug})" + (" [ACTIVE]" if m.slug == active else "")
                    for m in metas
                )
            return {"content": [{"type": "text", "text": text}]}

        @tool(
            "create_project",
            "Create a brand-new Folk project with the given free-form spoken name, seed it with starter code, and make it the active project. Use only when the person clearly wants something new and distinct from any existing project.",
            {"name": str},
        )
        async def create_project_tool(args: dict[str, Any]) -> dict[str, Any]:
            meta = projects.create_project(args["name"])
            projects.activate_project(meta.slug)
            self._on_event({"type": "project_switched", "slug": meta.slug, "name": meta.name})
            # The absolute path matters: this tool call typically happens
            # mid-turn, while the client's cwd still points at wherever
            # the turn started (often the no-project dir). Handing back
            # the real path is what stops the agent from guessing one.
            text = (
                f"Created project '{meta.name}' and switched to it. "
                f"Its Folk source is exactly this file:\n    {projects.main_folk_path(meta.slug)}\n"
                "Edit that absolute path -- it currently holds placeholder "
                "starter code, so replace it with what was actually asked for."
            )
            # The tag is the only way this project can ever run, so a
            # failed print is worth saying out loud rather than swallowing
            # (it used to be best-effort, back when the project also went
            # onto the projector permanently via vs-active.folk).
            try:
                tag_id = projects.print_tag_for(meta.slug)
                text += (
                    f" Printing its AprilTag (#{tag_id}) -- put that page on the "
                    "table to run it, take it away to stop it."
                )
            except remote.RemoteError as e:
                text += (
                    f" WARNING: couldn't print its AprilTag ({e}), so there's no "
                    "way to run it yet -- tell the person to check the printer."
                )
            return {"content": [{"type": "text", "text": text}]}

        @tool(
            "switch_project",
            "Switch the active project to an existing one, matched by its spoken name or slug. Fails if no project matches.",
            {"name": str},
        )
        async def switch_project_tool(args: dict[str, Any]) -> dict[str, Any]:
            target = _resolve_project(args["name"])
            if target is None:
                return {
                    "content": [
                        {"type": "text", "text": f"No existing project matches '{args['name']}'."}
                    ],
                    "is_error": True,
                }
            projects.activate_project(target.slug)
            self._on_event({"type": "project_switched", "slug": target.slug, "name": target.name})
            return {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"Switched to project '{target.name}'. "
                            f"Its Folk source is exactly this file:\n    "
                            f"{projects.main_folk_path(target.slug)}\n"
                            "Edit that absolute path."
                        ),
                    }
                ]
            }

        return [list_projects_tool, create_project_tool, switch_project_tool]

    async def _guard_write_path(
        self, input_data: dict[str, Any], _tool_use_id: str | None, _context: Any
    ) -> dict[str, Any]:
        """PreToolUse guard keeping Write/Edit inside the active project.

        This module used to claim the SDK's cwd scoping was "what actually
        keeps an edit from ever landing in the wrong project's directory".
        It isn't: the builtin Write accepts any path, inside cwd or not.
        A turn that started with no project active, created one mid-turn,
        and then wrote its code to a guessed sibling of the no-project cwd
        produced exactly that failure -- the file landed outside
        data/projects/, was never mirrored, and the rig kept showing the
        placeholder with nothing logged as wrong.

        So this hook is the real boundary. It re-reads the active project
        on every call rather than closing over one: create_project and
        switch_project can move the target mid-turn, and the client's own
        cwd can't follow until the next reconnect. A denial hands back the
        path the agent should have used, which turns a silent
        write-into-the-void into an immediate, self-correcting error.
        """
        if input_data.get("tool_name") not in ("Write", "Edit"):
            return {}
        raw_path = (input_data.get("tool_input") or {}).get("file_path")
        if not raw_path:
            return {}

        # A relative path from the agent resolves against the *client's*
        # cwd (where the turn connected), not this process's cwd.
        target = Path(raw_path)
        if not target.is_absolute():
            target = projects.agent_cwd(self._client_slug) / target
        target = target.resolve()

        active_slug = projects.get_active_slug()
        allowed = projects.agent_cwd(active_slug).resolve()
        if target == allowed or allowed in target.parents:
            return {}

        logger.warning("agent: blocked write outside active project: %s", target)
        if active_slug is None:
            reason = (
                f"{target} is not writable: no project is active yet. Call "
                "create_project or switch_project first, then write to the "
                "absolute main.folk path it returns."
            )
        else:
            reason = (
                f"{target} is outside the active project '{active_slug}', so "
                "nothing written there would ever reach the Folk rig. Write to "
                f"{projects.main_folk_path(active_slug)} instead."
            )
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    async def _ensure_client(self, slug: str | None) -> ClaudeSDKClient:
        if self._client is not None and self._client_slug == slug:
            return self._client

        if self._client is not None:
            await self._client.disconnect()
            self._client = None

        cwd = projects.agent_cwd(slug)
        resume = projects.get_session_id(slug) if slug else None
        options = ClaudeAgentOptions(
            cwd=str(cwd),
            model=config.CLAUDE_MODEL,
            tools=BUILTIN_TOOLS,
            allowed_tools=[
                *BUILTIN_TOOLS,
                _mcp_tool_name("list_projects"),
                _mcp_tool_name("create_project"),
                _mcp_tool_name("switch_project"),
            ],
            mcp_servers={MCP_SERVER_NAME: self._mcp_server},
            system_prompt=_build_system_prompt(slug),
            resume=resume,
            # A PreToolUse hook rather than can_use_tool: everything here
            # is pre-approved via allowed_tools (no human is present to
            # answer a prompt), and pre-approval short-circuits the
            # permission callback -- hooks still run.
            hooks={
                "PreToolUse": [
                    HookMatcher(matcher="Write|Edit", hooks=[self._guard_write_path])
                ]
            },
        )
        client = ClaudeSDKClient(options=options)
        await client.connect()
        self._client = client
        self._client_slug = slug
        logger.info("agent: connected, cwd=%s resume=%s", cwd, resume)
        return client

    async def handle_utterance(self, text: str) -> str:
        """Runs one full turn: send `text`, collect the reply, persist
        the session id and chat log, and re-mirror main.folk if the
        active project's code changed during the turn.
        """
        slug_before = projects.get_active_slug()
        if slug_before:
            projects.append_chat(slug_before, {"role": "user", "text": text, "ts": time.time()})

        client = await self._ensure_client(slug_before)
        turn_slug = self._client_slug

        await client.query(text)
        reply_parts: list[str] = []
        session_id: str | None = None
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock) and block.text:
                        reply_parts.append(block.text)
                        self._on_event({"type": "agent_text", "text": block.text})
            elif isinstance(message, ResultMessage) and message.session_id:
                session_id = message.session_id

        reply = "".join(reply_parts)

        # A create_project/switch_project tool call may have moved the
        # active project mid-turn; an Edit tool call may have changed
        # main.folk. Push whatever's active now to its AprilTag, so the
        # change is live if that page is on the table and waiting on disk
        # if it isn't.
        active_after = projects.get_active_slug()

        # Persist the session against the project the conversation belongs
        # to. Normally that's the project the turn connected with; when the
        # turn began with nothing active and created a project mid-turn,
        # `turn_slug` is None and the conversation belongs to the project
        # that now exists -- previously that session id was dropped, so the
        # follow-up ("make it blue") started from a blank context.
        session_owner = turn_slug or active_after
        if session_id and session_owner:
            projects.set_session_id(session_owner, session_id)

        if active_after:
            # A project with no tag yet (its print failed) simply has
            # nowhere to push code to; that was already reported to the
            # room when create_project ran, so don't fail the turn over it.
            try:
                projects.sync_program(active_after)
            except projects.ProjectError as e:
                logger.warning("agent: not syncing %s: %s", active_after, e)
            projects.append_chat(active_after, {"role": "agent", "text": reply, "ts": time.time()})

        return reply

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
