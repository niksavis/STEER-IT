<div align="center">

# STEER-IT

The command is `steer`. The older commands `steer-it` and `steerly` still work and run the same program. The gate commands `steer-it-gate` and `steerly-gate` do not change.

**Shows the coding agent sessions that wait for you, in Claude Code, Codex and GitHub Copilot CLI.**

[![basicly gates](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml/badge.svg)](https://github.com/niksavis/STEER-IT/actions/workflows/basicly-gates.yml)
[![status: early development](https://img.shields.io/badge/status-early%20development-ea580c)](#early-development)
[![license](https://img.shields.io/github/license/niksavis/STEER-IT)](LICENSE)
</div>

## What is STEER-IT?

STEER-IT is a command line tool. It reads the local sessions of Claude Code, Codex and GitHub Copilot CLI. It lists the sessions that wait for your answer, the sessions that work and the sessions that are idle. You see in one place which session needs you next.

STEER-IT can also start, open and stop sessions, and it keeps a set of short facts that the sessions share.

## Privacy

STEER-IT sends nothing over the internet. It has no telemetry and no server of its own. What it reads and writes stays in files on your computer.

- The only network listener is the passkey page. It listens on 127.0.0.1, so only programs on your computer can reach it.
- STEER-IT never reads a password, a token or a login file of an agent.
- STEER-IT opens the session files of an agent only after you say yes. These files hold the conversation. The cockpit asks you one time: "Show what each agent is doing?" Press `a` for yes or `n` for no. No other key turns the reading on.
- STEER-IT keeps your answer as `read_sessions` in `~/.config/steerly/config.toml`. It does not ask again.
- To change your answer, run `steer activity off` or `steer activity on`, or press `a` in the cockpit. After "off", STEER-IT stops the reads at its next refresh.
- If STEER-IT cannot save an off in `config.toml`, it writes the file `~/.local/state/steerly/read-sessions-off`, and every STEER-IT process stops the reads. `steer activity on` removes that file. If STEER-IT cannot write that file either, it says that the reads could not be stopped.
- Without a terminal, STEER-IT does not ask. Until you have answered, it opens no session file.
- Some text of an agent reaches STEER-IT without a session file. The table below names it: the reason that Claude Code gives for a wait, the tool input of a permission request, and the visible screen of a Herdr pane for `steer send --deliver`.

### Without your yes

The cockpit still shows each session and whether it runs. It shows less:

- Idle Claude Code sessions show no last line. A working Claude Code session shows "busy", with no tool name.
- Codex and Copilot sessions show their id instead of their name. Outside Herdr, STEER-IT cannot tell whether they work, wait or are idle, and it does not see a Copilot permission prompt.
- A Codex helper thread (a subagent) shows as its own session.
- `steer attach`, `steer stop` and `steer up` find a Copilot session by its id, or by the name of a session that STEER-IT started. When another Copilot session could have the same name, `steer up` does not start it, and it names the two ways out.
- The usage area shows no Codex or Copilot numbers.
- `steer start --role worker` does not see a Codex or Copilot worker that you started outside STEER-IT and named by its role. It still sees a worker that STEER-IT started.

### What STEER-IT reads

These reads happen with or without your yes:

| File or command | What STEER-IT takes from it |
| --- | --- |
| `claude agents --json`, a command of Claude Code | the name, process id, session id, state, the reason it waits, and the folder of each session |
| `~/.claude/sessions/PID.json` | the session id, the time of the last state change and the agent type |
| `~/.codex/thread-writer-locks/` and `/proc` | which Codex sessions run, their process id and folder; from the environment of a Codex process, only the variable `HERDR_TAB_ID` |
| `~/.copilot/session-state/*/inuse.*.lock` and `/proc` | which Copilot sessions run, their process id and folder |
| `~/.codex/sessions/` and `~/.copilot/session-state/*/` | the names of the files and folders only, to find a session by its id. STEER-IT opens no file in them |
| the event that the Claude Code hook receives | the session id, folder and title; for a permission request, the tool and its input |
| the Claude Code settings files | the hook commands and `disableAllHooks`, only for `steer doctor` |
| `~/.local/state/basicly/usage-snapshots/` | the Claude Code usage percent and reset time that the basicly status line writes |
| the Herdr pane of a Claude Code session | the visible screen, only for `steer send --deliver`, to check that the input box is empty |

These reads happen only after your yes:

| File | What STEER-IT takes from it |
| --- | --- |
| `~/.claude/projects/*/SESSION.jsonl`, the Claude Code conversation | the last line of the last answer, and the tool in use with its short description or file name |
| the conversation file that the Claude Code hook names | the session title |
| `~/.codex/sessions/**/rollout-*.jsonl`, the Codex conversation | the folder, the last line of the last answer, the start and end times, and the usage limits |
| `~/.codex/session_index.jsonl` | the session name |
| `~/.copilot/session-state/*/events.jsonl`, the Copilot conversation | the state, the last line of the last answer, and the credits used |
| `~/.copilot/session-state/*/workspace.yaml` | the session name and folder, for the cockpit and for `steer start`, `attach`, `stop` and `up` with Copilot |

### What STEER-IT writes

| Folder | What it holds |
| --- | --- |
| `~/.config/steerly/` | `config.toml` with your answer and the page port, and your registered passkeys |
| `~/.local/state/steerly/` | the sessions that STEER-IT saw, with name, folder, process id, state times and the path of the Claude conversation file; the history of the live view; shared facts; usage stops; the gate log; the tracker folders; the place of the cockpit |
| `~/.local/state/basicly-briefs/` | the briefs of sessions that STEER-IT started |
| `$XDG_RUNTIME_DIR/steerly/`, `$XDG_RUNTIME_DIR/steerly-verifier/` and `$XDG_RUNTIME_DIR/steer-it/` | open permission requests with the tool input, the server socket and the socket of the cockpit. These folders are in memory, and they are gone after you log out |

When you set `XDG_CONFIG_HOME` or `XDG_STATE_HOME`, the first three folders move there. When a session starts from the cockpit, STEER-IT writes its first prompt to a temporary file and deletes the file after the start. A workspace that you set up with `steer workspace init` holds its files in the workspace folder, as part of your project.

### Programs that can go online

STEER-IT itself makes no network call. Some programs that it starts can:

- The agents that you start through STEER-IT talk to their own services, as they do without STEER-IT.
- `steer up` runs `codex login status` to check that Codex is ready.
- `steer decide` runs `gh pr view` and `git ls-remote` to check a merge or a push.
- `steer goal set` runs the confirmation program of your workspace and the proof command of a goal, which is a `gh`, `git` or `basicly` command.

### Remove all STEER-IT data

1. Run `steer activity off`.
2. If you added the STEER-IT hooks to Claude Code, remove them from `~/.claude/settings.json`.
3. Delete the folders:

   ```sh
   rm -r ~/.config/steerly ~/.local/state/steerly ~/.local/state/basicly-briefs "$XDG_RUNTIME_DIR/steerly" "$XDG_RUNTIME_DIR/steerly-verifier" "$XDG_RUNTIME_DIR/steer-it"
   ```

4. Remove the program: `uv tool uninstall steer-it`.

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
steer needs
```

## The five groups of `steer needs`

`steer needs` shows five groups. Each group shows the newest session first.

| Group | Sessions in it |
| --- | --- |
| WAITS FOR YOU | Running sessions with an open prompt, and the kind of prompt |
| WORKS, OR WAITS FOR YOU | Running Codex and Copilot sessions in the middle of a turn. Their files do not always show that they wait |
| WORKS | Running Codex and Copilot sessions that work, when the Herdr terminal reports it |
| IDLE | Running sessions that ended their turn. After your yes (see [Privacy](#privacy)), with the last line of their last message |
| NO LONGER RUNS | Claude Code background sessions whose process ended while they waited for you, or while they held a task that they saved with `steer state set` |

`steer needs --json` prints the same list as one JSON object for another program.

## `steer`

`steer` alone opens the cockpit of `steer watch` on your workspace. Run it once inside the workspace. After that it works from any folder, because STEER-IT remembers the last workspace. It also starts the STEER-IT server when none runs, and says so on the screen. Without a terminal it prints the usage.

```sh
steer
```

## `steer watch`

`steer watch` shows the sessions in the whole terminal and keeps them current. The sessions that wait for you come first. The other sessions come by project, with its goal of today. Each row keeps its number until you close `steer watch`. Press an arrow key or type a number to select a row. Press Enter to open the selected session. With the mouse, click a row to select it and click it twice to open it. The wheel moves the selection, and a click on a key at the bottom presses that key. `t` gives the mouse back to the terminal, so that you can mark text. The area below the list names the way back. The area below the list shows the selected session in full. The bottom line names each key that works now. It needs a terminal.

```sh
steer watch
```

## The Claude Code hook

`steer hook` is a PermissionRequest hook for Claude Code. With the hook, `steer needs` also shows what a Claude Code session asks permission for. The hook records the tool name and at most 200 characters of the request. It never allows or denies anything. It works on Linux only.

Add it to your Claude Code settings. Set `"async": true`, so that the prompt does not wait for the hook:

```json
{
  "hooks": {
    "PermissionRequest": [
      {
        "hooks": [
          { "type": "command", "command": "steer hook", "async": true }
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
