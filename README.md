<div align="center">

# STEER-IT

**One cockpit for all your coding agent sessions: Claude Code, Codex and GitHub Copilot CLI.**

[![basicly gates](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml/badge.svg)](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml)
[![status: early development](https://img.shields.io/badge/status-early%20development-ea580c)](#early-development)
[![license](https://img.shields.io/github/license/niksavis/STEER-IT)](LICENSE)
</div>

STEER-IT shows every agent session on your computer in one terminal: which ones wait for you, which ones work and which ones are idle. You start, watch, type into and stop each session from the same screen, and switch between them like tabs.

## The cockpit

Run `steer --host` in your workspace. The cockpit lists your sessions. Each session that you start from the cockpit, or open with `Enter`, gets a tab of its own.

| Key | What it does |
| --- | --- |
| `↑` `↓` | Select a session |
| `Tab` | Type into the selected session right here, in the lower part of the cockpit. Move the selection to switch to another session. Works for a session that has a tab |
| `Enter` | Show the selected session full screen. A Claude Code background session gets a tab first |
| `F12` | From a session you type into, back to the list. Otherwise, switch between the cockpit and the last session shown |
| `F9` `F10`, `1` to `9` | The previous or next tab, or tab 1 to 9 |
| `s` | Start a session: Claude Code, Codex or Copilot |
| `x` or `Del` | Stop the selected session |
| `b` | Goals and tasks of the workspace |
| `a` | Show or stop showing what each agent is doing. See [Privacy](#privacy) |
| `t` | Give the mouse back to the terminal, to mark text |
| `q` | Quit the cockpit. With `--host`, the sessions keep running, and `steer --host` brings them back |

The bottom line of the cockpit always names the keys that work at that moment. A mouse click selects a row, a double click opens it, and a click on a tab shows it.

## Install

You need Python 3.14 or newer and [uv](https://docs.astral.sh/uv/). `steer --host` needs tmux 3.2 or newer, and `steer workspace init` needs `basicly-tracker`, the tracker of basicly. Codex and Copilot sessions are shown on Linux only, and starting them needs [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`).

```sh
uv tool install git+https://github.com/niksavis/STEER-IT
```

## Get started

1. Go to the folder of your workspace and make it a STEER-IT workspace:

   ```sh
   steer workspace init
   ```

2. Open the cockpit:

   ```sh
   steer --host
   ```

3. Press `s` to start a session in a new tab. Select it and press `Tab` to type into it without leaving the list.

`steer` alone opens the cockpit in the terminal you are in, without tabs. `steer needs` prints the sessions that wait for you and exits.

## Privacy

STEER-IT sends nothing over the internet. It has no telemetry and no server on the internet, and it never reads a password, a token or a login file. It opens the conversation files of an agent only after you press `a` or run `steer activity on`, and `a` or `steer activity off` turns that off again. The [user guide](docs/guide.md#privacy) lists every file that STEER-IT reads and writes, and how to remove all of its data.

## Early development

> [!WARNING]
> Expect breaking changes in any release. STEER-IT has no release yet. Commands and their output can change without notice.

Run `steer` or `steer-it`. Existing hooks can still call `steerly`, `steerly-gate`, and `python -I -m steerly.shadow`.

On first use, STEER-IT moves the old state and configuration folders to `steer-it` when the destination is free. If both folders exist, the new folder takes precedence. Existing workspaces and session lists still open under their old names.

## Documentation

| Page | For |
| --- | --- |
| [docs/guide.md](docs/guide.md) | Privacy in full, `steer needs`, `steer watch` and the Claude Code hook |
| [docs/usage.md](docs/usage.md) | Every command, its options and its limits |
| [docs/version-1.md](docs/version-1.md) | The goal of version 1 and its success tests |
| [docs/design.md](docs/design.md) | The design and its decisions |

## Contributing

Open a GitHub issue for a bug or an idea. Run the tests with:

```sh
PYTHONPATH=src python3 -B -m unittest discover tests
```

## License

Released under the [MIT License](LICENSE).
