# STEER-IT

**One terminal for Claude Code, Codex and GitHub Copilot CLI.** See who needs you, type into a session and return to the whole list with `F12`.

[![A session asks whether to remove a rubber duck. You press Tab and reply, “Keep it. That's the pilot.” F12 returns to the list.](docs/cockpit.gif)](https://niksavis.github.io/STEER-IT/)

[Try the interactive demo](https://niksavis.github.io/STEER-IT/#demo) · [Set up the cockpit](docs/guide.md) · [Command reference](docs/usage.md)

The animation uses the STEER-IT session list with fictional projects and a scripted reply. No real conversations appear.

## Try it

With Git, Python 3.14 or newer and [uv](https://docs.astral.sh/uv/), install the development version and check which sessions need you.

```sh
uv tool install git+https://github.com/niksavis/STEER-IT
steer needs
```

STEER-IT is free under the MIT license. Install and sign in to the coding tools you want to use. Their providers may charge you. Codex and Copilot support requires Linux.

## Run several sessions

[Set up a workspace](docs/guide.md#start-your-first-session) once. From that folder, run `steer --host` for tabs. You need tmux 3.2 or newer. Plain `steer` opens the cockpit without tabs.

- Press `s` to start a session. Choose a project and a tool.
- Use `↑` and `↓` to select a session. Press `Tab` to type into its tab or `Enter` to open it full screen.
- Press `F12` to return to the list. Press `q` there to leave the cockpit. Your hosted sessions keep running.

**Before starting workers**, check the [permission defaults](docs/guide.md#before-you-start). Codex starts with full access by default. Copilot normally starts with Allow All.

## Where this is going

You give the team a goal. One Orchestrator coordinates the workers across projects. An Overseer checks the results and looks for repeated failures. You decide what to approve.

Today you can [track a goal and prepare a handover](docs/guide.md#coordinate-work-across-projects). We are still building [coordination across tools](docs/design/metaharness.md).

## Privacy

STEER-IT has no telemetry. Press `a` to let it read agent conversations on this machine, or `n` to decline the first time it asks. A hosted tab can still show what is on its terminal screen. See [what it reads and writes](docs/guide.md#privacy).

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
