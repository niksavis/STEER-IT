# Roles

A role tells a session what it is for. STEER-IT brings three: the Orchestrator directs the work, the Overseer watches how it runs, and a worker builds in one project. You need no other package for them.

## Start one

Make a workspace once: `steer workspace init FOLDER`, then `cd FOLDER` and `steer workspace add PROJECT` for each Git repository in it. For Claude Code, run `claude` once in each folder in which a role starts, sign in, answer that you trust the folder, and type `/exit`. Without that, Claude Code starts nothing and says `Workspace not trusted`.

The Orchestrator and the Overseer start in the workspace folder, the Orchestrator first:

```sh
steer start Orchestrator --role orchestrator
steer start Overseer --role overseer
steer attach Orchestrator
```

A worker starts in the folder of its project:

```sh
cd launch
steer start launch-work --role worker
```

In the workspace folder itself, STEER-IT refuses `--role worker` and names the projects, once the workspace has one. For work on the workspace itself, start a Claude Code worker in a Git worktree of it. STEER-IT refuses to start Codex and Copilot there. This check is newer than version 0.0.3.

The Orchestrator and the Overseer run in the background. To leave an attached Claude Code session, close its window: the session runs on. A Codex or Copilot session ends with its window. `steer stop NAME` ends a session. The Orchestrator and the Overseer can stop a session of their workspace when it rests and would lose nothing, and they give a reason: `steer stop NAME --reason TEXT`, with `--tool codex` or `--tool copilot` for those. A Claude Code session can do the same with a tab of STEER-IT that it opened itself. `steer status` shows who closed which session and why, for 24 hours.

To make a session that runs already the Orchestrator, run `steer move NAME --role orchestrator` once in a terminal and answer the question. The session goes on with its conversation, and it keeps the role after a restart. It does not get the text of the role or the check on edits: those come only with a start.

`--tool` chooses `claude`, `codex` or `copilot`, `--model` the model, and `--prompt FILE` the first message. Then talk to the Orchestrator. Tell it what you want in your own words.

One Orchestrator runs at a time, for all workspaces of your user. Use Claude Code for the Orchestrator and the Overseer today. In Codex and Copilot, `steer brief` and the commands of the Overseer refuse, because they show private notes. Start the Orchestrator before the Overseer: without a running Orchestrator in Claude Code, STEER-IT refuses each tool call of the Overseer.

## Save your choices

This part is newer than version 0.0.3. There, give the options at each start; `--autocompact` works only in a `steer up` file.

STEER-IT keeps your choices for the Orchestrator and for the Overseer. Add `--save` once:

```sh
steer start Orchestrator --role orchestrator --model opus --effort high --autocompact 200k --prompt first.md --save
```

The next `steer start Orchestrator --role orchestrator` uses the same tool, model, effort, size and first message, and says so. `steer up` does the same for a session with `role = "orchestrator"` in its list.

- An option that you give wins for that one start.
- `--save` keeps exactly the options of its command. So the command with `--save` and no other option clears the saved choices.
- With another `--tool`, only the saved first message is used, because a model belongs to its tool.
- `--unsaved` starts without the saved choices and leaves them as they are.
- Full access is never saved. An agent session cannot save.

In the cockpit, press `s`, then `Ctrl+R`, and choose the role. The panel shows the saved tool, model, effort, size (`Compact at`) and first message of that role. Change what you want and press Enter: the start saves what the panel shows. A start with a tracker record saves nothing, because the message then holds that record.

`--autocompact` is the size at which the tool shortens the conversation, from 100k tokens. The 200k in the example is a choice, not advice. Without a given or saved size, STEER-IT passes none and the tool uses its own default. For Claude Code that is about 367,000 tokens, in some cases more, with a model of 1 million tokens, such as Opus 4.7 or Sonnet 5 and later (read in December 2026). Codex does not name its default. Claude Code and Codex take the option. Copilot has no such setting: it shortens at a share of the conversation size, which the variable `COPILOT_BACKGROUND_COMPACTION_THRESHOLD` sets.

## One task, one session

The built-in Orchestrator starts a new worker for each new task, and gives a running worker only more work on the same task. A long session costs more: it is shortened again and again. When the task is delivered and cleaned up, the Orchestrator closes the worker in the same turn with `steer stop NAME --reason TEXT`. For a Codex or Copilot worker it adds `--tool codex` or `--tool copilot`. When STEER-IT cannot prove that the worker rests, it refuses and says why, and the Orchestrator asks you. A resting session stays open only when its task is open and the rest is shorter than about 4 hours.

## The Orchestrator changes no project

This check is newer than version 0.0.3. There, only the text of the role tells the Orchestrator to change no project.

In Claude Code, STEER-IT refuses each edit that the Orchestrator makes in a file of a listed project or of a worktree of it. The refusal names the project and the way through a worker. This also holds for its subagents and for a role file of your own. Files of the workspace itself stay free, and a worker is never refused.

The check belongs to `--role orchestrator` and `--agent orchestrator`; a session with only the name `Orchestrator`, or one that got the role while it ran, does not have it. It covers the tools that edit a file. It does not read shell commands, so it stops a mistake, not an agent that sets out to get around it. When the check cannot read the list of projects, it refuses each edit and says so. A session that runs already gets the check at its next start.

