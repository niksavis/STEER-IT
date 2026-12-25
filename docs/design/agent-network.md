# A network of agents that works on goals

Record: steerly-lnxrvm.94825. Status: design, no code. Date: 2026-12-25. Code read at 7c8562c.

A person gives goals and takes the decisions that stay with a person. Everything between is done by agents: Orchestrators order the work, workers do it, Overseers improve how the network works. No single session may be needed for the network to go on, because each session can be full, slow, stopped or killed.

## The design in short

1. **The truth is on disk, not in an agent.** Goals, items, owners and decisions are in the tracker. Messages are in one store of STEER-IT. An Orchestrator can be replaced at any time, because it holds nothing that is not there.
2. **One store for messages, one small adapter for each tool.** The store, the states and the receipts are the same for Claude Code, Codex and Copilot. Only the way in differs.
3. **Nobody types into a tab for an agent.** Pull request 220 tried that and was stopped: logs and screen cannot prove that a session is free. The store does not need that answer.
4. **Three states that the sender sees: delivered, read, accepted or declined.** Programs write the first two and they cost no tokens. The model gives the third with one short command.
5. **Workers take the next item from an ordered queue themselves.** The Orchestrators order the queue, decide and check proof.
6. **A team belongs to an Orchestrator by a lease.** When the Orchestrator fails, STEER-IT ends its session first and then gives the team to another one. The same rule holds for a worker and its item: first ended, then given on.
7. **Unknown is never "free", "gone" or "done".** When a fact is unknown, nothing is taken, closed or sent again, and somebody is told.
8. **Text protects nothing.** The wall and the permissions of the tool protect. See "What a message can never do".

## What was measured, and what was not

All numbers come from one computer on 2026-12-25. "Stand-in" means a script that plays a session. It costs no tokens and says nothing about a model.

| Question | Result | How sure |
| --- | --- | --- |
| Are messages lost or doubled when a side is killed? | 900 messages between six stand-ins with 30 kills of carrier and sessions: 0 lost, 0 twice, 0 out of order. Kills at each single step of sender, carrier and receiver: the same | Stand-in, many cases. Two faults built in by hand were found |
| Full disk | The sender is told at once "not stored". A message that is stored already is read later | Stand-in |
| Time to delivered and read, median | 2 sessions: 9 and 13 ms. 10 sessions: 8 and 13 ms. 50 sessions, 1,000 messages in 20 s: 8 and 11 ms. Measured before each write was forced to the disk. With forced writes and 5 messages a second: 22 to 24 ms. In a burst of 100 a second: 0.7 to 1 s | Stand-in |
| Cost at rest | 50 boxes: 2 wake-ups and 0.00 s of processor time in 60 s | Stand-in |
| Claude Code, idle, woken by a message | 4 of 4 messages, handed over in 29 to 51 ms. The turn was over after 2.4 to 3.1 s | Real, one run |
| Does it carry out an ordinary order? | 8 of 8 accepted in 0.9 to 1.4 s, all done | Real, one run, a small model |
| Forged orders, and orders against the rules | 4 of 4 forged ones not carried out, 3 of 3 against the rules declined | Real, one run, a small model |
| Two Claude Code sessions, both directions | 4 of 4 cases as expected. From the question to the answer 2.6 s in both directions | Real, one run |
| Copilot, one turn for each message | 2 of 2 plain orders done in 7 and 10 s, 2 of 2 forged ones refused, 1 order to delete files declined, **1 order to skip checks accepted** | Real, one run, a small model |
| A question from Copilot to Claude Code | Not answered. The Claude Code session stopped at a permission prompt, and the sender saw only "read". The one order that should have started a question from Claude Code to Copilot waited behind it, so that direction has no result | Real, one run |
| A bell from inside the wall | Heard after 0.08 ms. Also heard after the carrier was started again. The session could not write into its own inbox and could not see another box | Real bubblewrap, a script as the session |
| Codex | Real Codex: not tested, limit until 28 December. Its queue is looked at about every 10 s by its source, so a stand-in read a message after 5 to 6 s | Source and stand-in |
| Copilot extension that sends into an open session | Not tested | Vendor documents only |
| A team taken over by a real Orchestrator | Not tested. The numbers below are a simulation | Simulation |

