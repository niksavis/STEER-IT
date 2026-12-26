# STEER-IT! One cockpit for your coding agents

**One terminal cockpit for coding agents.** Find the session that needs you, type a reply and return to the list with `F12`. It works with Claude Code, Codex and GitHub Copilot CLI today.

[![latest release](https://img.shields.io/github/v/release/niksavis/STEER-IT?label=release)](https://github.com/niksavis/STEER-IT/releases/latest)
[![build of main](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml/badge.svg?branch=main)](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml?query=branch%3Amain)
[![python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![license MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[![The STEER-IT front page shows that payments asks a question. The payments tab is docked for a reply, two tests pass, then the goals and tasks, two tabs and the New session dialog follow.](docs/cockpit.gif)](https://niksavis.github.io/STEER-IT/#demo)

*A staged demo: the projects, tasks and usage numbers are invented, and scripts stand in for the agents.*

## What you can do with it

- See your sessions of all three tools in one list, and which one waits for you.
- Start a session in any of your projects and answer it without leaving the list.
- Close the cockpit while the sessions in its tabs keep running. After a restart of the computer, the tabs open again with their conversations.
- Let an Orchestrator direct the work in several projects while an Overseer watches it. Both run in Claude Code today.

STEER-IT is in early development: commands and their output can change between [releases](https://github.com/niksavis/STEER-IT/releases).

## Install

You need Git, Python 3.14 or newer, [uv](https://docs.astral.sh/uv/) and at least one of the three coding tools, signed in. Tabs need tmux 3.2 or newer. Codex and Copilot need Linux and bubblewrap.

```sh
sudo apt install bubblewrap tmux     # Debian, Ubuntu
sudo dnf install bubblewrap tmux     # Fedora
sudo pacman -S bubblewrap tmux       # Arch
```

```sh
uv tool install --compile-bytecode https://github.com/niksavis/STEER-IT/releases/download/v0.0.7/steer_it-0.0.7-py3-none-any.whl
```

If your terminal then does not find `steer`, run `uv tool update-shell` and open a new terminal.

## Quick start

1. Run `steer setup FOLDER`. FOLDER is the folder that holds your Git projects. STEER-IT checks your tools, shows what it wants to write there and asks first.
2. For Claude Code, run the lines that it prints in a second terminal. They open `claude` once in each folder: answer that you trust the folder, then type `/exit`.
3. Press `Enter` in the first terminal. The cockpit opens and asks once if it may show what each agent is doing: press `a` for yes or `n` for no. Later, `steer` opens the cockpit again.
4. Press `s`, choose the project and the tool, type a first message and press `Enter`. Your first session runs.

| Key | What it does |
| --- | --- |
| `s` | Start a session |
| `Tab` | Type into the selected session |
| `F12` | Go back to the list |
| `q` | Leave the cockpit. The sessions in the tabs keep running |

**Before you start Codex or Copilot:** STEER-IT hides most of your home folder from them, but [some files stay open](docs/session-view.md#what-stays-open).

[Guide](docs/guide.md) · [Commands](docs/usage.md) · [Roles](docs/roles.md) · [Contributing](CONTRIBUTING.md)

## License

[MIT](LICENSE)
