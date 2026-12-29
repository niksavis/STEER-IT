# A network of agents that works on goals

Record: steerly-lnxrvm.94825. The message store, `steer mail` and the hooks that bring messages to a Claude Code session in a terminal tab of STEER-IT are built. Everything else on this page is a plan for version 0.1.0. How each part works is in [the details](agent-network-details.md).

## What it does

You give goals and take the decisions that stay with you. Agents do the rest, in Claude Code, Codex and Copilot, over several repositories:

- An **Orchestrator** cuts a goal into items, gives orders, answers questions, checks the proof and lands the work.
- A **worker** takes one item at a time and works on it in a lane of its own.
- A **specialist** does one job for another session, for example a review.
- The **Overseer** watches how the network works, writes what it finds as an item, and restarts an Orchestrator that is full or slow.

Four rules hold the network together:

1. **The truth is on the disk, not in an agent.** Goals, items and their owners are in the tracker. Messages are in a store of STEER-IT. So each session can be replaced.
2. **Messages go through the store.** No agent types into the tab of another one. The sender sees if a message was delivered, read, and accepted or declined. The first two cost no tokens.
3. **Unknown is never "free", "gone" or "done".** When a program cannot tell, it takes nothing, closes nothing and sends nothing again. It tells somebody.
4. **STEER-IT changes no file of a tool.** What it must know for certain, it knows because it started the session. What only the tool knows comes through a small adapter that is given to one session at its start.

In 0.1.0 the Orchestrator and the Overseer run in Claude Code, because their text is private. Codex and Copilot are workers and specialists.

## Who may do what

One module holds this table. Each command asks it, and no command has a rule of its own.

| Action | Person | Orchestrator | Overseer | Worker | Specialist |
| --- | --- | --- | --- | --- | --- |
| start a session | each | a worker or a specialist for its goals, a second Orchestrator, the Overseer | a specialist for its own finding | one for its own goal (record 12) | no |
| end a session | each | workers and specialists of its goals, a silent Orchestrator, the Overseer; none that the person started | a specialist that it started | one that it started | no |
| restart at a clean point | each | workers and specialists of its goals, the Overseer, also when the person started them | an Orchestrator, also when the person started it | one that it started | no |
| take a session from outside into the network (`steer move`) | each, also the first Orchestrator | the Overseer and its workers, never another Orchestrator | no | no | no |
| give an order | no. The person gives a goal, or writes to a session | to a session that holds an item of its goals | no. It writes a finding as an item | no | no |
| take over a goal | gives it to an Orchestrator | a goal that has no living holder | no | no | no |
| give an item back | each | an item of its goals | no | its own | its own |
| answer a question | each | one that was sent to it or to its goals | one that was sent to it | one that was sent to it | one that was sent to it |
| read the page of a session | each | sessions of the network | sessions of the network | sessions of its goal | the session that asked it |
| answer a permission prompt, change a right | only the person | no | no | no | no |

- **An order needs the goal.** Several Orchestrators can live at the same time, each with its own goals.
- **Two levels.** A session that a worker or the Overseer starts cannot start another one.
- **Who asks** is known by the process, never by a name or by the text of a message.
- **Sessions opened outside STEER-IT** are only shown. They have no rights until `steer move` takes them over.
- **A clean restart** waits until no turn runs, the work is saved, and the session answered "ready". It keeps the conversation. So an agent with the right may restart a session that you started, but may not end it.
- **Nobody widens a right.** The table is part of the program and not a file to edit.
- **A refusal says why:** "W1 may not end W2: only the Orchestrator of this goal, now O2, or the person can."

A message is never your approval. It says so in its first line, no program reads an approval from it, and no adapter can answer a permission prompt.

## What happens when something dies

A session is alive or dead. A silent living session keeps its item. It is shown, and no clock takes work away.

| What dies | What happens |
| --- | --- |
| a worker | its orders and questions stay open, and each sender is told once. The next worker gets the item with the same lane, also with unsaved changes |
| a worker whose work waits for a check | the Orchestrator checks it first |
| an Orchestrator | its goals go to a living Orchestrator, or a new one starts. The new holder gets a page with the goal, the items, the open messages and the decisions |
| the Overseer | it is started again |
| the program that carries messages | the next command or the next look does the rest |
| the whole computer | the network stands still until you open STEER-IT. Then each session goes on with its name, conversation, item, role and rights |

**When a session comes back,** it gets each open message again, with the line "you may have seen this". Answers and notices wait for it. An order comes again as work only when a program sees that nothing changed in its record and its lane. Otherwise the session is asked if it is done.

**Only its answer or its sender ends an order.** STEER-IT never decides that. The orders of a dead Orchestrator stay open until it can have a successor.

**You can stop everything** with one action. Lanes, messages, goals and items stay.

## What reaches you

You answer one question for each repository, with the first goal: "May the team work here by itself and put finished changes on the main branch, once tests and reviews pass?" The answers are "work and land" (recommended), "work, land and release", and "work, but ask me before landing". You can change it. Until you answer, no team works there.

These things still come to you, each once and with a recommendation:

- a sign-in or a trust question of a tool
- spending above the limit
- a change of a permission or a rule
- a tag or a release, unless your answer allows it
- private notes that would go to another vendor
- goals that exclude each other, and a goal that nobody can go on with

Approved by the owner on 2026-12-25, together with the rights above:

- Private notes go to no other vendor unless you allow it.
- No new item starts from 90 % of a usage window. From 93 % the network saves its work and stops. You can change both numbers.
- Codex saves its work locally. A Claude Code session reads it and pushes it.

STEER-IT gives each session a list of commands that run without a prompt, at its start only. A tool refuses everything else instead of asking, so no worker stands still at night. The list never holds a push to the main branch, a forced push, deleting, settings or other folders.

## What is not covered

- **The rights stop mistakes, not a malicious program under the same user.** A Claude Code session has no wall and can write each file of the user. Codex and Copilot run in a wall.
- **Inside a model nothing can be proved.** The store hands a message over once. What the model does with it is not certain, so proof of work comes from tests, reviews and Git.
- **Work without a trace** in the record, the lane or a pull request cannot be found after a crash.
- **One computer,** Linux with systemd and bubblewrap. Without systemd a dead session cannot be replaced.
- **Not tested yet:** real Codex, a real power cut, and a takeover between real Orchestrators.