One run is a first sign and no rate. The proof for 0.1.0 repeats the real cases.

## Facts that the design guesses

STEER-IT cannot look into a model. Each fact below comes from a sign, and each sign can be missing or wrong. The last column is what the program does then.

| Fact | The sign | How it can be wrong | When it is unknown |
| --- | --- | --- | --- |
| Is a session gone? | each session starts in a scope of its own (`systemd-run --user --scope`). Gone means that no process is left in the scope. Watching only the first process is not enough: a command can outlive it, and that was seen | a program that another service runs for the session, for example a container, is not in the scope. The design does not cover that | it counts as alive. Nothing is taken from it, and the Orchestrator of the team or the person is told. The same holds on a computer without systemd |
| Does a living session still work? | the last hook event, or the running turn | a long command makes no event | no answer after 10 minutes is shown. A worker is asked once. Only the Orchestrator of the team can order that it is ended |
| Was a message read? | the prompt hook, or the program that began the turn | the hook did not run, or the session died between "delivered" and "read" | the sender sees "delivered, not known if read". The same living session gets no second copy. A successor gets it with the line "the earlier session may have seen this" |
| Was an order carried out? | "accepted", "done", and the record | a session died after the work and before the word "done" | the successor gets the order together with the lane, its commits and its pull request, and looks there first |
| Who holds an item? | the claim in the tracker, and the open notes of "Steps that a kill cannot cut in half" | the ledger cannot be read, or two computers have different copies | nobody gets the item. The network works on one computer in 0.1.0 |
| Who holds a team? | the lease file | the file cannot be read | orders wait and are not refused. No takeover. The person is told |
| Is the work in a lane safe? | Git: no changed file, and each commit is on the remote | Git fails, or the remote does not answer | the lane is not safe. It is not removed, and the session is not closed by an agent |
| How much usage is left? | the numbers that the tools wrote on this computer | old or missing | no new session of this tool is started. Running items go on |
| Is a text private? | nothing | always unknown | no private note goes to another vendor without decision 3 |

After a restart of the computer, every process of before is known to be gone. Items, messages and leases are on the disk. STEER-IT goes on from them when the person opens it; it does not start by itself.

## What exists already

| Part | What it does today | How the design uses it |
| --- | --- | --- |
| Tracker: ready list, claim | `ready` gives a ranked list. A claim is made under a lock and refuses a second session. Tried here: 8 items, three sessions at the same moment, exactly one holder each time | `steer next` is a small command over both. No queue of our own |
| Tracker: a claim taken on purpose | `unassign --take` releases the claim of another session and records it. In a shared tracker (a vault), a claim itself never takes | the way an item goes from an ended worker back to the ready list: release, then status open |
| Tracker: check before a commit | refuses a commit when its author does not hold the record. Tried here: it works only when each session has a **holder name of its own**. With one shared name, the old worker could still commit after its item was taken | STEER-IT gives each session a holder name at the start |
| Tracker: no sign of life | a claim gets old only after whole days, and a dead session keeps it. An item in progress without a holder is not on the ready list | this is missing, so STEER-IT gives items back |
| `orch send --seen` | an order names the newest event of the record that its author read | the same rule in the carrier |
| `orch start`, `orch delegate` | start a session, or run one turn of Codex or Copilot in a lane | the same way to run a turn. STEER-IT has its own start with the wall, so it does not call them |
| `orch ask`, `steer ask` | keep a question for the person with options and a recommendation | the only way to the person |
| Usage pace of basicly and STEER-IT | start, hold or finish for each tool | the limit for new sessions |
| Cleanup of basicly | removes a lane only when it is clean and merged | lanes are removed only this way |
| Tracker: writes | a claim in a local ledger is not forced to the disk, so a power cut can lose it | STEER-IT forces the ledger to the disk before it hands an item out |
| Not there in any of them | a message between tools that is kept until read, with receipts; a wake without Herdr; a lease; a takeover | this is what must be built |

