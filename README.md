# STEER-IT! One cockpit for your coding agents

**One terminal cockpit for coding agents.** Find the session that needs you, type a reply and return to the list with `F12`. It works with Claude Code, Codex and GitHub Copilot CLI today.

[![The STEER-IT front page shows that payments asks a question. The payments tab is docked for a reply, two tests pass, then the goals and tasks, two tabs and the New session dialog follow.](docs/cockpit.gif)](https://niksavis.github.io/STEER-IT/#demo)

**What you're seeing** · We recorded the STEER-IT terminal in tmux with invented projects, tasks and usage numbers. Local scripts stand in for the agents. “Run it.” runs a small example test. The recording ends after we choose Copilot in the New session dialog and cancel it.

[Inspect the stills](https://niksavis.github.io/STEER-IT/#demo) · [Set up the cockpit](docs/guide.md) · [Command reference](docs/usage.md)

## Try it

With Git, Python 3.14 or newer and [uv](https://docs.astral.sh/uv/), install STEER-IT and check which sessions need you.

```sh
uv tool install --compile-bytecode https://github.com/niksavis/STEER-IT/releases/download/v0.0.6/steer_it-0.0.6-py3-none-any.whl
steer needs
```

To install a newer version while your sessions run, see [Update STEER-IT](docs/usage.md#update-steer-it).

STEER-IT is free under the MIT license. Install and sign in to the coding tools you want to use. Their providers may charge you. Codex and Copilot require Linux and bubblewrap. Tabs require tmux 3.2 or newer.

```sh
sudo apt install bubblewrap tmux     # Debian, Ubuntu
sudo dnf install bubblewrap tmux     # Fedora
sudo pacman -S bubblewrap tmux       # Arch
```

## Run several sessions

[Set up a workspace](docs/guide.md#start-your-first-session) once. From that folder, run `steer`. Each session gets a tab, and for that you need tmux 3.2 or newer. `steer --plain` opens the cockpit without tabs and without tmux.

- Press `s` to start a session. Choose a project, tool, model and effort. Press `Ctrl+R` for the role and tracker record.
- Type the number of a session to select it, also when it shows `? asks`. Press `w` to go to one that cannot go on without you. Press `Tab` to type into its tab or `Enter` to open it full screen.
- Press `F9` or `F10` to switch tabs. Press `h` to show idle Codex helpers or `l` to look at the screen of a session.
- Press `F12` to return to the front page. Press `q` there to leave the cockpit. Your hosted sessions keep running.

After a restart of the computer, run `steer`: the tabs open again in their old order and go on with their saved conversations. Work that ran at that moment is gone, and Codex tabs open read-only. See [tabs after a restart](docs/usage.md#tabs-after-a-restart).

If a session shows `no signal`, open its tab to check. The tool has not reported whether it needs you.

**Before starting workers**, check the [permission defaults](docs/guide.md#before-you-start). Codex and Copilot start with limited access and ask you for more. STEER-IT also hides most of your home folder from them, such as SSH keys, saved passwords and other projects. It prevents accidental reading, not deliberate reading. Files on other disks, the variables of your terminal and a running SSH agent [stay open](docs/session-view.md#what-stays-open). You choose full access per session.

## One goal across projects

**Today** STEER-IT brings an Orchestrator and an Overseer. The Orchestrator directs the work in your projects, and the Overseer watches how it runs. You install nothing else for them. From a folder outside any Git repository:

```sh
steer workspace init mission
cd mission
claude     # once: sign in and trust the folder, then type /exit
steer start Orchestrator --role orchestrator
steer start Overseer --role overseer
steer attach Orchestrator
```

Then tell the Orchestrator what you want. In a folder that you have not trusted, Claude Code refuses both starts with `Workspace not trusted`. Both roles run in the background, also when you close the window. `steer stop Orchestrator` and `steer stop Overseer` end them. [Roles](docs/roles.md) explains both roles and the worker, and how to choose the tool and the model. In the cockpit, press `b` to see goals and tasks.

**What we're building** starts with a goal like “Two clicks on Pay must produce one charge.”

1. Pick a tool to act as Orchestrator. It assigns the button fix to one worker and the payment retry to another.
2. If a worker reaches its limit, a replacement gets the failing test, the changes and the next step from the shared tracker.
3. An independent Overseer checks both fixes and tries the original double click. You see the evidence and decide whether to ship.

The [cross-tool workflow](docs/design/metaharness.md) is in development. The recording above shows the cockpit you can use today.

## Privacy

STEER-IT has no telemetry. Press `a` to let it read agent conversations on this machine, or `n` to decline the first time it asks. A hosted tab can still show what is on its terminal screen. See [what it reads and writes](docs/guide.md#privacy).

## Early development

> [!WARNING]
> STEER-IT is in early development. Commands and their output can change between [releases](https://github.com/niksavis/STEER-IT/releases).

Run `steer` or `steer-it`. Existing hooks can still call `steerly`, `steerly-gate`, and `python -I -m steerly.shadow`.

On first use, STEER-IT moves the old state and configuration folders to `steer-it` when the destination is free. If both folders exist, the new folder takes precedence. While an approval server of the version before the new name still runs, Codex and Copilot do not start: stop that server first. Existing workspaces and session lists still open under their old names.

## Documentation

| Page | For |
| --- | --- |
| [docs/guide.md](docs/guide.md) | Privacy in full, `steer needs`, `steer watch` and the Claude Code hook |
| [docs/roles.md](docs/roles.md) | The Orchestrator, the Overseer and the worker: start them and choose their settings |
| [docs/goals.md](docs/goals.md) | The goal of a project for today, and how you confirm it |
| [docs/tracker.md](docs/tracker.md) | The tracker that comes with STEER-IT |
| [docs/usage.md](docs/usage.md) | Every command, its options and its limits |
| [docs/session-view.md](docs/session-view.md) | What a Codex or Copilot session sees, what stays open, and what to do when STEER-IT refuses a start |
| [docs/version-1.md](docs/version-1.md) | The goal of version 1 and its success tests |
| [docs/design.md](docs/design.md) | The design and its decisions |

## Contributing

Open a GitHub issue for a bug or an idea. Run the tests with:

```sh
PYTHONPATH=src python3 -B scripts/run_tests.py
```

This runs each test file in its own process. For one file, use `PYTHONPATH=src python3 -B -m unittest tests.test_NAME`. The tests get throwaway state and runtime folders. A test that reaches for your real ones fails at once.

[docs/pack.md](docs/pack.md) says how the skills and agents that STEER-IT brings are made and checked.

## License

Released under the [MIT License](LICENSE).
