# Session lifecycle and workers that run through trun

Status: being built under record steerly-ap1m2. Design record: steerly-y4ofn.

This note takes two ideas into STEER-IT:

1. A fixed lifecycle for a worker session. The idea comes from the fiber of cordis.
2. Workers that run their shell commands through `trun`, the command runner of the terminal project.

"Driving workers through trun" means in this note that a worker session started by STEER-IT runs its shell commands through `trun`. STEER-IT then reads the runs to find what the worker left running. STEER-IT does not send commands into a session itself.

For each idea, the note names the test or the measured run that proves it after the code is written. It is not a list of requirements.

## Why STEER-IT needs a lifecycle

STEER-IT starts, opens and stops sessions, but it does not record what a session made. When a session ends, or when the session that directed it ends, worktrees, branches and background processes stay. On 2026-12-08 the STEER-IT checkout held one merged worktree and two old branches that no running session owned. A Codex background service started by a test ran on after its session ended (record steerly-jr0v). Today a person must find and remove each one by hand.

## Part 1: the session lifecycle

### Sources

- cordis, `packages/core/src/fiber.ts` at commit `09f7b8f` (MIT licence, TypeScript). A fiber is the lifecycle of one loaded plugin.
- DeepSeek Harness, `vendor/README.md`, local patch P2 "lifecycle hardening" of its copy of `fiber.ts`. Read on 2026-12-08 from the default branch.

STEER-IT copies no code. cordis runs in one Node process. STEER-IT is a Python command with no server, so the lifecycle must live in files.

### States

A worker session has six states:

| STEER-IT state | cordis state (`fiber.ts:54-66`) |
| --- | --- |
| pending | PENDING |
| starting | LOADING |
| active | ACTIVE |
| failed | FAILED |
| ending | UNLOADING |
| ended | DISPOSED |

- **pending:** STEER-IT accepted the start and waits for what the session needs, for example a free worktree slot.
- **starting:** STEER-IT makes the effects of the session and starts the coding tool.
- **active:** the coding tool runs.
- **failed:** a start failed, or an undo failed at the end. The session holds a list of what is left. A person or a later `steer-it stop` acts on it.
- **ending:** STEER-IT undoes the effects of the session.
- **ended:** nothing of the session is left. The state is final. A new start makes a new session.

cordis has a seventh state, UPDATING (`fiber.ts:309-320`), for a plugin that changes its settings while it runs. STEER-IT leaves it out, because a running coding session does not change its tool, folder or parent. A change is a new session.

Allowed moves: pending to starting, starting to active or failed, active to ending, failed to ending, ending to ended or failed. Any other move is refused by name.

### Effects and their undo

An effect is a thing that a session makes and that must go away at its end. Each effect has one undo:

| Effect | Undo |
| --- | --- |
| worktree | `git worktree remove` with no force |
| branch | delete only when every commit is on the default branch of origin |
| lock | release the lock |
| background process | end its process group |
| Herdr tab | close the tab when it still has the name of the session |
| child session | end the child session |

STEER-IT writes an effect to the record of the session before it makes the effect. So an end that starts during a start finds the effect.

At the end, STEER-IT runs the undos one after another, in reverse order of registration. The last effect made is the first one undone. A background process that runs in a worktree was made after the worktree, so it ends before the worktree is removed.

cordis is less strict here. Inside one effect, it drains the undos serially in reverse order (`fiber.ts:493`). When a whole fiber unloads, it starts the undos in reverse order but runs them at the same time (`fiber.ts:794-795`). STEER-IT needs the strict serial order, because a worktree cannot be removed while a process still runs in it.

An undo never forces. A worktree with changes, or a branch with commits that are not on origin, stays. The session then goes to failed, and its record names the effect that stays and why. This keeps the rule that only work proved safe is deleted.

### The parent owns its children

Each session has at most one parent. A session started by the Orchestrator has the Orchestrator session as its parent. A session that the person starts has no parent.

When a child starts, STEER-IT registers the end of the child as an effect of the parent. cordis does the same: the teardown of a child fiber is an effect of its parent (`fiber.ts:257`). So the end of a parent ends its children first, in reverse order, and then undoes its own effects.