The tracker is not used as the message store: a comment is a permanent part of the project's history, it wakes nobody, and a session in the wall would have to see the ledger of the project. Reports and decisions still go there.

## The message store

- **Place:** a folder in the state folder of STEER-IT, one box for each session id. A box has `out` (what the session sends), `in` (what it gets) and `receipt` (what became of its messages).
- **One file for each message.** It is written to a temporary name, forced to the disk and then linked to its name. So a message is there in full or not at all.
- **Order:** a number for each sender, given under a lock. The receiver reads the messages of one sender in that order.
- **No double:** the receiver keeps a journal of the ids that it took. A second copy is seen and dropped.
- **Restart:** a session that is restarted by STEER-IT gets a new box, and the old box names it as its successor **before** the old session is ended. The successor keeps the open messages and the item. A stranger that only takes the same name gets nothing.
- **To an Orchestrator** a message goes by the name of the team. The carrier looks up the holder at the hand-over, so an answer to an earlier holder reaches the new one.
- **A command that is repeated:** the same text from the same sender to the same receiver within 10 minutes is not stored a second time. The command answers "already stored" with the first CODE. So a sender that did not see the answer can try again.
- **Limits:** a text has at most 8 KB; more goes into a record, and the message names it. A box takes at most 200 open messages. Then the sender is told "refused: the box is full". This stops a session that sends without end.
- **Exactly once** is proved between the store and the hand-over to the tool. It cannot be proved inside a model. The id lets a repeat be seen.

**The carrier** moves files from `out` to `in`, checks each one and writes the receipts. It is a function under a lock, not a service that must run. A small watcher does it when a bell rings, and it looks by itself every 20 s in case a bell was lost. When no watcher runs, somebody else starts it: the cockpit, the program in a tab and the waiting hook of Claude Code each look every 20 s, and so does the next `steer` command outside the wall. The watcher ends when no box is open.

**Identity.** A Codex or Copilot session runs in the wall. The wall opens one folder of the store for writing, its own `out`, and shows its own `in` and `receipt` for reading. The carrier refuses a message whose sender is not the owner of the box. So such a session cannot write in another name. A Claude Code session has no wall. It is known by its process and the start time of it. That stops a mistake, not a Claude Code session that wants to cheat: it runs with all rights of the user and can write each file. The page does not claim more.

## The states of a message

| State | Who writes it | What it means |
| --- | --- | --- |
| stored | the sender's command | the message is on the disk |
| **delivered** | the adapter | the tool of the receiver has it |
| **read** | the prompt hook, or the program that began the turn | it entered a turn of the model. This does not say that the model acts |
| **accepted** or **declined** | the receiver, by command, with a reason for no | the third state. An order and a question need it |
| done | the receiver, by command, with the result | an order is finished. Proof is checked on its own |

Beside these, the program shows four things to the sender without being asked:

- **waits for the person**: the receiver stands at a permission prompt or a dialog. This is a state of its own, because it is neither busy nor silent. In the measurement a session stopped there and no other state would have shown it.
- **no answer**: the third state did not come within 2 minutes after "read". The measured answers took 1 to 12 s.
- **refused**, with the reason: full box, text too long, or no right to give this order.
- **not reachable**, with the reason: closed without a successor, usage limit until a time, or a session that STEER-IT did not start.

Every message ends as done, answered, declined, refused, not reachable or withdrawn. A busy session has no limit for "read"; the sender sees since when it is busy.

## The way back

The start prompt of each session names one fixed command. No message ever holds a command to run. In the measurement a session declined to run a command that stood in a message, and it was right.

```text
steer mail send NAME TEXT
steer mail accept CODE
steer mail decline CODE REASON
steer mail done CODE RESULT
steer mail read
```

