<div align="center">

# STEER-IT

STEER-IT was called steerly. The commands `steerly` and `steerly-gate` still work and run the same code as `steer-it` and `steer-it-gate`, until every caller has moved.

**Shows the coding agent sessions that wait for you, in Claude Code, Codex and GitHub Copilot CLI.**

[![basicly gates](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml/badge.svg)](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml)
[![status: early development](https://img.shields.io/badge/status-early%20development-ea580c)](#early-development)
[![license](https://img.shields.io/github/license/niksavis/STEER-IT)](LICENSE)
</div>

## What is STEER-IT?

STEER-IT is a command line tool. It reads the local sessions of Claude Code, Codex and GitHub Copilot CLI. It lists the sessions that wait for your answer, the sessions that work and the sessions that are idle. You see in one place which session needs you next.

STEER-IT can also start, open and stop sessions, and it keeps a set of short facts that the sessions share.

## Requirements

- Python 3.14 or newer.
- [uv](https://docs.astral.sh/uv/), to install STEER-IT.
- Linux, for Codex and Copilot sessions. STEER-IT shows them on Linux only.
- [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`), to start Codex and Copilot sessions. STEER-IT refuses to start them without it.

## Early development

> [!WARNING]
> Expect breaking changes in any release. STEER-IT has no release yet. Commands and their output can change without notice.

## Quick start

Install STEER-IT from this repository:

```sh
uv tool install git+https://github.com/niksavis/STEER-IT
```

List the sessions that wait for you:

```sh
steer-it needs
```

## The five groups of `steer-it needs`

`steer-it needs` shows five groups. Each group shows the newest session first.

| Group | Sessions in it |
| --- | --- |
| WAITS FOR YOU | Running sessions with an open prompt, and the kind of prompt |
| WORKS, OR WAITS FOR YOU | Running Codex and Copilot sessions in the middle of a turn. Their files do not always show that they wait |
| WORKS | Running Codex and Copilot sessions that work, when the Herdr terminal reports it |
| IDLE | Running sessions that ended their turn, with the last line of their last message |
| NO LONGER RUNS | Claude Code background sessions whose process ended while they waited for you, or while they held a task that they saved with `steer-it state set` |

`steer-it needs --json` prints the same list as one JSON object for another program.

## `steer-it`

`steer-it` alone opens the cockpit of `steer-it watch` on your workspace. Run it once inside the workspace. After that it works from any folder, because STEER-IT remembers the last workspace. It also starts the STEER-IT server when none runs, and says so on the screen. Without a terminal it prints the usage.

```sh
steer-it
```

## `steer-it watch`

`steer-it watch` shows the sessions in the whole terminal and keeps them current. The sessions that wait for you come first. The other sessions come by project, with its goal of today. Each row keeps its number until you close `steer-it watch`. Press an arrow key or type a number to select a row. Press Enter to open the selected session. With the mouse, click a row to select it and click it twice to open it. The wheel moves the selection, and a click on a key at the bottom presses that key. `t` gives the mouse back to the terminal, so that you can mark text. The area below the list names the way back. The area below the list shows the selected session in full. The bottom line names each key that works now. It needs a terminal.

```sh
steer-it watch
```

## The Claude Code hook

`steer-it hook` is a PermissionRequest hook for Claude Code. With the hook, `steer-it needs` also shows what a Claude Code session asks permission for. The hook records the tool name and at most 200 characters of the request. It never allows or denies anything. It works on Linux only.

Add it to your Claude Code settings. Set `"async": true`, so that the prompt does not wait for the hook:

```json
{
  "hooks": {
    "PermissionRequest": [
      {
        "hooks": [
          { "type": "command", "command": "steer-it hook", "async": true }
        ]
      }
    ]
  }
}
```

## Documentation

| Page | For |
| --- | --- |
| [docs/usage.md](docs/usage.md) | Every command, its options and its limits |
| [docs/version-1.md](docs/version-1.md) | The goal of version 1 and its five success tests |
| [docs/design.md](docs/design.md) | The design and its decisions |

## Contributing

Open a GitHub issue for a bug or an idea. Run the tests with:

```sh
PYTHONPATH=src python3 -B -m unittest discover tests
```

## License

Released under the [MIT License](LICENSE).
