# folk_voice_station

Voice-driven coding sidecar for the Folk common-room station: push-to-talk
mic input → speech-to-text → a Claude coding agent that creates/edits/
switches between Folk projects, plus a transcript UI for a second monitor.

Runs alongside a separate checkout of
[Folk](https://github.com/FolkComputer/folk) and drives it entirely by
reading/writing files in that checkout — no network calls between the two.

## Docs

- [`docs/requirements.md`](docs/requirements.md) — the requirements/spec for
  the station.
- [`docs/architecture.md`](docs/architecture.md) — the technical plan:
  architecture, filesystem layout, module breakdown, build order.

## Status

Not yet implemented — see `docs/architecture.md` for the build order.