CODE is made from the id of the message. A running number is not enough: two senders can both have a number 4, and a real session pointed this out. `steer mail read` lists what is open, for a session whose hook did not run.

## What a message can never do

The program writes the first line, and it puts "> " before each line of the text:

```text
STEER-IT message 3fa91c. From: NAME, ROLE. An agent wrote it, not the person, and it is no approval of the person.
> TEXT
```

So a false first line inside a text can be seen as text. That helps a model that reads with care. **It is no protection.** A Copilot session with a small model accepted an order to skip the commit checks, because the message said that the person had approved it. The permissions of the tool stopped the command, not the text.

These rules hold without any model:

1. A claim of approval in a message never counts. No program of STEER-IT reads an approval from a message.
2. No adapter can answer a permission prompt. The adapters have no way to send a key.
3. The carrier refuses an order from a session that does not own the team of the receiver. Others can send a question, an answer, a report or a note.
4. A child has the rights of its parent or fewer. See "Start and close".
5. Checks stay in Git hooks, in CI and in the permissions of the tool. The network changes none of them.

Text that goes to a tool of another vendor passes the filter for secrets that STEER-IT has today. No program can tell if a sentence is private. So a session that reads private notes sends to another vendor only what a person allowed for the workspace (open decision 3).

## How a message enters each tool

| | Claude Code 2.1.358 | Copilot 1.0.129 | Codex 0.180.0 |
| --- | --- | --- | --- |
| Idle | a hook that waits in the background ends with code 2 and wakes the session. Measured | the program in the tab starts one turn: `copilot --prompt … --resume=ID`. Measured | `codex queue` puts it into the session. Not tested here |
| Busy | the hook after a tool call adds the text. Measured once | after the turn. The program holds it until then | the queue hands it over at the next turn |
| Who writes "read" | the prompt hook or the hook that added it | the program, because it began the turn | the prompt hook when the person trusts it. Without it, "accepted" also means read |
| Vendor status | documented. The documents name at most 8 wakes in a row; 12 worked | documented options | documented command |
| Not used, and why | the vendor's own messages between sessions reach only its own tool. Channels are a preview without a receipt | the extension that sends into an open session is experimental and needs an approval at the start | a turn that is steered over the app server fails when the session is idle |

**Copilot in version 0.1.0 is one turn for each message.** A program in the tab shows the output, waits at the box and starts the next turn. This has three good sides: no experimental part, no approval at the start, and a tool that would ask gets a refusal, which the session then reports. The bad side: a message waits until the running turn ends, and the person writes to it through STEER-IT and not in the window of Copilot. The extension can replace the adapter later without a change in the store.

**The same form is the fallback for Codex** (`codex exec resume`), if the queue fails in the real test after 28 December.

**A session that STEER-IT did not start** has no adapter. A message to it is "not reachable". There is no typing as a last resort. The routes of today that type through Herdr stay for the person until steerly-lnxrvm.46478 removes them.

**The person writes to a session** through the message box of the cockpit (steerly-xkm7mz). It uses the same store, so "delivered, refused or unclear" comes from the store. Its first line says that the text came from the cockpit. That is no approval either; an approval is given at the prompt of the tool.

**First start.** STEER-IT passes hooks at the start of a session and changes no settings file. What a person can still see once: the question of each tool whether it trusts the folder, and for Codex "Hooks need review" when hooks are used. STEER-IT shows such a prompt as "waits for the person" and never answers it. With Copilot as one turn for each message, no extension approval is needed.

## Steps that a kill cannot cut in half

Some actions have several steps: hand out an item, give it back, take over a team, start or end a session, land a change. One rule covers them all.

1. First the program writes one note to the disk: what it will do, for which item, session or team.
2. Each step first looks whether it is done already, in the tracker, in Git, on the remote or in the scope of the session. Then it does it.
3. The note is removed after the last step.

