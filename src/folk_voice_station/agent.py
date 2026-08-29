"""Claude Agent SDK client + custom tools, per docs/architecture.md's
"agent.py" section.

One AgentRuntime owns "one agent client at a time": a ClaudeSDKClient
whose `cwd` is scoped to the active project's directory. When the active
project changes (via the switch_project/create_project tools below), the
next utterance reconnects the client against the new cwd — the SDK's
Read/Write/Edit tools are scoped to cwd by the SDK itself, so this is
what actually keeps an edit from ever landing in the wrong project's
directory.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SdkMcpTool,
    TextBlock,
    create_sdk_mcp_server,
    tool,
)

from . import config, projects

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


def _build_system_prompt(slug: str | None) -> str:
    if slug:
        meta = projects.load_meta(slug)
        project_line = (
            f'The active project is "{meta.name}" (slug: {meta.slug}). '
            "Its Folk source is ./main.folk in your working directory."
        )
    else:
        project_line = (
            "No project is currently active. Create one with create_project, "
            "or switch to an existing one with switch_project, before editing "
            "any code."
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
            return {
                "content": [
                    {"type": "text", "text": f"Created project '{meta.name}' and switched to it."}
                ]
            }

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
            return {"content": [{"type": "text", "text": f"Switched to project '{target.name}'."}]}

        return [list_projects_tool, create_project_tool, switch_project_tool]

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
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock) and block.text:
                        reply_parts.append(block.text)
                        self._on_event({"type": "agent_text", "text": block.text})
            elif isinstance(message, ResultMessage) and message.session_id and turn_slug:
                projects.set_session_id(turn_slug, message.session_id)

        reply = "".join(reply_parts)

        # A create_project/switch_project tool call may have moved the
        # active project mid-turn; an Edit tool call may have changed
        # main.folk. Re-mirror whatever's active now so Folk picks it up
        # (architecture.md: "sidecar copies the same bytes to
        # vs-active.folk right after the tool call returns").
        active_after = projects.get_active_slug()
        if active_after:
            projects.mirror_active_main_folk(active_after)
            projects.append_chat(active_after, {"role": "agent", "text": reply, "ts": time.time()})

        return reply

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
