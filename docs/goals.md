# Goals of today

A goal says what a project delivers today and how you see that it is done. `steer send --order` needs a goal of today for the project of the order.

## Set a goal yourself

Run this in a terminal in the workspace. STEER-IT shows the goal and asks yes or no. Only yes writes it.

```sh
steer goal set --repo launch --goal "Put the start page online" --proof "git -C launch log -1"
```

The proof is one `gh`, `git` or `basicly` command that names the project. A project has one goal for each UTC day. To change it, add `--replace`.

## Confirm a goal that the Orchestrator asks for

The Orchestrator runs the same command. Then no question shows in its session. STEER-IT keeps the request, and `steer status` says that a goal waits. Read and answer it in a terminal in the workspace:

```sh
steer goal confirm
```

- `yes` writes the goal on the orchestration record.
- `no` refuses it. No tool can ask for the same goal again on that day.
- Any other answer, or Ctrl-C, leaves it waiting.

This works for an Orchestrator in Claude Code, Codex and Copilot. `steer goal confirm` refuses inside a coding agent. A program of the same user can still pretend to be your terminal, so this stops a mistake and not an attack.

A request holds the goal, the proof and a digest of both. When one of them changes before you answer, STEER-IT refuses the request and writes nothing. It does the same when the project gets another goal while the question is open, and when the text holds characters that a terminal does not show. A request ends with its UTC day, or when you set a goal for the project yourself.

## Settings that you can add

Without settings, you alone decide about each goal. The section `[goal]` of `.steer-it/workspace.toml` can add two things:

- `record` names the record whose section `## Repository goals` lists the anchors. Each goal must then name a record under an anchor. The Orchestrator in Claude Code can then also confirm a goal itself, with `--by-orchestrator`. STEER-IT must [prove that session as Orchestrator](usage.md#ask-for-a-decision); the name alone is not enough.
- `confirm` names a program in the workspace that asks you, in place of `steer goal confirm`. It needs `record` too.

[Check a goal](usage.md#check-a-goal) describes both.