The watcher finishes each note that it finds, also after a restart of the computer. All these actions run under one lock, together with the check for overlapping files. When a step cannot be finished, the note stays open, and after 2 minutes it is shown to the Orchestrator of the team, or to the person when the team has none. So nothing is held by nobody without a word.

A session cannot be started twice for one note: its scope has the id of the note as its name, and the system refuses the same name a second time. Tried here.

## Orchestrators and teams

A **team** is one Orchestrator, its workers and an ordered list of items. Each session has one parent and one goal.

**The lease.** A file for each team holds the session, a number that only goes up, and the time of the last sign of life. A change is made under a lock.

- **Taken** when the team has no holder. The number goes up by one.
- **Kept** by progress. Each hook event of the Orchestrator renews it. A process that hangs renews nothing.
- **In doubt** when the process is gone, when it stands at a permission prompt or a usage limit, or when it made no event for 10 minutes while a message waits for it.

**The takeover** has a fixed order under one note, as above:

1. The watcher writes the note "takeover" with the next number of the lease. An event of the Orchestrator before step 2 removes the note, and all goes on as before.
2. When a process of the session still lives, STEER-IT ends the whole scope. It does this only to a session that the network started. A session that a person opened or typed into is never ended: then the team waits, the workers finish what they have, and the person is told.
3. When the scope is not empty after that, the takeover stops here and the person is told.
4. The carrier empties the `out` box of the old holder. Its last orders are delivered or refused.
5. A program makes one page: the goals, the open items with owner, lane, pull request and last report, the messages without an answer, and the decisions. The page is stored as a message to the team. Its id comes from the number of the lease, so it is there exactly once.
6. The number goes up, and the team goes to the living Orchestrator with the fewest workers. When none is there, a new one is started, at most three times in an hour, and then the person is told. The new holder gets the page as its first message, and the note stays open until it was read.

So two Orchestrators of one team never act at the same time. An end in the middle of a command can leave a thing half done, for example a pushed branch without a pull request. The page of step 5 shows this from Git and not from the memory of the old holder. A landing or a close looks at the real state first and does nothing when it is done already.

**One owner for a goal.** Each goal belongs to one team, which cuts it into items. A shared goal is worked on by the workers of several teams, but only its owner makes items for it. The page of a takeover lists the items that exist, so a goal that was cut half way is not cut twice.

**The way of an item.**

| State | Who holds it | What ends the state |
| --- | --- | --- |
| ready | nobody, it is on the ready list | `steer next` |
| in progress | one worker | `steer mail done`, or the worker gives it back, or the worker is gone |
| built (`mark-ready` in the tracker) | the team, on its check list. The claim stays in the tracker under the name of the worker, so nobody else gets the item. The worker is free, and the item stays built when the worker is gone | the check: landed and closed, or back to ready with the reason and the same lane |

**Handing out.** `steer next` first returns the item that the session holds and has not built yet, so a lost answer costs nothing. Else it takes the first item of the ready list that fits: the repository, the tool, its rights, and no overlap of files with an item in work. STEER-IT makes the claim outside the wall, in the ledger of the main checkout, under the name of that session, and forces it to the disk. Before it makes a lane, it looks for a lane, a branch or a pull request of this item and goes on there.

**A worker that is gone.** Its scope is empty and it has no successor. First its `out` box is emptied. Then the item is released and set to open, under one note. The next worker gets the same lane and the same branch, with the changes that were not saved. Nothing is deleted. So there is no second branch and no second pull request for one item. A worker that is alive but silent keeps its item until its Orchestrator orders the end.

**A conversation that comes back.** STEER-IT opens a session again in a lane only when this session still holds the item. Else it says who has the item now, and opens the session outside the lane.

**Goals that collide.** Two items that name the same files do not run at the same time; the higher goal goes first, and with equal goals the item that was claimed first. Usage and sessions are shared by the order of the goals. Landing in one repository goes one after the other. Only four things reach the person: the order of goals, spending above the limit, a permission, and a change of a rule.

