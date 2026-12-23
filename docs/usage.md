# STEER-IT commands

This page describes each STEER-IT command in full. The [README](../README.md) gives the short version. This page describes the newest state of the repository, and parts of it are newer than version 0.0.3. `steer COMMAND --help` lists the options of your version. In 0.0.3, Codex and Copilot can reach more than this page says: read [version 0.0.3](session-view.md#version-003) first.

Use `steer` or `steer-it` for the cockpit and `steer-it-gate` for the gate. The [README](../README.md) explains how existing installations migrate.

## Find a session

### The cockpit

`steer` and `steer watch` show your sessions in the whole terminal and keep them current. What each session does stands on the left. When it worked, waited or was idle stands on the right, in one lane for each session. All lanes share one time axis, with the hours above them.

- **The first line** counts how many sessions need you, asked you something, work or are idle. When nobody waits, the screen is calm.
- **A session that waits for you** stands at the top as an orange block with its question, the longest wait first. A session that saved a question with `steer state set --state needs-you --waiting` stands there too, until it saves its next state.
- **All other sessions** stand below, by project, each project with its goal. In a project, the Orchestrator and the Overseer come first, marked `◆`. A session that asked something and then stopped shows `? asked`, with its question in yellow.
- **The facts of the selected session** stand at the bottom: its state, its task, its last command and the goal of its project. The usage of each tool stands below them.

The cockpit starts on the session that has waited longest. When the selected session goes away, no row is selected until you select one, and Enter opens nothing.

Each session shows its state, how long the state has lasted, its name, its tracker record, the title of that record and its last command. `+4` behind a record says that the session holds 4 more. When you use more than one tool, the tool stands behind the name. In a window of at least 110 columns, the right end counts how many times the session worked, and for how long in all, unless the lanes stand in two columns. `no signal` says that the tool does not tell STEER-IT whether the session works or waits. When a Copilot session stopped with an error, the error shows. The last command of a Claude Code session is at most 30 seconds old. When STEER-IT cannot read it, the row shows the text of `steer state set --now`. The record comes from that command or from the claim in the tracker. When a session holds several, the one that changed last shows. It reads `reading` until STEER-IT has read the claims.

When `steer-it-gate` holds a call, the orange block shows the command and the address of the page where you answer.

`Space` opens the screen of a session below the lanes, to read it. A session that waits for you comes first, then the selected one. The key line names a waiting session before you press the key. `Tab` opens the same screen to write. While something is open, the lanes stay in view, with one line for each session. `Esc` closes what is open.

In a small window or with many sessions, each session gets fewer lines, down to one. Then the lanes stand in two columns, then the names stand without lanes, and at last each project has one line with a mark for each session. A window below 72 columns shows a plain list. A session never leaves without a count.

The colors are made for a dark terminal. With `NO_COLOR` each state keeps its own sign. A short message stands in the first line for 8 seconds. A longer one opens below the lanes, and any key closes it. When the sessions cannot be read, the last lines say why, at every window size. The cockpit needs a terminal. `q` or Ctrl-C ends it.

### Keys and mouse

The last line names the keys that work now. `?` shows the keys of the list. See [Cockpit keys](guide.md#cockpit-keys).

With the mouse, a click selects a session, two clicks within 0.4 seconds open it, and the wheel moves the selection. A click on a key in the last line presses it. `m` gives the mouse back to the terminal to mark text, and `m` again takes it.

### Open a session

Enter opens the selected session, and the cockpit names the way back.

- With `steer --host`, a session that has a tab shows full screen.
- Inside Herdr, Enter goes to the pane of the session, also with `steer --host`, or opens a new tab for a Claude Code background session. STEER-IT sends no text and no key to that pane.
- Elsewhere, a Claude Code background session opens in this window. Ctrl+Z brings you back while the session keeps running.

When STEER-IT cannot go to a session, a note names the session, its tool and its folder and says why.

With `steer --host`, the cockpit also shows the screen of the selected Claude Code session that runs in a Herdr tab, after you said yes to the activity question. STEER-IT reads only that tab, about once a second, hides text that looks like a secret with `*`, leaves out the grey suggestion in the input box and saves none of the text. `a` turns it off. Codex and Copilot sessions in a Herdr tab show no text.

### Timeline and usage

A lane shows when the session needed you, worked or was idle, up to three hours back. The line below the counts names the colors. `t` opens the timeline in words: a list of the last changes of all sessions, with the facts of the selected session. In a window of at least 110 columns, the last changes of the selected session stand beside them. `t` again closes it. `e` also shows the sessions that ended. A session that ended while the cockpit was closed shows when it was last seen.

One usage line stands for each tool. `u` hides the usage and shows it again. In a low window, one line names the highest use of each tool. STEER-IT keeps your choice for `t` and `u` after a restart. The lines show the 5-hour and 7-day windows of Claude Code and of Codex, and the AI credits that Copilot sessions on this machine spent this month. Each shows its reset time and the age of the reading. A use from 60% is yellow, from 85% red. A number with `≥` can only be low: a Codex reading older than 10 minutes, and the Copilot count, which misses other machines and editors. The Copilot limit is 1900 credits a month; set your own as `"copilot_monthly_ai_credits": 3800` in `~/.local/state/steer-it/pace.json`. Without a source a row says so and shows no number.

### Calls that the gate holds

On a session with a held call, `y` opens the page at the call in your browser. On WSL STEER-IT starts no browser: `y` shows the address of the page below the lanes, and you open it yourself. The address goes away when the call is closed or when you press a key. `y` allows nothing: only your passkey on the page allows the call.

The cockpit reads the same list as the page and answers nothing itself. It shows each field of the input, `⏎` for a new line, and `***` for text that looks like a secret. A long input starts with `[cut here, read all of it on the page]`. The page shows the exact input, so read it there before you allow the call.

When a passkey was added, removed or replaced, a marked line above the keys says so, with the start of its id and its registration time. It names the newest two changes, or one in a narrow window, and counts the others. `p` confirms the changes that it names, and then the next ones show. `steer doctor` shows all of them. Press `p` only when the change was yours. The first run shows each stored passkey as added. A window with fewer than 8 rows shows no such line.

### The list without the cockpit

`steer needs` reads Claude Code, Codex and GitHub Copilot CLI and shows five groups, each with the newest first:

- **WAITS FOR YOU:** running sessions with an open prompt, and the kind of prompt. With the hook below, Claude Code sessions also show what they ask permission for.
- **WORKS, OR WAITS FOR YOU:** running Codex and Copilot sessions in the middle of a turn. Codex does not save that it waits. Copilot saves permission prompts only. Inside Herdr, STEER-IT asks Herdr which of them wait or work, and shows those under WAITS FOR YOU or WORKS.
- **WORKS:** running Codex and Copilot sessions that work, as Herdr reports.
- **IDLE:** running sessions that ended their turn, with the last line of their last message. Read it to see whether the session asks you something.
- **NO LONGER RUNS:** Claude Code background sessions whose process ended while they waited for you, or while they held a task that they saved with `steer state set --item`. Each line gives the commands that open or remove the session. A session that you end with `steer stop` is not listed, because `steer stop` clears its saved task. After `claude stop`, an idle session with a saved task is listed until you remove it. Claude Code keeps no list entry for a session in your own terminal, so such a session leaves the list when it ends.

It needs Python 3.14 and no open session. Codex and Copilot sessions are shown on Linux only. Their name, folder and text show only in a terminal outside tmux, screen, zellij and herdr, because an agent can read the panes of those programs. Everywhere else you get the tool, the state, the age and the name that STEER-IT gave the Herdr tab of the session. Codex writes no session file before its first message. In Herdr, STEER-IT shows such a Codex session too, also when it waits at the question if you trust the folder. Its name is the name of the tab that STEER-IT opened, or "no message yet". Outside Herdr it has no row until its first message. A tool that is missing is named in one line. STEER-IT reads the message text from local files and only prints it.

`steer needs --json` prints the same list as one JSON object for another program. It hides the same text, and a hidden value is an empty string. `tab` is the id of the Herdr tab that STEER-IT opened for a Codex or Copilot session. `since` is in Unix seconds, or null when it is not known. The exit code is 1 when no tool could be read, and `problems` says why.

## Start one session

Use `--model MODEL` and `--effort LEVEL` with any of the three tools. Omit either flag to keep that tool's default. STEER-IT passes effort as `--effort` to Claude Code, `--reasoning-effort` to Copilot and `model_reasoning_effort` to Codex. The available combinations depend on the tool and model.

`steer start NAME` starts a Claude Code session in this folder that keeps running when its window closes. `--prompt FILE` gives it the text of a file as its first message, and `--agent` and `--model` choose its agent and model. The process list shows the text of the prompt file and the shared facts while the session starts, so put no secret in them. With Codex they stay in the process list until the window closes. `steer attach NAME` opens it, and `steer stop NAME` ends it. Start in a linked git worktree with `--ends-worktree`, and `steer stop NAME` then also ends the background `trun` runs in that worktree and removes it with `git worktree remove`. A worktree with changes stays. STEER-IT refuses the flag in a main checkout.

`steer move NAME` brings a Claude Code session that runs in another window into STEER-IT. It ends the session there, waits until the process is gone, and only then opens the same conversation in the background, so that `steer attach NAME` opens it. Two processes of one session would write one conversation or make a copy. Before you say yes, it names what can get lost: text that you typed and did not send, commands and subagents that run in the background, in some cases a timer, and changes of the model or the effort since the start. The options of the start come along. When they name no autocompact size, the session gets the size of its first start, else the size in the settings of Claude Code, else 200k, and STEER-IT says which one before you say yes. STEER-IT cannot see the permission mode that is set now, so the session opens in manual mode, which asks you before each step, unless it started in the mode `plan` or `dontAsk`. It never opens in a mode that asks you less than these. `steer move` refuses when the session works, waits for your answer, runs in a sandbox, or was started with a settings file or with an option that STEER-IT does not know. It also refuses a session that was in the background before, because Claude Code would open a copy of it under another id. It sees a sandbox by its Linux namespaces, and no other kind of limit around the process. When STEER-IT does not see the session after the move, the conversation is saved. Run `claude agents` first: the session can be there. Only when it is not, use the command that STEER-IT prints.

The other way loses less: type `/background` in the window of the session. It goes on with its mode, its model and its background commands, and `steer attach NAME` opens it. Do not do this with a session that was started with an agent, such as an Orchestrator or an Overseer: `/background` goes on without that agent, so the session would lose its role (measured on Claude Code 2.1.356). `steer move` keeps the agent. It gives the advice only when it sees that the session has no agent and no system prompt of its own, because such a prompt can hold a role too.

`steer move --setting always` moves without a question from then on, but only when STEER-IT sees no running command in the session. It cannot see the other points above, so with `always` you accept that they can get lost. `steer move --setting ask` turns it back, and it is the default. Only a person in a terminal can move a session or change this setting. The setting is `move_sessions` in `config.toml`.

`steer restart NAME` ends a Claude Code session and opens the same conversation again in the background, for example when the session is slow, uses much memory, or needs an autocompact size. It works for a session in a window and for one in the background, on Linux. A session in a window gets the size that `--autocompact SIZE` names, else the size of its start, else 200k, and STEER-IT says which one. Before you say yes, it names what ends: a step that runs, each command below the session, a question that waits for you, background tasks and text that you did not send. What it cannot see, it names as not seen. The other options of the start come along, and so does the value of `BASICLY_TRACKER_SESSION`. `steer hook --state` keeps that value. Without it, the session gets its own name, and STEER-IT says so. The same holds for `steer move`. When a background session comes back with the value of another session, `steer status` names the lost one. A restart in the background cannot give it back, so the offer names it as lost. A value that you set yourself when you open the session in a window replaces the old one.

Claude Code keeps the options of a session in the background, and it saves a change of the permission mode at once (measured with Claude Code 2.1.357). So a session in the background goes on under its own id with its options, its autocompact size and the mode that Claude Code saved for it. When it has no autocompact size, the restart cannot give it one. With other options Claude Code would open a copy under a new id. STEER-IT therefore ends nothing when you name another autocompact size, when the saved mode could ask you less than the mode that STEER-IT sees, when the session can skip the permission questions, or when a session in a window was in the background before. It names what ends with the session and prints the command that opens it in a terminal, where it keeps its id and takes the options. When Claude Code saved no mode, STEER-IT compares the default mode in the settings that it can read with the mode of the last prompt. When they differ, when the last mode is not known, or when `--settings` names a default mode, STEER-IT says that the mode is not known, and only a person in a terminal can restart the session. After the session ended, STEER-IT reads the saved mode and the default mode again. When they would now open the session in another mode, STEER-IT opens nothing. A person then gets the command that goes on in a terminal in the mode of before, or, when that mode was not known, in the mode that the offer would give a session in a window. Another caller gets only `steer restart NAME` for a person. When the mode changes while the session opens, STEER-IT says so and reports no success. After each restart and each move STEER-IT compares the id. When Claude Code opened a copy, STEER-IT says so, names both ids and reports no success.

A session in a window goes on in the permission mode of its last prompt only when that is the mode of its start or the default mode in your settings, it is not `bypassPermissions`, and the last line of the screen shows the same mode. Otherwise it goes on in manual mode, and STEER-IT says why. That is also so when STEER-IT cannot read the screen, because it reads it only in Herdr and you may have changed the mode after the last prompt. A session in plan mode or in dontAsk mode keeps its mode without a look at the screen. At the question you can choose manual mode, or the mode of the last prompt when it was auto or acceptEdits.

When a session does not end within 10 seconds, STEER-IT opens nothing and offers `steer restart NAME --hard`. The session was told to end, so it can still end later. With `--hard`, STEER-IT ends the session by force when a normal end does not work. It then stops the commands that it showed before, and only those that still run with the same start time: first with a normal end, and after 5 seconds by force. When a command still runs after that, or a new one appeared, STEER-IT opens no second session. It names the command and the next step. It cannot find a new command that starts its own process group and loses its parent between two looks, 0.1 seconds apart. While the session is ended and not yet open again, STEER-IT keeps its role: no other start of the Orchestrator, or of a worker in this repository, takes it. When a restart stops half way, the next `steer restart NAME` prints the command that goes on with the conversation. A file in `restarts` in the STEER-IT state folder holds that command with the options of the start. Only you can read it. The options can hold the text of a role. STEER-IT leaves out the JSON text in `--mcp-config` and the variables in `--settings`, because a secret can be in them, and the command says that you must add them yourself. Do not put a secret in another option. STEER-IT removes it when a restart of that conversation works, or at the next `steer restart NAME` when the conversation runs again.

A person in a terminal can restart each session. The Orchestrator and the Overseer can restart a session of their workspace, without `--hard`, and only when nothing would get lost and STEER-IT could see everything. No session can restart itself.

The session that `steer start` opens gets its own name as `BASICLY_TRACKER_SESSION`, so that basicly knows which session owns a lane. It does not get the value of the session that started it. When `BASICLY_TRACKER_SESSION` is set at the start, the value must be 1 to 128 letters, digits, dots, underscores or hyphens, and start with a letter or digit, or STEER-IT refuses to start. A Herdr tab gets the name in its environment. A background Claude Code session gets it through `--settings`, because Claude Code starts that session from its background service, whose environment can hold the value of another session. Codex and Copilot get no tracker session name, because they cannot use the tracker yet.

With `--tool codex`, STEER-IT does the same for Codex. Codex takes no name at the start, so `attach` and `stop` take the session id. STEER-IT starts and resumes Codex with `--sandbox workspace-write`: Codex can change files in the folder in which it starts and asks you before it goes further, also for `git commit`. `--sandbox read-only` gives it less, and `--full-access` gives it everything (see below). Use `--prompt` for the first message, `--model` for the model and `--effort` for reasoning effort. In the start dialog, Tab moves between fields and either pair of arrows changes a selection. `steer stop` archives the session. Codex refuses that while its window is open, so close the window first. Inside Herdr, STEER-IT does that. After that, `codex unarchive ID` brings it back.

With `--tool copilot`, STEER-IT opens GitHub Copilot CLI in this window. Copilot ends when its window closes or when you run `steer stop NAME --tool copilot`. `steer attach NAME --tool copilot` then resumes it. `--prompt` and `--model` work for Copilot, `--agent` and `--sandbox` do not. Copilot asks you before it edits a file or runs a command that changes something, unless your own Copilot settings say otherwise (`defaultPermissionMode`). STEER-IT removes `COPILOT_ALLOW_ALL` from the environment of a start without `--full-access` and says so. The process list shows the prompt text and the shared facts until the window closes.

`--full-access` starts or attaches a Codex or Copilot session that runs every tool and command without asking you. STEER-IT says so before the session opens. An agent session cannot give full access to another session: STEER-IT refuses the option there. The refusal stops a mistake, not an agent that sets out to get around it. A repository with its own Copilot starter in `.scripts/copilot` takes no `--full-access`. Claude Code uses its own permission settings. A resumed session gets limited access again unless you give the option again.

`steer start NAME --role ROLE` starts the session in a role. STEER-IT looks for the role file in the repository in which you run it. [Roles](roles.md) lists the places for each tool and says how the tool gets the text. STEER-IT brings an Orchestrator, an Overseer and a worker, so these three start without a role file of yours. STEER-IT does not follow `CLAUDE_CONFIG_DIR` when it looks for a role file. With Codex, the process list shows the text of the role. STEER-IT refuses any other role with no file, names the paths it looked at and says which file to write. It refuses `--role orchestrator` while a live Claude Code session has the name Orchestrator, while a Codex or Copilot session that STEER-IT started in that role runs, and, in a version newer than 0.0.3, while another Orchestrator starts. `--role overseer` starts the Overseer; run it at the workspace root as `steer start Overseer --role overseer`. `--role worker` starts a worker in the repository of the current folder. STEER-IT refuses it while a live Claude Code, Codex or Copilot worker works in the same repository, also in a linked worktree of it, and names that session. In a version newer than 0.0.3 it also refuses it while another worker starts in the same repository. `--agent worker` gets the same check. `here = true` with `agent = "worker"` in a `steer up` file gets it too. A session is a worker when `steer start` or Claude Code started it in the role worker. A session without a known role is a worker when its name is the folder name of the repository or of a workspace project, that name with `-TOPIC`, `codex-PROJECT-TOPIC`, `dev` or `worker`. A name that Claude Code made itself does not count, and a stopped session does not count. A Codex session that you opened again with `steer attach` keeps the role of its first start. When activity is off (`steer activity off`, or you never turned it on), STEER-IT finds that role only when you attach the session by its id. You must also have attached it before with activity on, or Codex must have made it at most 10 minutes after `steer start`. The rule of 10 minutes does not cover the role orchestrator. STEER-IT checks the tools whose sessions it can list. When it can list none, it refuses the worker and names the failure of each tool. `--role` and `--agent` do not go together.

STEER-IT starts and resumes Copilot inside bubblewrap (`bwrap`), and refuses to start it when `bwrap` is missing. That hides the private facts, the saved session prompts of basicly (`basicly-briefs` in the state folder), the data of Claude Code and Codex, the Herdr socket, and the folders of STEER-IT with the open permission requests, the held calls, the socket of the cockpit and the passkeys from Copilot. Copilot can read the settings of STEER-IT, but not change them. It cannot move the folders above these places. STEER-IT refuses to start Copilot and Codex when the path of one of these folders goes through a link that the tool could replace: the settings, the state, the runtime folder, the temporary folder, the saved session prompts, the tracker vaults, the home folder of the tool, the cache folder, or the folder that `STEER_IT_VERIFIER_DIR` names. Put a folder in the place of the link. A link directly in your home folder is no problem, for example `~/.config`, as long as it leads to a folder. Inside the session, a program that renames a file or folder directly between `~/.local/share` and `~/.local/state` gets an error; `mv` works. Of your home folder, Copilot sees only what [Your home folder](session-view.md#your-home-folder) lists. It can still read your files outside the home folder and the variables of your terminal, also a token in them. A program outside bubblewrap that Copilot can reach, such as tmux, can still read everything, also the private facts.

## Start a group of sessions

`steer up` starts each session that the file `steer-it.toml` in this folder lists, and skips a session whose name already runs. `steer up FILE` reads another file. Only `name` is needed. `access = "full"` gives a Codex or Copilot session full access. `folder` and `prompt` are relative to the file. The file decides what your agents do, so run only a file that you trust.

```toml
[[session]]
name = "gardener"

[[session]]
name = "reviewer"
folder = "orchard"
prompt = "review.md"
agent = "careful"
model = "opus"
```

One Claude Code session can open in the window where you type `steer up`. STEER-IT starts the other sessions first. `autocompact` is the size at which the tool shortens the conversation. Without a given or saved size, the tool uses its own default. [Roles](roles.md#save-your-choices) shows an example and the default. Claude Code and Codex sessions take `autocompact`, and Copilot has no such setting. `role` and `effort` work in this list too. Version 0.0.3 takes neither of these two in the list, and there only the Claude Code session that opens in your window takes `autocompact`. See [Roles](roles.md). Without a terminal, STEER-IT does not start this session.

```toml
[[session]]
name = "head-gardener"
here = true
agent = "planner"
```

`tool` is `claude` when not given. Inside [Herdr](https://herdr.dev), `steer start` and `steer up` open one tab per session, named like the session, and `steer stop` closes it. `steer up` also opens a tab for a Claude Code session that runs already and has none. `steer start --here` opens Codex or Copilot in this window instead. A program in Herdr, also an agent, can read such a tab and type into it, also an answer to a permission prompt.

Outside Herdr, `steer up` cannot start Codex or Copilot, because they open in a terminal window. It says so and starts the other sessions. It does the same when Codex is missing or signed out, and when Copilot is missing. It cannot tell whether Copilot is signed out, or whether a tool has reached its limit. The tab of that tool shows it, and the other sessions start.

When an ended Copilot session has the name of an entry, `steer up` opens it again. With a `prompt`, it refuses the entry, because the old session would not get it.

## Report progress and prepare a handover

`steer state set --state working --item RECORD --now TEXT` saves the state that the calling session reports about itself: `working`, `needs-you` or `idle`, with `--item`, `--now`, `--next` and `--waiting`. With `--state`, each of these four texts that the call leaves out is cleared. Without `--state`, each value that the call leaves out stays. `--last TEXT` keeps the last result until the next one, and `--failed` marks it as failed. `--refusal TEXT` keeps what refused the work, such as a hook, until the next `--state` or the next `--last` without `--failed`. `--after-reset needed|close` marks whether the session has work after the usage reset, and the mark stays until the next one. The session id comes from the session itself, or from `--session ID`. A Codex or Copilot session saves it in its own store, the one folder that bubblewrap lets it write. `steer keepalive [--dry-run]` reads the `--after-reset` marks. It types one fixed line into the Herdr pane of each Claude Code session that is marked `needed`, is idle and had its last prompt 40 to 55 minutes ago, so that its prompt cache stays warm. It uses the checks of `steer send --deliver`. It sends nothing to the other running sessions with a mark and names them. `--dry-run` sends nothing and names the sessions that are due. The time of the last prompt is the newer of the time that `steer hook --state` saved and the moment the session became idle. It exits 1 when no running session is marked `needed` or a ping was not sent. Nothing runs it by itself. `steer brief RECORD [--ledger FOLDER]` prints what `orch brief` prints for a record: the newest handover note, the goals and exempt uses of today, the owner items after the handover, the sessions and the later notes, in at most 20,000 bytes. Its sessions are the lines of `steer status`, so that section differs from `orch brief`: it has no count of dead sessions, and its seat line is the STEER-IT seat. `steer overseer check [--limit MINUTES]` prints the seat line, the count of stale facts and each session that has waited for you for 60 minutes or more, and exits 1 when there is something to do. A session waits when its tool shows it waiting, or when it is idle and saved a question with `--state needs-you --waiting`. The check does not print the question. It also stops the STEER-IT seat, says why and exits 1 when the parent Orchestrator of the seat is not live or a stop request stays unread for 10 minutes. It appends each stop to `seat-stops.jsonl` in the STEER-IT state folder. `steer seat claim|renew|release|stop [--session ID]` keeps an Overseer seat in the STEER-IT state folder with the lease and refusals of the orch seat: 15 minutes, one Overseer at a time, only under exactly one live Orchestrator, and a stopped or released session does not take it again. `steer seat release --handover RECORD#ev-ID` needs the event id of the handover comment on your own record, as `orch overseer release` does: it refuses a missing or malformed id and writes the id on the seat. `steer seat stop --request` asks the Overseer to stop: it writes a stop request on the seat and ends nothing yet. `steer overseer hook` is the seat hook for the SessionStart and PreToolUse events of the overseer agent, as `orch-overseer-hook` is for the orch seat. It reads the hook event on stdin, admits the session to the STEER-IT seat or renews its lease, and refuses a second Overseer, a subagent, a released or stopped session and a session without exactly one live Orchestrator. On a tool call, a refusal exits 2 and blocks the call. At session start, it only prints the refusal. Any error refuses the overseer call. `steer start Overseer --role overseer` sets this hook for Claude Code. `steer overseer guard` is the port of `orch-overseer-guard`, the tool guard of the overseer agent. It reads the hook event on stdin and refuses with exit 2 what that guard refuses. It allows only Bash commands from a short list (git reads, git add and a lone git commit of named files in the lane, gh reads, rg, plain words, tracker reads and writes in the lane, basicly reads and lane commands, `steer-it overseer check|sleep` and `steer-it seat release --handover ID` in place of the orch seat commands), SendMessage only to the Orchestrator, CronCreate only without durable, and a fixed list of read tools. It refuses a file write outside a registered `overseer-` lane, a write in the lane that is not a Markdown file in docs/, changelog.d/ or a skill reference other than the Overseer's, a new test file or new test functions at the end of an old one, and any write to `.basicly-local/overseer` other than `memory.md` and `state.json`. Any error refuses the call. A test checks it against the verdicts of `orch-overseer-guard`, and reruns that guard when it is installed. `steer start Overseer --role overseer` sets this hook too. `steer overseer sleep` is for the session that holds the STEER-IT seat, before it goes cold. It reads `cadence` from the front matter of `.steer-it-private/overseer/rules.md` in the workspace (`.basicly-local/overseer/rules.md` in version 0.0.3 and in a workspace that has that file), renews the lease for the cadence plus 15 minutes and arms one wake at the next tick: the systemd user timer `steer-it-overseer-wake`, which replaces an earlier one. Outside a Herdr pane, or when systemd-run fails, it arms nothing and prints the CronCreate step to arm instead. `steer overseer wake --session ID` is what the timer runs. It sends `steer-it overseer: cadence tick` to the Herdr pane of that session only, through the checks of `steer send --deliver`, so it never types into a pane that shows a dialog or holds text. If a check fails, no wake is sent. Both refuse to run in a Codex or Copilot session. `steer status` prints the seat line after the sessions. When no Overseer has held the seat, that line says so and names the command that starts one. It writes nothing, so the Orchestrator still runs `orch brief` once at start to open the orch commands. It does not run in a Codex or Copilot session. `steer lessons add --what --requirement --enforcement --record --scope local|basicly` adds a lesson to the lessons log of the workspace, in the format that `orch lesson add` writes, so the orch lesson commands read it too. `steer lessons` lists the open lessons, newest first, and `steer lessons search WORDS` lists those that hold every word. A new workspace of version 0.0.3 has no lessons log, and there `steer lessons` says so. Lessons are private: both commands refuse to run in a Codex or Copilot session, and `add` refuses a text that the secret scanner flags. `steer report RECORD --state working|done|blocked|needs-decision --summary TEXT [--recommend TEXT]` writes a report on the record in the tracker, in the same words as `orch report`, and sends nothing. It refuses a text that the secret scanner of the repository flags or that names your home folder. `steer status` lists each session that `steer needs` sees, with the state its tool reports and the state the session reported. When the two differ, the state of the tool wins and the line says so. Reports of sessions that no tool shows come after them. A line also shows the last result, a refusal and, when `steer hook --state` runs for the session, the age of the last prompt or tool result. Inside tmux, screen, zellij and Herdr, the texts of Codex and Copilot stay hidden, as in `steer needs`.

## Send an order

`steer send --order --to NAME --record ID --seen N --goal TEXT --limits TEXT --proof TEXT --repo PROJECT` checks an order with the ten controls of `orch send --order`. The controls cover the fields and placeholders, stop words, a stop order, the record read-back with `--seen`, merge text and its decision, the open items of the target, the goal of today, the seven_day stop, the limits line and the orders register. It prints the order and sends nothing. The sending Claude session delivers it with its message tool. With `--deliver`, STEER-IT types the order into the Herdr pane of the Claude session named `--to`, through `herdr agent prompt`. It types only when the name matches one running Claude session and one Herdr pane, Herdr reports that pane as idle or done, the screen shows no dialog word (such as "esc to cancel", "do you want to" or "trust"), the input line is empty, and two reads of the screen are the same. Herdr reports no session id for a pane that shows a Claude Code background session through `claude attach`. STEER-IT takes such a pane only when it runs `claude attach` with the id of that session, no other running session has the same name, and the input line shows the name of the session. It never sends keys. On any refusal it prints the order as without `--deliver`, writes the reason in the orders register and exits 3. If `herdr agent prompt` fails after it started, the order may be typed: STEER-IT says so, writes it in the register under the key `unclear`, not `refused`, and exits 4, and you look at the pane before you send again. It refuses every Codex and Copilot pane. Known limits: a dialog that opens in the about 420 ms between the last read and the typed Enter is not caught (measured in a scratch pane), and a screen whose text holds a dialog word, also in an old message, is refused. A merge in the order needs `--decision STAMP`, the entry stamp of a `steer decide` decision on the orchestration record. `--purpose repair|stop --purpose-record ID` lets an order pass without a goal of today, at most 3 times a day, and `--reopen` orders work on a closed record.

## Check usage

`steer pace` prints the used percent and the reset time of the 5-hour and 7-day usage windows of Claude Code. It reads usage snapshots that the status line of Claude Code must save. STEER-IT does not write them. They stand in `$BASICLY_USAGE_SNAPSHOT_DIR` or the basicly state folder. It refuses when no 5-hour reading is under 10 minutes old. It also prints the burn of the 5-hour window, the use of the 7-day window today against its daily budget, and one advice: start, hold or close idle. From 50% 7-day use the weekly guard binds. `pace.json` in the STEER-IT state folder can set another guard and a stop for a day, for example `{"weekly_guard_from_pct": 50, "stops": {"2026-12-10": {"percent": 97, "source": "owner 18:00 UTC"}}}`. `steer pace stop --percent 97 --source 'owner 18:00 UTC' [--day YYYY-MM-DD]` writes that stop of a day, today when `--day` is left out.

## Set up a workspace

`steer workspace init [FOLDER] [--prefix PREFIX]` sets up a workspace folder for an Orchestrator, workers and an Overseer. It creates the folder when it is missing and runs `git init` when the folder is no git repository. It then creates a workspace ledger in `.basicly/ledger` with one orchestration record, titled `orchestration-record: NAME`, and prints its id. The id prefix is `ws` when `--prefix` is left out. A second run creates nothing that exists already and prints the same id. It refuses when the ledger already holds more than one active orchestration record. It refuses a folder inside another git repository and names that repository. It refuses a folder inside another workspace. It needs `git` on PATH. The tracker comes with STEER-IT, see [the tracker](tracker.md). It writes no role files or agent settings, because [the roles](roles.md) come with STEER-IT. It also makes the private folder `.steer-it-private`, which version 0.0.3 does not have. See [the private folder](roles.md#the-private-folder).

`steer ledger VERB` reads or writes the records of the folder you are in, such as `steer ledger ready` or `steer ledger show ID`.

`steer workspace init` also writes `.steer-it/workspace.toml`, the one file that tells STEER-IT where the workspace is and which projects it has. `steer workspace add PATH` adds one entry for each project, with a path below the workspace folder:

```toml
version = 1

[[project]]
path = "orchard"
```

`steer workspace add PATH` takes the top folder of a git repository inside the workspace. A second run adds nothing. Claude Code does not read the `AGENTS.md` of a project that has no `CLAUDE.md` when the workspace has one, so STEER-IT also writes a `.claude/CLAUDE.md` that imports `AGENTS.md` when the project has no `CLAUDE.md`. Commit that file in the project. STEER-IT changes no `CLAUDE.md` that exists, so add the line `@AGENTS.md` there by hand when it is missing.

STEER-IT looks for this file in the current folder and in each folder above it. `steer start`, `steer up`, `steer send --order`, `steer decide` and `steer overseer sleep` refuse without it, and so do the Codex and Copilot walls. They also refuse when a listed project is outside the workspace, or when one workspace holds another. A git worktree of the workspace belongs to its main checkout, and a git worktree of a project belongs to its project: when the project holds a list of its own, both lists count and the start stops. Remove the list in the project then. When STEER-IT refused a worktree outside the workspace before and accepts it now, look at the lists above that folder and at its `.git` file before you start there. `steer needs` and `steer watch` still run, but then show no goals.

An older workspace lists its projects in `.scripts/projects.toml`. STEER-IT no longer reads that file. Before you update STEER-IT, run `steer workspace init` in that workspace or write `.steer-it/workspace.toml` by hand, then copy the `[[project]]` entries into it or run `steer workspace add` for each project. An older STEER-IT ignores the new file.

## Share facts

`steer facts` prints the facts that the sessions on this computer share. Each Claude Code session that STEER-IT starts with a prompt file gets them before its first message. Without a prompt file, it gets one line that names this command. A session does not get facts that are added after its start.

```sh
steer facts add --source "plant book" "The old pear tree has 12 branches"
steer facts add --kind lesson --source garden "Watering at noon dries the roots"
steer facts remove ID
steer facts restore ID
steer facts stale
steer facts search pear tree
steer facts keep ID --until 2027-01-31
```

Each entry has a kind: `fact` (when `--kind` is not given), `lesson`, `decision` or `report`. Its text holds 300 characters at most. Each entry gets a review date 14 days after the day it is added. After that date, sessions no longer get it and `steer facts` leaves it out. `steer facts stale` lists these entries, and `steer facts keep ID --until DAY` gives one a new review date. `steer facts search WORDS` prints each entry whose text holds every word, stale ones too. In a Codex or Copilot session it searches only the entries that the session may read. A store holds at most 200 entries that are not removed, and STEER-IT refuses one more. STEER-IT refuses a fact that looks like a secret, a path, a web address or an order. The check looks at the form and not at the meaning, so a false fact can pass. Nothing is shared by itself: STEER-IT reads no memory of a coding agent. `steer facts remove` keeps the text in the file, and `steer facts remove --help` says how to delete it for good.

A fact is private, and only Claude Code sessions get it. `steer facts add --not-private` also gives it to Codex and Copilot sessions that STEER-IT starts with a prompt file. Facts that Codex or Copilot adds are never private, and their source starts with `codex` or `copilot`. bubblewrap hides the private facts from these sessions: see [What Codex and Copilot see](#what-codex-and-copilot-see).

## What Codex and Copilot see

bubblewrap hides files from Codex and Copilot. What a session sees depends on the folder where it starts: a project, the workspace folder or a workspace with one repository. [What a Codex or Copilot session sees](session-view.md) has a table of the three starts, what stays open, and what to do when STEER-IT refuses the start.

Of your home folder, a session sees only [a short list](session-view.md#your-home-folder): its repository, the home of the tool, your programs and cleaned settings. So these things do not work in a session, and you do them yourself or in a Claude Code session:

- a push or a fetch that needs your login;
- a signed commit;
- a download from a private package server;
- `uv tool install`, `npm install -g` and other changes to your programs;
- a program in another folder of your home folder, unless that folder is on `PATH` and no link leads to it that a session could have changed;
- your shell aliases, your Git aliases and your shared Git hooks;
- a start in a folder with the programs or skills of all sessions, such as `~/.nvm` or `~/.agents`, or above it, also when only a link leads there;
- the command `steer`, when STEER-IT itself runs from a cache folder, for example with `uvx`.

[What does not work in a session](session-view.md#what-does-not-work-in-a-session) says what you can do about each.

**Version 0.0.3 protects much less.** With it, treat every file of the workspace as open to these sessions, and also your other files, such as SSH keys. See [version 0.0.3](session-view.md#version-003).

## Connect Claude Code hooks

`steer hook` is a PermissionRequest hook for Claude Code. It records the tool name and at most 200 characters of the request, and it never allows or denies anything. Things that look like a secret are replaced, but a secret in an unusual form can stay. The record is in memory, only your user can read it, and it is deleted when the prompt closes. `steer needs` shows it only in a terminal. It works on Linux only. Set `"async": true` for the hook, so that the prompt does not wait for it.

`steer hook --label` also labels the Herdr pane of the session, under the source `steer-it`, as orch-state-hook does under `basicly-orch`. A permission request sets "needs you: TOOL WORD" for 10 minutes, where WORD is the first word of a shell command. A stop while background tasks or scheduled prompts run sets "paused: N background" for 30 minutes. SessionStart, UserPromptSubmit, PostToolUse and a stop without background work clear the label. Run it for those five events in place of the labels of orch-state-hook, not next to them, or the pane gets two labels. Without `--label`, the hook records permission requests only, as before.

`steer hook --state` also saves what a hook event shows about its session, with the field names and values that orch-state-hook writes: the state (`working`, `needs-you` or `idle`), the times of the state, the last prompt and the start, the name, the project, the folder, the transcript path and the process. Each session has one file in `seen` in the STEER-IT state folder, and a Codex or Copilot session has its file in its own store. `steer state set` keeps its own file, so the hook never changes what a session reported. Only the start of a Claude Code session gives the name Orchestrator, and only when no other live session holds it. A refused start is written in `relay-calls.jsonl`, and each Orchestrator start in `starts.jsonl`. Run it for SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PermissionRequest, Notification and Stop. `steer status` reads the time of the last prompt from these files.

For a Claude Code session, `steer hook --state` and `steer start` also keep the values of its start in `start-values` in the STEER-IT state folder: the agent, the model, the effort, the autocompact size, the role, the names of the hook events, the value of `BASICLY_TRACKER_SESSION`, and whether the start gave a text for the role. They keep no text of a prompt, a role or a conversation. When you open the session again without some of them, `steer status` names what is missing: the autocompact size, the hooks, the text of the role, the agent or the tracker session name. Of the hooks it knows only the events, so another hook for the same event does not show as a loss. `steer status` starts no session again. It says "not known" when it cannot read the options of the session. It lists the sessions whose first start it did not see, for example one that it saw for the first time after a resume. For these it names only what they lost after that. For a session in the background it reads the options that Claude Code keeps for it, and these do not show the text of the role. It does not compare the model and the effort, because you can change them while the session runs.

`steer health` names each running session that is over a limit, with the value and one next step. It only reads: it ends, compacts and starts nothing. It looks at five things: the size of the context, the memory of the session with all its programs, the average processor time since the last turn of an idle session ended, a suspended process, and a session that may hang. A session may hang when it has worked for 10 minutes or more, its last entry is as old, it waits for no tool, and it used no processor time in 3 seconds. For a context over the limit it also says when the session has no autocompact size, and how to give it one. What STEER-IT could not measure is listed as "Not known" with the reason. The context and the hang are read only for Claude Code, from numbers and times in its session file, and only with `steer activity on`. The processor time of an idle session needs `steer hook --state` on the Stop event: it keeps the time, the processor time of each process of the session, the permission mode and the number of background tasks in `turn-ends` in the STEER-IT state folder, and no text. It is not known while the session waits for your answer, in the first 10 minutes after a turn, and when several sessions share one process or a Codex helper session may run in it. For a Copilot session STEER-IT does not know the process, so its memory and processor time are not known. Processes are read only on Linux. `--all` also shows the values of the sessions below each limit, and `--json` prints everything for another program.

To change a limit, add it to `config.toml` in the STEER-IT settings folder. These are the values that count when you set none:

```toml
[health]
context = 200000
memory_gb = 1.5
idle_cpu_percent = 25
idle_cpu_minutes = 10
silent_minutes = 10
```

## Ask for a decision

`steer ask --record RECORD --question TEXT --options 'A|B' [--recommend ID]` keeps a question for you, with the option ids 1, 2 and so on. A record has one question, and a new one replaces it. `steer status` starts with the number of questions that wait and their records, and `steer brief` shows the same line at the start of its sessions. Questions of 24 hours or more have their own line. `steer ask --resolve RECORD --words TEXT` reads your reply and prints the one option that it names, by its id or by its whole text. With `--recommend`, a reply with go or yes means that option, unless the reply names another option by its id or its text. The reply may also hold plain words such as please, ok or thanks. Any other word, as in "not 2" or "yes, if CI is green", makes the command refuse the reply and name that word. A reply that names no option or more than one is refused too, and the question still waits. `steer ask --withdraw RECORD` closes the question. A resolved question no longer waits, but it can be resolved again, for example to correct it. Questions are private, so `steer ask` does not run in a Codex or Copilot session, and `steer status` leaves the count out there.

In the Orchestrator session, `steer decide`, `void`, `send`, `report`, `start` and `up` refuse until `steer brief RECORD` has run in that session. RECORD is the orchestration record, the one whose title starts with `orchestration-record:`. A brief of another record does not count. After a new start, a resume or a compaction, run the brief again. STEER-IT finds the Orchestrator by the session name that Claude Code gives. When Claude Code gives no name or no answer, the name that the hook saved counts. It sees a compaction only when `steer hook --state` runs for the session. The hook also prints a reminder at each prompt until the brief ran, and a line when [the computer is overloaded](roles.md#the-orchestrator-hears-that-the-computer-is-overloaded). `steer start --role orchestrator` sets the hook for Claude Code. All other commands, other sessions and your own terminal work as before.

A STEER-IT command does not write to a real ledger while `XDG_STATE_HOME` or `BASICLY_TRACKER_STATE` names a place in the temporary folder. The tracker would share the text from there, although you expect a trial. A ledger is real when its repository is outside the temporary folder or is attached to a vault with `.basicly-tracker.toml`, or when `.basicly/ledger/redirect` names such a repository. For a trial, make a scratch workspace with `steer workspace init` in the temporary folder.

## Check a goal

`steer goal check --repo NAME --goal TEXT --proof COMMAND` checks the goal of today for a project, prints its digest and writes nothing. `steer goal set` with the same flags writes the goal on the orchestration record after you say yes. In a terminal it asks you at once. When the Orchestrator runs it, STEER-IT keeps the request until you run `steer goal confirm` in a terminal. In Claude Code, no other session can run the two commands. `steer goal set` exits 2 while you have not answered, and 1 when it refuses. See [Goals of today](goals.md). A project has one goal per UTC day, and `--replace` changes it. The proof is one `gh`, `git` or `basicly` command that names the project.

The workspace file can hold settings. With `record`, a goal names at least one record, and each record that it names is under an anchor of the goal record. `steer goal set --by-orchestrator` then confirms without asking you. It replaces a goal that you confirmed only when the proof of that goal exits 0. With `confirm`, STEER-IT asks through a program of yours, and both commands run only in the Orchestrator session. `north_star` is for `steer send --order`:

```toml
[goal]
record = "acme-9"
confirm = ".steer-it-private/confirm"
north_star = ".steer-it-private/goal.md"
```

`record` is the goal record. Its description has the section `## Repository goals`, and each line there ends with an anchor, such as `(anchor: acme-50)`. `confirm` is a program inside the workspace. STEER-IT runs it as `PROGRAM goal --repo NAME --day DAY --goal TEXT --proof COMMAND [--replaces EVENT] --digest SHA256`. It prints one JSON object with exactly the keys `state` (`confirmed`, `pending` or `refused`), `digest`, `source`, `at` and `words`.

Keep both files, and everything that the program loads, in the private folder `.steer-it-private`: Codex and Copilot do not see that folder. In another place, a newer version than 0.0.3 stops such a session from changing, replacing or deleting these two files and from moving the folders above them. So a `git switch` or merge that changes them fails in the session: run it yourself, outside. After each change of one of these files, start the session again, because a running session can change the new file. The session can still change or add other files that the program loads, such as a Python module beside it, and it can commit another version of the two files, which comes to the disk with your next `git switch` or `git restore`. STEER-IT refuses to start Codex and Copilot when `confirm` or `north_star` names a place outside the workspace, a path with `..`, a link or a place behind a link, a file with a second hard link, or a missing file in a folder that the session sees. STEER-IT does not use the section `[goal]` of an old `.steerly/workspace.toml`: read that file, then move it to `.steer-it/workspace.toml`.

`north_star` is a Markdown file inside the workspace. `steer send --order` adds its block to each order: the first paragraph of `## Destination`, the paragraph that starts with `Hypothesis to prove:`, the names of the metrics 1 to 6 there, and each line `- NAME: GOAL (anchor: RECORD)` of `## Repository goals` for the project of the order. It refuses the order when the file is missing, has no line for the project or lacks another part. With `--purpose repair|stop`, it prints a note and the order goes without the block. Without `north_star`, orders have no block. The block is private and for a Claude Code session, so do not send it to a session of another tool.

`steer status` and `steer brief` end with one line for each deferred record of the workspace ledger. The newest comment that starts with a marker gives its trigger: `[reopen 2027-01-31] REASON`, `[reopen on EVENT]` or `[standing] REASON`. When the date has come, the line says DUE and names the command that reopens the record. A record without a marker shows "no reopen trigger". When the tracker fails or does not answer in 10 seconds, one line says so. Outside a workspace, and in a Codex or Copilot session, these lines are left out.

## Update STEER-IT

`steer update SOURCE` installs another version while your sessions run. `SOURCE` is the address or the file of the new version, as for `uv tool install`. It works on Linux.

```sh
steer update https://github.com/niksavis/STEER-IT/releases/download/VERSION/FILE.whl
```

A version without this command, such as 0.0.3, gets the new one with `uvx`:

```sh
uvx --from SOURCE steer update SOURCE
```

- The new version goes into a new folder in `~/.local/share/steer-it/versions`. STEER-IT checks that it runs, then switches to it in one step. So `steer` and the hooks of Claude Code work at each moment. `uv tool install --force` removes the old version first, and a hook that runs then fails.
- A STEER-IT program that runs, such as the cockpit, keeps its version until you start it again. The first `steer update` after an install with `uv tool install` is different: a program that runs can then load parts of the new version. Start each one again after that update. The command says so.
- When the update fails or stops halfway, `steer` still works. Run the same command again.
- An old version is removed by a later update when it was replaced more than an hour ago and no running command names its folder. The cockpit and the server name it. A hook does not, but it ends long before. The version before the newest one stays.
- The paths in your hook settings stay the same. After an update, `uv tool list` does not show STEER-IT. `uv tool install --force` and `uv tool uninstall steer-it` still work.

On macOS, stop your sessions and run `uv tool install --compile-bytecode --force SOURCE`.

## Run the tests

Run the tests:

```sh
PYTHONPATH=src python3 -B scripts/run_tests.py
```

This runs each test file in its own process. For one file, use `PYTHONPATH=src python3 -B -m unittest tests.test_NAME`.
