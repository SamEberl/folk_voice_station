# Voice-driven Folk coding station (common room)

## The deliverable

A station, permanently mounted in the common room, where people can
create and use Folk applications with minimal friction — ideally zero
mouse/keyboard, just voice.

## Physical setup

- Projector + camera (the usual Folk tabletop rig).
- A push-to-talk button or foot pedal.
- A microphone.
- A second monitor for the chat/text (see "Display" below).

## Interaction loop

1. Someone presses/holds the button and talks into the mic.
2. Speech-to-text transcribes it.
3. Transcript goes to a Claude agent as a prompt.
4. The agent can switch which project is active ("switch to project
   XYZ") and/or modify the currently active project's Folk code
   ("I want it to do ABC").
5. The projector shows the running Folk application (this is the main
   thing on display) plus the conversation (user text + agent
   replies) somewhere visible.

Push-to-talk (not toggle-to-talk).

## Usage pattern

- Usage is **sequential**, not concurrent — one project is "active" at
  a time. A group might gather and work on one thing together for
  ~30 min, then leave; later someone else comes and works alone on
  their own project for ~2h.
- **No identity/auth system, no gating.** Anyone can modify any
  project. We assume everyone present is nice and collaborative — this
  is a trust-based communal tool, not a permissioned multi-user system.
- The goal isn't to prevent people from touching each other's
  projects — it's to make it **easy to know what you're currently
  affecting**, so accidental cross-project edits don't happen by
  mistake. E.g., if someone's speech seems to reference a different
  project than the one currently active, it'd be good for the agent to
  flag that ("did you mean to switch to project X?") rather than
  silently guessing — but without requiring manual intervention during
  normal operation. Walking up and saying "create this project" and
  getting going with zero mouse/keyboard should just work.
- Projects must **persist** across sessions (days, weeks) — the
  station is permanently mounted, so someone can return later and
  resume a project by name.
- When noone is at the mic the last active program should just keep
  running for people to play with
- Naming of projects is free form (maybe put a name to the project to resolve collisions)
- The number of coexisting projects could be in the range of 0 - 1000. The higher end
  would probably mean people where playing around a lot and created throw-away prototypes.
  But it might happen. Realistically I would guess 10-30.
- The projects should be retained indefinitely. Maybe just separate folders on disc.

## Display

Chat/transcript goes on a **second monitor**, positioned next to the
mic — keeps it out of the way while playing with the Folk app, but
still always visible right where you're talking. (Considered and
rejected: a split screen, ~80% running Folk app / ~20% chat transcript,
on the same display as the projector.)