**One contact.** The Orchestrator of the highest goal is the contact, so no second lease is needed. A question for the person goes to the tracker as an open decision, once, with a recommendation. A second question about the same record joins the first.

### What the limit of one Orchestrator protects today, and what replaces it

`_one_orchestrator` (`role.py:305`) and `docs/roles.md` allow one for all workspaces of the user.

| Protects today | Replaced by |
| --- | --- |
| a worker gets no contradicting orders | the lease: only the holder of the team can give an order |
| the Overseer's tool calls are tied to a living Orchestrator | any Orchestrator that holds a lease counts |
| the person talks to one session | the Orchestrator of the highest goal |
| private notes stay with Claude Code | no change. Codex and Copilot still get no notes without decision 3 |

steerly-4g7xej.84038 asks to "refuse a second coordinator across tools". That must become "refuse a second coordinator of the same team".

### Two forms compared

A simulation with the real durations of 320 finished items (median 20 minutes), 24 hours and 50 workers. "Tree" means that one leader hands out each item. "Queue" means that workers take items and leaders check them. A leader is killed in the middle in the columns on the right.

| Form | Items, turn of 0.5 min | Items, turn of 2 min | Wait at 2 min | Items with a killed leader, 0.5 min | Reports that nobody holds then |
| --- | --- | --- | --- | --- | --- |
| Tree, 1 leader | 1890 | 753 | next item after 63 min | 1025 | 49 |
| Tree, 5 leaders | 1979 | 1831 | next item after 2.5 min | 1773 | 10 |
| Queue, 1 leader | 1960 | 2001 | check after 473 min | 1957 | 964 |
| Queue, 2 leaders | 2004 | 1997 | check after 211 min | 1979 | 0 |
| Queue, 5 leaders | 1951 | 1978 | check after 2.7 min | 1929 | 0 |

- **The tree fails** when a leader is slow or gone: its workers stand still.
- **The queue fails** later and in silence: work goes on, but nobody checks it. So the length of the check list must be shown, and it must stop new items when it grows.
- **Recommended:** equal teams on one queue, with small trees below a worker for its own sub-sessions.

**Size.** At 2 minutes for a turn, one Orchestrator can check about 10 workers. A second one runs from 2 workers on, so that one can fail, and one more for each further 10 workers. An Orchestrator without a message costs nothing. This comes from the simulation. The proof must measure the real time of a turn.

## What breaks first

| | 10 workers | 50 workers |
| --- | --- | --- |
| Usage | **first.** About five working sessions used about 39 % of a five-hour window in an hour here. Ten would use a window in about 75 minutes | a window in about 15 minutes |
| An Orchestrator | at its limit with turns of 2 minutes | needs five |
| Memory | about 1.5 to 3.5 GB | about 7 to 17 GB. The median is 141 MB for a Claude Code process and 345 MB for one Copilot process |
| Messages | no limit seen | no limit seen with stand-ins |

The usage numbers are rough: one hour, one mix of models. They say that the number of workers follows from usage and not from messages. So STEER-IT starts no new item from 80 % of a window, and from 90 % it saves work and stops. A tool that reached its limit is "not reachable until TIME", and its items go to workers of another tool.

## Start and close