## The Orchestrator hears that the computer is overloaded

This part is newer than version 0.0.3.

In Claude Code, STEER-IT adds one line to a prompt of the Orchestrator when the computer runs short. You change no settings file for it. The session needs the role, whatever its name, or the name `Orchestrator` with the hook `steer hook --state`. `steer status` shows the same line:

```text
Computer: load 41.6 on 32 cores (limit 32), 24.1 over 5 minutes (limit 24)
```

The line comes when one of these is true:

- The load of the last minute is above the number of cores, and the load of the last 5 minutes is above three quarters of it.
- Less than 10% of the memory is free, or less than 10% of the disk that holds the folder of the session.
- The temporary folder is in memory and more than half full.

STEER-IT only reports. It ends no process, stops no session and does not name the cause. A value that it cannot read is `not known`: the Orchestrator hears that once in a session, and `steer status` says it each time. The line comes with a prompt or a message, so it does not come while nobody writes to the Orchestrator. When your own settings run `steer hook --state` too, the line can come twice. A session that runs already gets the line after its next start.

## The Orchestrator hears that a worker is idle with an open task

This part is newer than version 0.0.3.

A worker can end its turn with work left and ask nothing. In Claude Code, STEER-IT then wakes the Orchestrator with one line, also when no session works and nobody writes:

```text
Idle: orchard-login holds orchard-12 and is idle for 15m (limit 15m)
```

The line comes when a session is idle for 15 minutes and holds a task: a record that it claimed in the tracker, or the task that it saved with `steer state set --item`. A saved task that the tracker shows as closed does not count. The line does not come for a session that waits for your answer, for the Orchestrator or for the Overseer. Each session is named once for each time that it goes idle.

For a Codex or Copilot session the line leaves out the name and the task. When STEER-IT may not read the session files of that tool, it cannot tell that such a session is idle, and no line comes.

STEER-IT sends nothing to the worker. The Orchestrator decides the next step, so each line costs one turn of it. A session that waits for the end of a long job can be named too.

The hook `steer orchestrator watch` starts each time that the Orchestrator ends a turn. It looks once a minute, one runs at a time, and it ends with the session. It runs on Linux only. You change no settings file for it. A session that runs already gets it at its next start.

## Use your own text

A role file in your repository wins over the one that STEER-IT brings. The name of the file is the name of the role. Any other name makes a new role, such as `reviewer`. The first file found counts:

| Tool | Where it looks |
| --- | --- |
| Claude Code | `.claude/agents/ROLE.md` in the repository, then `.agents/roles/ROLE.md` there, then `~/.claude/agents/ROLE.md` |
| Codex | `.agents/roles/ROLE.md` in the repository |
| Copilot | `ROLE.agent.md` or `ROLE.md` in `.github/agents` or `.claude/agents` of the repository, then `agents` in your Copilot home |

Copilot itself prefers the file in your Copilot home when both exist, so STEER-IT then starts nothing and names both files. It does not read `.agents/roles`. When only that file exists in the repository, STEER-IT names the file to write and starts nothing.

A file in `.agents/roles` holds at most 60,000 bytes of text. A line break, a quote and a backslash count as two. The built-in texts are in the folder [roles/agents](../src/steer_it/roles/agents). Copy one to start your own.

## How each tool gets the text

| Tool | How |
| --- | --- |
| Claude Code | the text is added to its own instructions; the Overseer runs as an agent with two hooks, so STEER-IT checks each of its tool calls |
| Codex | the text goes into `developer_instructions` |
| Copilot | the text is an agent of a local plugin folder in the package |

An Overseer file of your own in `.claude/agents` or `~/.claude/agents` needs these hooks too. STEER-IT adds them to the built-in text and to `.agents/roles/overseer.md`, and to no other file.

The Overseer looks again every two hours. To change that, write `.steer-it-private/overseer/rules.md` in the workspace with a line such as `cadence: 1h` between two `---` lines. In version 0.0.3 the file is `.basicly-local/overseer/rules.md`.

## The private folder

This folder is newer than version 0.0.3, and so is `steer lessons` in a new workspace.

The folder `.steer-it-private` in the workspace holds the lessons of `steer lessons` and the rules, the memory and the state of the Overseer. `steer workspace init` makes it, and each start of Codex or Copilot makes it when it is missing. The folder has an ignore file of its own, so Git does not show it and you change no `.gitignore`. Do not force it into a commit: STEER-IT does not start Codex and Copilot in a repository whose Git history holds a file of it.

Codex and Copilot sessions that STEER-IT starts cannot read, move or change the folder. `steer memory ask --private` also searches the open lessons, but never for Codex and Copilot.

In a workspace from an earlier version, end the Codex and Copilot sessions that run there, run `steer workspace init FOLDER` once, and start the sessions again. The command keeps everything that is there. The earlier folders `.orchestrator/lessons` and `.basicly-local/overseer` stay in use when they hold these files. To change to the new folder, run `mv .orchestrator/lessons .steer-it-private/` and `mv .basicly-local/overseer .steer-it-private/` in the workspace.