A parent can also die without an end, for example when its window closes or the computer restarts. STEER-IT has no server that sees this. So each STEER-IT command checks the parents of the sessions it reads. When the process of a parent no longer runs, STEER-IT marks the parent as ending and ends its children. A start holds the lock until the session is active, so a stop that finds a session in starting knows that its start died. It moves the session to failed and ends it. `steer-it stop` and `steer-it up` are the first commands that do this.

### Where the state lives

Each session has one record file in the folder `sessions` of the state folder of STEER-IT, named after the tool and the session name, for example `claude-plum.json`. The record holds the state, the parent, and the effects in the order they were made. STEER-IT writes it under its own file lock, `sessions/.lock`, and replaces the file in one step. It does not use the lock of the event log, because `steer-it start` holds that lock while it starts a tool, and a second lock of the same file in one process waits forever. The end of a child runs inside the end of its parent under the same lock. A second `steer-it stop` of the same session reads the record and joins the end that runs, or continues an end that was cut off by a crash.

### Lessons from DeepSeek Harness patch P2

DeepSeek Harness patched its copy of `fiber.ts` because cordis leaked effects when an end and a start ran into each other. The patch closes three such gaps. STEER-IT takes these rules from it:

1. Register the undo of an effect before the effect is made. An end that starts during the start then waits for the start and undoes all of it.
2. When a start fails, undo what it already made, in reverse order.
3. Refuse a new effect while the session is ending. Otherwise the new effect escapes the list that the end undoes.
4. Register a child session with its parent before anything else can see the child.
5. When one undo fails, run the others. Collect the failures and report them all.
6. A second stop joins the end that already runs. It does not start a second end.

### Verification after the code

| Idea | Proof |
| --- | --- |
| Six states and allowed moves | Unit test: every move not in the list is refused by name. |
| Strict reverse order | Unit test with fake effects: the undos run in reverse order, one after another. |
| Parent owns children | Unit test with fake drivers: a parent with two children ends both children before its own effects. |
| Parent that dies without an end | Test: kill the process of a parent. The next `steer-it stop` or `steer-it up` ends its children. |
| Undo before the effect (P2 rules 1 and 2) | Test: a stop during a start, and a start that fails half way. Neither leaves an effect behind. |
| No effect while ending (P2 rule 3) | Unit test: registering an effect on an ending session is refused by name. |
| One failing undo (P2 rule 5) | Unit test: one undo raises an error. The others still run, and the session goes to failed and names the effect. |
| A second stop joins (P2 rule 6) | Test: two stops at the same time run each undo once. |
| Crash during the end | Test: stop the end after the first undo. A second `steer-it stop` finishes it from the record. |
| Real sessions | Measured run: a Claude Code worker with a worktree and one background process. After `steer-it stop`, `git worktree list` and `ps` show neither. Repeat for Codex. |

## Part 2: workers that run through trun

### Source

`trun` is the command runner of the terminal project, records term-6lamu4 and term-kjbn0u. It is released in terminal v0.27.0 (commit `0aa023e`). This note relies on the contract in the help text of `terminal_setup/templates/trun.sh` at that release:

- It runs one command with `bash --noprofile --norc -c` in the current folder. Each run starts a clean shell, so no variable, alias or folder change carries over to the next run.
- The model sets when the command moves to the background with `-a SECONDS`, from 0 to 3600, default 120. A command that still runs then gets its own process group. trun prints its pid and its log file.
- The first line states the result: `[trun] exit N | L lines, B bytes | saved PATH`, or `[trun] background pid N | log PATH`.
- The printed output is at most 400 lines and 12,000 bytes from the head, and the same from the tail, with one line that says what was left out.
- The full output is saved in a file under `XDG_STATE_HOME/terminal/runs`, next to a `.cmd` file. The `.cmd` file holds one line each for `description:`, `folder:`, `async_after:` and `pid:`, and then `command:`. The `pid:` line came with commit `95bd4f9` (term-kjbn0u). For a background run, the pid is also its process group.
- Inside Claude Code, `-a` must be at most 590 and the Bash tool timeout above it. Otherwise Claude Code moves trun to its own background task.

### How STEER-IT uses it