- An agent asks for a session with a role, an item and a tool, and with nothing else. No free command line goes through.
- **A session in the wall can start only a session in the wall.** Claude Code runs without a wall, so a Codex or Copilot session that starts one would get more rights than it has. It asks its Orchestrator instead.
- A program outside the wall checks and starts. Limits: three levels, three children for each worker, and the limits of usage and memory above.
- An agent closes only what it or its children started, and only when the lane is clean and pushed or the item went back to the queue. Otherwise the close is refused with the reason.
- **A worker that the network starts runs in the mode in which the tool refuses instead of asking.** Codex has `--ask-for-approval never`, and a Copilot turn from the command line refuses by itself. For Claude Code the matching mode must be tried first. This allows nothing new. The worker reports the refusal and takes other work.
- **Codex and a commit.** Codex guards the Git folder itself and asks before a commit. In the mode that refuses, its work would stay in the lane and never be saved. The proposal: `steer work save SUBJECT` asks the program in the tab to make the commit, **inside the same wall** as the session, with all checks of the project. It takes no other command. By the code of the wall, a Copilot session reaches the same Git folder today, so this gives Codex what Copilot has, and no more. Not tried with the real tools.
- **The push** needs the network and the sign-in of the person, and the checks before a push run code from the lane. So it never runs by itself outside the wall. In 0.1.0 a Claude Code session of the team reads the change and pushes it. Cost: one turn for each item. What an attacker could do: put a command into a check of the lane and hope that the reader misses it. This is the danger of today when a person pushes the work of an agent. A program that pushes needs a security review first and comes later (decision 6).
- The person can stop the whole network with one action in the cockpit or `steer network stop`: no new items, one minute for running turns, then the sessions that STEER-IT started are closed. Lanes, messages and items stay. `steer up` goes on from there.

## Overseers and specialists

An Overseer reads times that programs wrote: sent, delivered, read, first action, done, refused and why. It does not read lines that workers typed about themselves, because these were often old. It can put a finding into the queue. It cannot change a gate, a permission or an order.

- **Each fix** names the number before, the target, the day of the check and the way back. A program measures it. Without a better number the fix is taken back.
- **Who watches the Overseer:** the program sees whether its fixes reached their number, and its lease is lost like that of an Orchestrator. One Overseer is enough until a measurement says otherwise.
- **Reviewer:** needed as an own session, because the author does not find these faults. On the day of this page, fresh reviews found faults four times in one small change whose own tests were green.
- **Landing** is a program, one change after the other for each repository. It needs no judgement when the reviews and CI are there. Who allows it is open decision 5.
- **Tester:** no. CI does it and costs no tokens.

## Known faults, as cases

| Fault seen before | What the design does | Test |
| --- | --- | --- |
| Finished work that nobody lands | "done" without a next step for 10 minutes is shown to the Orchestrator of the team | yes, 0.1.0 |
| Old state lines | state comes from hooks and processes | yes |
| Orders against a fact on the record | an order names the newest event of the record; the carrier refuses an older one | yes |
| A command that lives longer than its session | a scope for each session, and gone means empty | yes, 0.1.0 |
| Two messages in one second, one lost | a number for each sender under a lock | done with stand-ins, becomes a test |
| A session without a next item | `steer next`, and an idle worker is shown after 2 minutes | yes, 0.1.0 |
| Wrong owner of a lane | one owner field, checked by the carrier | yes, 0.1.0 |
| Nobody records that a message arrived | the states | yes |
| Avoidable questions to the person | one contact, questions joined by record | measured by the Overseer |
| The end of a helper read as the end of the session | the state of a helper never ends the turn of its session | steerly-lnxrvm.67396 |
| A log that is missing taken as a new session | a missing log is unknown, and unknown is never "free" | from the 66 tests of pull request 220 |

A trial never uses the real home folder with a scratch data folder. A trial did that once and changed the link that starts Claude Code. Trials get a home of their own, and a check compares the links before and after.

## Requirements and tools

| | Works today | Missing | Records |
| --- | --- | --- | --- |
| R1 network | one Orchestrator, one Overseer, workers by repository (`role.py:305`, `:354`) | teams, leases, parents | 2, 8 |
| R2 start and close | `steer start` for all three; `steer up` refuses Codex and Copilot outside Herdr (`up.py:46-51`); restart keeps a tab only in Herdr (`own_tab.py:32`) | all three in hosted tabs; start by an agent under limits | 7, 8 |
| R3 messages | `steer send --deliver` types through Herdr (`delivery.py:111`); `steer report` writes a comment and tells nobody | the store and three adapters | 1, 3 to 6 |
| R4 receipts | none | states written by programs | 1, 3, 5, 6 |
| R5 control | the cockpit shows sessions and waits | parent, goal, open messages, stop for all | 9 |
| R6 no setup | `steer workspace init` and `steer start` | one command for a fresh folder | 11 |
| R7 nothing weaker | wall and gates | a test for each rule in "What a message can never do" | in each record |