1. **The worker is told, not forced.** The prompt that STEER-IT passes at the start tells the worker to run shell commands through `trun`. STEER-IT changes no settings of Claude Code, Codex or Copilot, so it adds no hook that refuses other commands. The share of commands that a worker runs through trun is measured first (see below).
2. **A background run is an effect of the session.** STEER-IT reads the run files of trun. A background run whose folder is in the worktree of the session is an effect of that session. At the end, STEER-IT ends its process group before it removes the worktree.
3. **The result line feeds the session view.** The first line of the newest run of a session tells the person whether its last command passed. It is short and has a fixed form, so STEER-IT can show it without reading the output.

### Reading the pid of a run

STEER-IT reads the pid from the first line of the `.cmd` file that starts with `pid:` and a space, before the `command:` line. The command can span several lines and can hold the same prefix, so STEER-IT stops reading at `command:`. A `.cmd` file without a line that starts with `pid:` and a space comes from a trun older than v0.27.0. STEER-IT then ends no process of that run on its own.

### Verification after the code

| Idea | Proof |
| --- | --- |
| A background run is an effect | Unit test with an invented run folder: STEER-IT lists the run of the worktree, and not a run of another folder. |
| End before the worktree is removed | Measured run: a Claude Code worker runs `trun -a 0 -- sleep 600` in its worktree. After `steer-it stop`, `ps` shows no such process and `git worktree list` shows no worktree. |
| Result line in the view | Unit test: the view shows the first line of the newest run of the session. |
| Workers use trun | Without the trun line: measured with `scripts/trun_share.py` (steerly-mx59f) in 14 transcripts of the long-running sessions of 2026-12-09 until 17:30 UTC. These sessions were not started by STEER-IT, so their prompt did not name trun. The first matcher found 3 of 9,023 shell commands through trun. The matcher of steerly-h8oc4 also counts trun after `cd X;`, `&&` or a pipe, and finds 11 of 9,023. It can also count the word trun in a heredoc, so 11 is an upper bound. 0 of 85 commands in scripts that ran longer than 5 seconds ran through trun. With the STEER-IT trun line (steerly-h8oc4, 2026-12-10): two Sonnet 5.5 workers did the same fixed task, and a hidden test passed for both. Run B started in the task folder and ran 1 of 5 shell commands through trun. Run A started in the STEER-IT folder by mistake and also loaded the STEER-IT instructions, and ran 1 of 8 through trun. In both runs the one command over 5 seconds (`./check.sh`) ran through trun, and no short command did. The API-equivalent cost was $0.24 (B) and $0.45 (A). Two runs give no rate. The user-level trun skill was listed in both runs, so the share is not the effect of the STEER-IT line alone. |
| trun inside the wall of Codex and Copilot | Measured run: inside bubblewrap, trun can write its run folder and STEER-IT can read it. Not known today. |
| Cost of one tool | Measured run, as the research of 2026-12-08 recommends: the same tasks with commands through trun only, trun plus a viewer for images, and the default tools. Record tokens, cost per task, cache hits and score, at least 3 runs each. |

## How this can fail

- A copied state machine without the P2 rules leaks child sessions and worktrees. The tests for the P2 rules guard against it.
- A strict undo leaves more sessions in failed than today. That is on purpose. The cost is more work for a person.
- A parent that dies is found only when a STEER-IT command runs. Until then its children run on.
- Workers can ignore the prompt and run commands without trun. Their background processes are then not found from run files.
- trun can change before its release. A change of the first line or of the run folder breaks the parts of STEER-IT that read them.

## Open decisions

1. Should trun write the pid of a background run to its `.cmd` file? Decided: yes. The Orchestrator accepted it on 2026-12-08 at 10:51 UTC, and terminal v0.27.0 writes it.
2. Should the use of trun be forced with a hook? Decided: no hook. Measure the share first. The Orchestrator decided it on 2026-12-08 at 10:51 UTC. A hook is a change of the settings of the tools, which needs the approval of the person.
3. Should STEER-IT delete a merged branch at the end of a session? Decided: yes, only after a command proves that every commit is on the default branch of origin. Otherwise it keeps the branch and reports it. The Orchestrator decided it on 2026-12-08 at 10:51 UTC.