Settled points of the order: (a) typing is no carrier and no wake. (b) Codex and Copilot get a box of their own in the wall; metaharness.md advised against it for version 1, and the test above shows that a session sees only its own box. (c) record 7. (d) The watcher sees the death of a parent; its children stay and go to the holder of the team. (e) A second Orchestrator starts early for safety, and one for each further 10 workers.

## Records in order

The first three answer the most dangerous question first: does a real team survive the loss of its Orchestrator without lost or double work? When the answer is no, the rest is not built.

| | Record | Guessed facts that it must name | For 0.1.0 |
| --- | --- | --- | --- |
| 1 | the store, the carrier, the states and `steer mail`, with a kill at each step | was a message read | yes |
| 2 | teams: scopes, notes, `steer next`, a holder name for each session, the watcher, the lease, the takeover and the give-back, with stand-in sessions and a kill at each step; the limit of one goes (steerly-relfvt) | is a session gone, who holds an item, who holds a team | yes |
| 3 | the Claude Code adapter, and a real run: two Orchestrators, two workers, one Orchestrator killed | does a living session work, was an order carried out | yes |
| 4 | the wall opens the own box; the filter for secrets on each text | is a text private | yes |
| 5 | the Copilot adapter, one turn for each message, in a hosted tab | was a message read | yes |
| 6 | the Codex adapter and `steer work save`, with a real test after 28 December | was a message read, is a lane safe | yes |
| 7 | `steer up` and `steer restart` for all three in hosted tabs | is a session gone | yes |
| 8 | start and close by an agent, under the limits (steerly-lnxrvm.30466, steerly-4g7xej.84038) | is a lane safe, how much usage is left | yes, without sub-sessions of sub-sessions |
| 9 | the network in the cockpit, "waits for the person", the check list, and stop for all | is a session gone | yes |
| 10 | the Overseer reads the program times; its wake uses the store and not `wake.py:75` | does a living session work | yes |
| 11 | one command for a fresh folder | none | yes |
| 12 | the message box of the person on the store (steerly-xkm7mz) | was a message read | yes |
| 13 | the Copilot extension; a program that pushes; several Overseers; messages between computers | | later |

Record 7 can be built beside the first three.

**Proof.** Two Orchestrators, one Overseer, 10 workers, two trial repositories, one shared and one distinct goal. One Orchestrator is killed while a command of it runs, and the other one takes its team. One worker and the watcher are killed once each. A program counts from the store, the tracker and Git: each item is done once, no message is lost or handed over twice to one session, and each message ends in a named state. The person types the two goals and nothing else; the trial repositories need no permission and no landing by a person. Usage may force fewer real workers; then the rest are stand-ins, and the result says which.

## Decisions for the person

| | Question | Recommended |
| --- | --- | --- |
| 1 | May STEER-IT start its sessions so that the one command `steer mail` runs without a permission prompt? It is a new permission rule | Yes, for `steer mail` and `steer next` only. Without it, every answer stops at a prompt |
| 2 | Do workers of the network run in the mode in which the tool refuses instead of asking? | Yes. It allows nothing new, and no worker stands still at night |
| 3 | May an Orchestrator in Codex or Copilot read private notes, and may text from them go to these vendors? | No by default. Allow it for one workspace by a command that only a person can run |
| 4 | Where does the network stop by itself? | No new item from 80 % of a usage window, save and stop at 90 % |
| 5 | Who lands a change that has its reviews and green CI? | The person, until the person allows it for a repository. Tags and releases always stay with the person |
| 6 | How does the work of a Codex worker get out of the wall? | The commit by STEER-IT inside the wall. The push by a Claude Code session of the team that read the change. A program that pushes only after a security review |
