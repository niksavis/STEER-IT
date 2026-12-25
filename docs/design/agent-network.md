# A network of agents that works on goals

Record: steerly-lnxrvm.94825. Status: design, no code. Date: 2026-12-25. Code read at 7c8562c.

A person gives goals and takes the decisions that stay with a person. Everything between is done by agents: Orchestrators order the work, workers do it, Overseers improve how the network works. No single session may be needed for the network to go on, because each session can be full, slow, stopped or killed.

## The design in short

1. **The truth is on disk, not in an agent.** Goals, items, owners and decisions are in the tracker. Messages are in one store of STEER-IT. An Orchestrator can be replaced at any time, because it holds nothing that is not there.
2. **One store for messages, one small adapter for each tool.** The store, the states and the receipts are the same for Claude Code, Codex and Copilot. Only the way in differs.
3. **Nobody types into a tab for an agent.** Pull request 220 tried that and was stopped: logs and screen cannot prove that a session is free. The store does not need that answer.
4. **Three states that the sender sees: delivered, read, accepted or declined.** Programs write the first two and they cost no tokens. The model gives the third with one short command.
5. **Workers take the next item from the tracker themselves** and keep it until it is checked. The Orchestrators order the list, decide and check proof.
6. **A session is alive or dead, and nothing between.** Only a dead session loses its item or its goal. A session that is alive but silent is shown, and an Orchestrator can end it. No clock takes work away.
7. **The watcher has no memory.** At each look it compares what is on the disk with what runs, and repairs the difference. A kill at any moment only means that the next look does the rest.
8. **Unknown is never "free", "gone" or "done".** Then nothing is taken, closed or sent again, and somebody is told.
9. **Text protects nothing.** The wall and the permissions of the tool protect. See "What a message can never do".

This is the third and smallest version. Two reviews made it smaller. Gone are leases that run out by time, notes for actions with several steps, a state "built" beside "in progress", successors of a session, a file for each team, and helper sessions that share the item of a worker. The holes that the reviews found are test cases of records 1 and 2.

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
| Is a session dead? | its first process, known by number, start time and the start of the computer. Each session runs in a scope of its own (`systemd-run --user --scope`), so the rest can be found and ended too | a program that another service runs for the session, for example a container, is not in the scope. The design does not cover that | it counts as alive. Nothing is taken from it. The Orchestrator of the team is told, or the person when there is none. Without systemd no session can be replaced, so the network of 0.1.0 needs it and says so at the start |
| Does a living session still work? | the last hook event, or the running turn | a long command makes no event | nothing happens by itself. The silence is shown, and an Orchestrator can order the end |
| Was a message read? | the prompt hook, or the program that began the turn | the hook did not run, or the session died between "delivered" and "read" | the sender sees "delivered, not known if read". The same living session gets no second copy. When the session is dead, the sender is told "dead, may have seen this" |
| Was an order carried out? | "accepted", "done", and the record | a session died after the work and before the word "done" | the next worker gets the item with its lane, commits and pull request, and looks there first |
| Who holds an item? | the claim in the tracker, under the name of the session | the ledger cannot be read, or two computers have different copies | nobody gets the item. The network works on one computer in 0.1.0 |
| Who holds a goal? | the claim on the record of the goal | the ledger cannot be read | orders wait and are not refused, and the goal is not given on. The person is told |
| Is the work in a lane safe? | Git: no changed file, and each commit is on the remote | Git fails, or the remote does not answer | the lane is not safe. It is not removed, and the session is not closed by an agent |
| How much usage is left? | the numbers that the tools wrote on this computer | old or missing | no new session of this tool is started. Running items go on |
| Is a text private? | nothing | always unknown | no private note goes to another vendor without decision 3 |

After a restart of the computer, every process of before is known to be gone. Items, messages and goals are on the disk. The network goes on from them when the person opens STEER-IT; it does not start by itself. See "Start and close".

## What exists already

| Part | What it does today | How the design uses it |
| --- | --- | --- |
| Tracker: ready list, claim | `ready` gives a ranked list. A claim is made under a lock and refuses a second session. Tried here: 8 items, three sessions at the same moment, exactly one holder each time | `steer next` is a small command over both. No queue of our own |
| Tracker: a claim taken over | `claim --take` gives a record to a new holder in one step, and the old holder is refused after that. Tried here in a local ledger, also twice in a row. In a vault it needs two steps, a release and a claim; not tried | an Orchestrator holds a goal by a claim on its record. No file of our own says who leads |
| Tracker: a claim released for another | `unassign --take` releases the claim of another session and records it. Tried here in a local ledger: when the item is first set to open and then released, its old name stays on it until the last step, and nobody else can claim it before that | the way an item goes from a dead worker back to the ready list |
| Tracker: check before a commit | only where basicly is installed, so it is a second safety and nothing depends on it. It refuses a commit when its author does not hold the record. Tried here: it works only when each session has a **holder name of its own**. With one shared name, the old worker could still commit after its item was taken | STEER-IT gives each session a holder name at the start |
| Tracker: no sign of life | a claim gets old only after whole days, and a dead session keeps it. An item in progress without a holder is not on the ready list | this is missing, so the watcher gives items back |
| `orch send --seen` | an order names the newest event of the record that its author read | the same rule in the carrier |
| `orch start`, `orch delegate` | start a session, or run one turn of Codex or Copilot in a lane | the same way to run a turn. STEER-IT has its own start with the wall, so it does not call them |
| `orch ask`, `steer ask` | keep a question for the person with options and a recommendation | the only way to the person |
| Usage pace of basicly and STEER-IT | start, hold or finish for each tool | the limit for new sessions |
| `lifecycle.end_worktree` of STEER-IT | removes a lane by Git without force, and only when no other session works in it. Git refuses when a file is not saved | lanes are removed only this way, after the item is closed. basicly is not needed |
| `steer setup FOLDER` | checks the tools and makes the workspace, the tracker and the list of projects | the one command of R6. It is there |
| `steer brief` | prints handover, goals, waiting questions and sessions | the base of the page for a new holder |
| Tabs that open again | after a restart of the computer each tab goes on with its conversation (`tabs.json`) | the restart of the network uses it |
| Tracker: writes | a claim in a local ledger is not forced to the disk, so a power cut can lose it | STEER-IT forces the ledger to the disk before it hands an item out |
| Not there in any of them | a message between tools that is kept until read, with receipts; a wake without Herdr; a team that goes on without its Orchestrator | this is what must be built |

The tracker is not used as the message store: a comment is a permanent part of the project's history, it wakes nobody, and a session in the wall would have to see the ledger of the project. Reports and decisions still go there.

## The message store

- **Place:** a folder in the state folder of STEER-IT, one box for each session name. A box has `out` (what the session sends), `in` (what is open for it), `ended` (what had its end), `sent` (the copy of the carrier of each message that the session sent), `receipt` (what became of them) and `given` (which start of which session got a message).
- **One file for each message.** It is written to a temporary name, forced to the disk and then linked to its name. So a message is there in full or not at all.
- **Order:** a number for each sender, given under a lock. The receiver reads the messages of one sender in that order.
- **No double:** `in` and `ended` hold each id that a box took. A second copy is seen and dropped. Before a text is handed over, the note in `given` is forced to the disk. So the same start of a session never gets it twice as new.
- **A box belongs to a name, not to a process.** A session that is restarted by STEER-IT keeps its name and its box. A stranger that takes the same name gets nothing, because a name is given once.
- **A session that has ended:** what it was asked or ordered ends as "not reachable". Answers and notices for it wait in its own box. The sender sees "NAME has ended, and nobody takes its messages yet". When the session comes back, it gets them once.
- **One successor (record 2c, not built):** an ended session gets at most one successor. Its name is written once and forced to the disk before anything moves. Answers and notices then go into the box of the successor. Nobody reads the box of another session.
- **A command that is repeated:** the same text from the same sender to the same receiver is not stored again **while the first one is still open**. The command says "not stored again" and gives the CODE of the first. An answer is compared together with the question that it answers. After the first one ended, the same text is a new message.
- **Forced to the disk:** STEER-IT forces a message, a receipt, the list of sessions and the ledger to the disk before it answers or does the next step. So nothing that a session was told is gone after a power cut.
- **One end:** the end of a message with its reason is written first, and it is final. The notice to the sender and the answer in the box follow from it. The carrier makes good what a kill left out and never decides a second time.
- **A file that cannot be read** stops only itself. It stays where it is, each `steer mail` command names its box, and the sender sees "cannot be read". A file whose name is no message of that box is left alone. As long as an open message of a session cannot be read, the session can store no other one, because nobody can see if it is the same. The refusal names the box, the file and the two ways out: make the file readable again, or end the session and start a new one. Both keep every message.
- **Limits:** a text has at most 8 KB; more goes into a record, and the message names it. A box takes at most 50 open messages of each sender. The next one is refused, and the sender is told at once. So a session that sends without end fills only its own share, and an order of another session still arrives.
- **Turns:** one run of the carrier takes at most 20 messages and 20 receipts of each box, oldest first, one box after the other. The next run takes what is left. So the messages of one session do not hold up the others.
- **What others see of a broken file:** the name of the box, the number of files and the reason of the system. Never a file name, because a session can choose it.
- **Exactly once** is proved between the store and the hand-over to the tool. It cannot be proved inside a model. The id lets a repeat be seen.

**The carrier** moves files from `out` to `in`, checks each one and writes the receipts. It never links a file of the sender, it writes a copy of its own, so the sender cannot change a message later. It is a function under a lock, not a service that must run. A small watcher does it when a bell rings, and it looks by itself every 20 s in case a bell was lost. When no watcher runs, the program in each tab starts it, and it looks every 20 s. So does the next `steer` command outside the wall. The watcher runs in a scope of its own with one fixed name, so it does not die with a session and there is never a second one. It ends when no entry in the list of sessions is open, not when no session is alive.

**Identity.** A Codex or Copilot session runs in the wall. The wall opens one folder of the store for writing, its own `out`, and shows the rest of its own box for reading. The next number of a message comes from `out` and `sent` together. The carrier refuses a message whose sender is not the owner of the box. So such a session cannot write in another name. A Claude Code session has no wall. It is known by its process and the start time of it. That stops a mistake, not a Claude Code session that wants to cheat: it runs with all rights of the user and can write each file. The page does not claim more.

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
- **refused**, with the reason: too many open messages of this sender, text too long, or no right to give this order.
- **not reachable**, with the reason: the session is dead, a usage limit until a time, or a session that STEER-IT did not start.

Every message ends as read, done, answered, declined, refused, not reachable, or not needed any more. Three states stay open until something changes: a file that "cannot be read", an answer that waits for a session that has ended, and an order of which it is "not known if it was carried out". Taking a message back comes later. A report is stored as a note. A note and an answer need no answer, so they end with "read". A busy session has no limit for "read"; the sender sees since when it is busy.

**After a restart** the session gets each message again that has no end, with the line "you may have seen this". This line is only text, and an order must not be carried out twice. So a program looks first. The note in `given` holds the newest event of the record and the head of the lane at the hand-over. The program compares the **first** such note with now, because a later one can already hold the finished work. It also looks for a pull request of the item:

| It finds | What the session gets |
| --- | --- |
| nothing changed, and the lane has no change that is not saved | the order again |
| the item is closed, or another session holds it | nothing. The order ends as "not needed any more", and the sender is told |
| anything else changed | not the order, but the question "is this done?" with the new events, commits and pull request. The session answers `done` or `accept` |
| the record or the lane cannot be read | nothing yet. The sender is told "not known if it was carried out" |

Work that leaves no trace in the record, the lane or a pull request cannot be found this way. An order must therefore name a record.

## The way back

The start prompt of each session names one fixed command. No message ever holds a command to run. In the measurement a session declined to run a command that stood in a message, and it was right.

```text
steer mail send NAME TEXT
steer mail send NAME TEXT --question
steer mail send NAME TEXT --order RECORD
steer mail accept CODE
steer mail decline CODE REASON
steer mail done CODE RESULT
steer mail answer CODE TEXT
steer mail read
steer mail sent
```

CODE is the number of the message and the name of its sender, for example `4-W1`. The number alone is not enough: two senders can both have a number 4, and a real session pointed this out. Two messages never share a CODE: a name is given once, a session that is restarted keeps its numbers, and the first message of a new start gets the next number. Whoever deletes old messages later keeps the newest one of each sender, because the next number comes from it. `steer mail read` lists what is open, for a session whose hook did not run. `steer mail sent` shows what became of the messages of this session.

## What a message can never do

The program writes the first line, and it puts "> " before each line of the text:

```text
STEER-IT message 4-NAME. From: NAME. An agent wrote it, not the person, and it is no approval of the person.
> TEXT
```

So a false first line inside a text can be seen as text. That helps a model that reads with care. **It is no protection.** A Copilot session with a small model accepted an order to skip the commit checks, because the message said that the person had approved it. The permissions of the tool stopped the command, not the text.

These rules hold without any model:

1. A claim of approval in a message never counts. No program of STEER-IT reads an approval from a message.
2. No adapter can answer a permission prompt. The adapters have no way to send a key.
3. The carrier refuses an order from a session that does not hold the goal of the item of the receiver. Others can send a question, an answer, a report or a note.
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

## Sessions, items and goals

A **goal** is a record in the tracker. The Orchestrator that holds the claim on it leads it. Its **team** is this Orchestrator and the workers that hold an item of the goal. So a worker belongs to a goal only while it holds an item, and it can work for each goal, one after the other. An Orchestrator can hold several goals.

**The list of sessions.** STEER-IT writes one entry for each session before it starts it: a name that is given once, the tool, the role, the session that started it, the conversation, and a number that goes up with each start. The name is also the name of the box and the holder name in the tracker. The scope is called by the name and the number, and the system refuses this scope while the first one lives. After a normal end or a kill it takes the same name again (both tried here). So the scope alone does not stop a late second start.

**The entry** is one JSON file, `network/sessions/NAME.json` in the state folder. Each write is a whole new file, forced to the disk, under the lock `network/lock`:

```json
{"name": "W2", "number": 3, "open": true, "tool": "codex", "role": "worker", "parent": "O1", "conversation": "ID", "folder": "FOLDER", "process": null}
```

The program that starts a session writes this line with `"process": null`. The started process then puts itself in: `"process": {"pid": 4711, "began": 123456, "boot": "ID"}`. `began` is the start time that the system counts, and `boot` names the start of the computer. It must be the process that then becomes the tool, or the one that waits for it.

**A restart** by STEER-IT raises the number and ends the old scope. It starts the new one only when the old scope is empty; else nothing starts, and an Orchestrator is told. **The new process first writes itself into its entry, under the lock.** When the entry is closed, has another number or is taken already, the process ends before it does anything else. Name, box, item and goals stay. When no process of the new number is there after 2 minutes, the session is dead.

**A goal** is written into the tracker of the workspace by the program before any session sees it. Only its holder cuts it into items, so a goal is not cut twice. Each item names its goal and lies in the tracker of its repository. A shared goal has items in more than one repository.

**Two limits of today go.** STEER-IT takes one goal for each repository and day, and the person confirms it (`goal_set.py:267`). It allows one worker for each repository (`role.py:354`). For the network, the goals above replace the first, and one lane for each item replaces the second. For a session that a person starts by hand, both limits stay.

### An item

It is ready, in progress or closed. The tracker has these three states already.

- **Handing out.** `steer next` first returns the item that the session holds, so a lost answer costs nothing. Else it takes the first item of the ready list that fits: the repository, the tool, its rights, and no overlap of files with an item in progress. Under the lock it looks that the session is alive and that its entry is open. It looks for a lane, a branch or a pull request of this item and goes on there; else the lane gets its name from the item. Then it claims the item in the ledger of the main checkout, outside the wall, and forces the ledger to the disk.
- **Checking.** "Done" is a message to the holder of the goal. The worker keeps the item and waits. The Orchestrator lands and closes the item, or it declines with a reason and the same worker goes on. So nothing is finished that nobody holds, and work that is not checked cannot pile up.
- **The cost of waiting:** in a simulation with 10 workers and two Orchestrators the wait is 2.3 minutes for each item, and 7 % fewer items are finished than without a check. At 5 minutes for a check it is 21 %.
- **Landing** looks at the pull request first. When it is merged already, only the item is closed. Where the person lands (decision 5), the Orchestrator writes the question to the person first, one for each item, and then closes the item, so no worker waits for a person. An item that needs this change waits for the landing.

### What the watcher does at each look

It works under one lock, the same as `steer next`, a restart and an end. Each line can be cut by a kill and is then done at the next look.

| It sees | It does |
| --- | --- |
| the first process of a session is dead | it ends the rest of each scope with this name, whoever opened the session. |
| a scope is not empty after that, or cannot be read | nothing more for this session. An Orchestrator is told, or the person |
| no process of a dead session is left | the lines below |
| messages in its `out` box | the carrier delivers or refuses them, before anything else |
| it holds an item, and no "done" of it waits for a check | set the item to open, then release it. The next worker gets the same lane and branch, with the changes that were not saved |
| it holds an item, and a "done" waits | nothing. After the check the item is closed, or the line above holds |
| it holds a goal, or an open goal has no holder | claim the goal for the living Orchestrator that holds the fewest goals. When none is alive, start one, at most three times in an hour, then tell the person |
| open messages in its own box | they end as "not reachable: the session is dead", with "may have seen this" when it was handed over, and each sender is told |
| nothing of these is left | the entry is closed. The name is not used again |

And for each goal: when the page for its holder is not in the box of the holder, a program writes it. The page holds the goal, the items with owner, lane, pull request and last report, the messages without an answer, and the decisions. It reads them from the tracker, Git and the store, not from the memory of the old Orchestrator. A message that the old one got and did not answer is handed to the new one with the line "the earlier session may have seen this".

Names are given once. So the carrier compares the sender of an order with the holder of the goal, and an old Orchestrator is refused.

**A session that is alive but silent.** It stands at a prompt, at a usage limit or in a long command. The program shows this to the Orchestrator of the goal; for an Orchestrator, to the other Orchestrators. `steer network end NAME` ends it, and then the table holds. An Orchestrator can end a worker of its goals and another Orchestrator, and only sessions that the network started. A living session that a person opened is ended only by the person. When the only Orchestrator is silent, the person is told.

**A conversation that comes back** after its entry was closed is a new session, without an item and without a goal, and STEER-IT opens it outside the lane.

**Goals that collide.** Two items that name the same files do not run at the same time; the higher goal goes first, and with equal goals the item that was claimed first. Usage and sessions are shared by the order of the goals. Landing in one repository goes one after the other. Only four things reach the person: the order of goals, spending above the limit, a permission, and a change of a rule.

**One contact.** The Orchestrator of the highest goal is the contact, A question for the person goes to the tracker as an open decision, once, with a recommendation. A second question about the same record joins the first.

### What the limit of one Orchestrator protects today, and what replaces it

`_one_orchestrator` (`role.py:305`) and `docs/roles.md` allow one for all workspaces of the user.

| Protects today | Replaced by |
| --- | --- |
| a worker gets no contradicting orders | the claim on the goal: only its holder can give an order |
| the Overseer's tool calls are tied to a living Orchestrator | any living Orchestrator of the network counts |
| the person talks to one session | the Orchestrator of the highest goal |
| private notes stay with Claude Code | no change. Codex and Copilot still get no notes without decision 3 |

steerly-4g7xej.84038 asks to "refuse a second coordinator across tools". That must become "refuse a second coordinator of the same goal".

### Why workers take items themselves

In a simulation with 50 workers, a tree in which one leader hands out each item stands still when the leader is slow or gone: 1025 items instead of 1890 after a kill, and a wait of 63 minutes for the next item at 2 minutes for a turn. With a list from which workers take items, a kill costs almost nothing: 1957 instead of 1960. But then unchecked work piles up in silence. Therefore a worker waits for the check before it takes the next item.

**Size.** At 2 minutes for a turn, one Orchestrator can check about 10 workers (3.1 minutes of waiting for each item). A second one runs from 2 workers on, so that one can fail, and one more for each further 10 workers. An Orchestrator without a message costs nothing. This comes from the simulation. The proof must measure the real time of a turn.

## What breaks first

| | 10 workers | 50 workers |
| --- | --- | --- |
| Usage | **first.** About five working sessions used about 39 % of a five-hour window in an hour here. Ten would use a window in about 75 minutes | a window in about 15 minutes |
| An Orchestrator | at its limit with turns of 2 minutes | needs five |
| Memory | about 1.5 to 3.5 GB | about 7 to 17 GB. The median is 141 MB for a Claude Code process and 345 MB for one Copilot process |
| Messages | no limit seen | no limit seen with stand-ins |

The usage numbers are rough: one hour, one mix of models. They say that the number of workers follows from usage and not from messages. So STEER-IT hands out no new item from 90 % of a window, and from 93 % it saves work and stops. Both numbers are settings. A session whose tool reached its limit is "not reachable until TIME". It keeps its item. An Orchestrator can end it, and then a worker of another tool takes the item.

## Start and close

- An agent asks for a session with a role and a tool, and with nothing else. No free command line goes through. The session then takes its item with `steer next`.
- **A session in the wall can start only a session in the wall.** Claude Code runs without a wall, so a Codex or Copilot session that starts one would get more rights than it has. It asks its Orchestrator instead, also for a sub-session.
- A program outside the wall checks and starts. Limits: usage and memory, see above.
- **Who starts sessions in 0.1.0:** each session of the network can. An Orchestrator comes first (record 8), a worker after it (record 12). Both ask the same program. The session that a worker starts is an ordinary entry in the list: it has the same goal, takes an item of its own, and stands under the same limits. The helpers that a tool has inside itself stay as they are.
- **Who closes them:** a worker closes only a session that it started. When the worker is dead, its sessions live on, because each has an item of its own, and an Orchestrator can end them.
- An Orchestrator closes only sessions that the network started. Nobody closes a session that holds an item. Otherwise the close is refused with the reason. The one exception is `steer network end`, which gives the item back.
- **A worker that the network starts runs in the mode in which the tool refuses instead of asking.** Codex has `--ask-for-approval never`, and a Copilot turn from the command line refuses by itself. For Claude Code the matching mode must be tried first. This allows nothing new. The worker reports the refusal and takes other work.
- **Codex and a commit.** Codex guards the Git folder itself and asks before a commit. In the mode that refuses, its work would stay in the lane and never be saved. The proposal: `steer work save SUBJECT` asks the program in the tab to make the commit, **inside the same wall** as the session, with all checks of the project. It takes no other command. By the code of the wall, a Copilot session reaches the same Git folder today, so this gives Codex what Copilot has, and no more. Not tried with the real tools.
- **The push** needs the network and the sign-in of the person, and the checks before a push run code from the lane. So it never runs by itself outside the wall. In 0.1.0 a Claude Code session of the team reads the change and pushes it. Cost: one turn for each item. What an attacker could do: put a command into a check of the lane and hope that the reader misses it. This is the danger of today when a person pushes the work of an agent. A program that pushes needs a security review first and comes later (decision 6).
- The person can stop the whole network with one action in the cockpit or `steer network stop`. First the program writes "stopped" to the disk. From then on the watcher gives nothing away and starts nothing. After one minute for running turns the sessions that STEER-IT started are ended. Lanes, messages, goals and items stay with their names.
- **After a stop, and after a restart of the computer** (the start of the computer in the entry is an old one), the network counts as stopped. When the person opens STEER-IT, each session is started again as a restart, with its name, conversation and item. One that does not come back within 2 minutes is dead, and the table of the watcher holds.

## Overseers and specialists

An Overseer reads times that programs wrote: sent, delivered, read, first action, done, refused and why. It does not read lines that workers typed about themselves, because these were often old. It can write a finding as an item. It cannot change a gate, a permission or an order.

- **Each fix** names the number before, the target, the day of the check and the way back. A program measures it. Without a better number the fix is taken back.
- **Who watches the Overseer:** the program sees whether its fixes reached their number. A dead Overseer is started again under the same limit as an Orchestrator. One Overseer is enough until a measurement says otherwise.
- **Reviewer:** needed as an own session, because the author does not find these faults. On the day of this page, fresh reviews found faults four times in one small change whose own tests were green.
- **Landing** is a program, one change after the other for each repository. It needs no judgement when the reviews and CI are there. Who allows it is open decision 5.
- **Tester:** no. CI does it and costs no tokens.

## Known faults, as cases

| Fault seen before | What the design does | Test |
| --- | --- | --- |
| Finished work that nobody lands | the worker keeps the item until it is checked, and a "done" that waits for 10 minutes is shown | yes, 0.1.0 |
| Old state lines | state comes from hooks and processes | yes |
| Orders against a fact on the record | an order names the newest event of the record; the carrier refuses an older one | yes |
| A command that lives longer than its session | a scope for each session, and the watcher ends the rest of it | yes, 0.1.0 |
| Two messages in one second, one lost | a number for each sender under a lock | done with stand-ins, becomes a test |
| A session without a next item | `steer next`, and an idle worker is shown after 2 minutes | yes, 0.1.0 |
| Wrong owner of a lane | the lane is named by the item, and the item has one holder | yes, 0.1.0 |
| Nobody records that a message arrived | the states | yes |
| Avoidable questions to the person | one contact, questions joined by record | measured by the Overseer |
| The end of a helper read as the end of the session | the state of a helper never ends the turn of its session | steerly-lnxrvm.67396 |
| A log that is missing taken as a new session | a missing log is unknown, and unknown is never "free" | from the 66 tests of pull request 220 |

A trial never uses the real home folder with a scratch data folder. A trial did that once and changed the link that starts Claude Code. Trials get a home of their own, and a check compares the links before and after.

## Requirements and tools

| | Works today | Missing | Records |
| --- | --- | --- | --- |
| R1 network | one Orchestrator, one Overseer, workers by repository (`role.py:305`, `:354`) | goals with holders | 2c, 8 |
| R2 start and close | `steer start` for all three; `steer up` refuses Codex and Copilot outside Herdr (`up.py:46-51`); restart keeps a tab only in Herdr (`own_tab.py:32`) | all three in hosted tabs; start by an agent under limits | 7, 8, 12 |
| R3 messages | `steer send --deliver` types through Herdr (`delivery.py:111`); `steer report` writes a comment and tells nobody | the store and three adapters | 1, 3 to 6 |
| R4 receipts | none | states written by programs | 1, 3, 5, 6 |
| R5 control | the cockpit shows sessions and waits | parent, goal, open messages, stop for all | 9 |
| R6 no setup | `steer setup FOLDER` makes the workspace and the tracker (`setup.py`) | the start of the network with the first goal. Roles, hooks and messages come with that start | 11 |
| R7 nothing weaker | wall and gates | a test for each rule in "What a message can never do" | in each record |

Settled points of the order: (a) typing is no carrier and no wake. (b) Codex and Copilot get a box of their own in the wall; metaharness.md advised against it for version 1, and the test above shows that a session sees only its own box. (c) record 7. (d) The watcher sees the death of a parent. The workers of an Orchestrator stay with the team. (e) A second Orchestrator starts early for safety, and one for each further 10 workers.

**What the person does once,** and nothing more: install STEER-IT and the tools and sign in to them; run `steer setup FOLDER`; trust the workspace folder in each tool, because that is the question of the tool; type the goals; answer decisions 1 and 5 when STEER-IT asks. Tried with Claude Code: a session in a folder below a trusted one asked nothing, and a new lane of a repository that was never trusted asked for this repository. So lanes and projects below a trusted workspace folder should ask nothing, but this exact case was not tried. Codex and Copilot: not tried.

## Records in order

Records 1 to 3 answer the most dangerous question first: does a real team survive the loss of its Orchestrator without lost or double work? When the answer is no, the rest is not built.

| | Record | Guessed facts that it must name | For 0.1.0 |
| --- | --- | --- | --- |
| 1 | the store, the carrier, the states and `steer mail`, with a kill at each step | was a message read | yes |
| 2a | the list of sessions, a scope for each, restart, and the lines of the watcher for a dead session, with stand-ins | is a session dead | yes |
| 2b | `steer next`, the lane for an item, the check of "done", giving an item back; the limit of one worker for each repository goes for the network | who holds an item | yes |
| 2c | goals with a holder, one successor for an ended session, the page for the new holder, a new Orchestrator; the limit of one Orchestrator goes (steerly-relfvt) | who holds a goal | yes |
| 3 | the Claude Code adapter, and a real run: two Orchestrators, two workers, one Orchestrator killed | does a living session work, was an order carried out | yes |
| 4 | the wall opens the own box; the filter for secrets on each text | is a text private | yes |
| 5 | the Copilot adapter, one turn for each message, in a hosted tab | was a message read | yes |
| 6 | the Codex adapter and `steer work save`, with a real test after 28 December | was a message read, is a lane safe | yes |
| 7 | `steer up` and `steer restart` for all three in hosted tabs | is a session dead | yes |
| 8 | start and close by an agent, under the limits (steerly-lnxrvm.30466, steerly-4g7xej.84038) | is a lane safe, how much usage is left | yes, by an Orchestrator |
| 9 | the network in the cockpit, "waits for the person", silent sessions, and stop for all | is a session dead | yes |
| 10 | the Overseer reads the program times; its wake uses the store and not `wake.py:75` | does a living session work | yes |
| 11 | `steer setup` ends with the first goal and the start of the network; a test on a fresh folder counts each step of the person | none | yes |
| 12 | a worker starts and closes a session through the program of record 8 | is a lane safe, how much usage is left | yes |
| 13 | the message box of the person on the store (steerly-xkm7mz) | was a message read | yes |
| 14 | the Copilot extension; a program that pushes; several Overseers; messages between computers | | later |

Record 7 is built beside them by another session. The proof does not wait for records 12 and 13.

**Tried before record 1:** one real Claude Code worker with the smallest model, in a new lane, in the mode `dontAsk` with five allowed commands. It repaired a file, ran the test and committed, without a prompt. A push was not on its list. It was refused, and the session went on and reported it. One run, so a first sign and no rate.

**Record 2c must show these cases red first:**

1. An ended Orchestrator has a successor, and the holder of the goal gets the result of its order with the reason.
2. The successor is dead too.
3. There are two takeovers, one after the other.
4. The ended session comes back after a successor was named.
5. A kill hits between the two boxes.
6. An order was carried out under the first holder, and the second holder gets it again. Start numbers of two sessions cannot be compared, so each takeover raises one number of the holder, in one place for all.
7. An answer was read, and the holder changes after a kill. The answer stays answered and comes once.

**A kill program is the proof of records 1 and 2.** It stops each process at every step that writes, starts it again and counts: no message is lost, none is handed over twice to the same living session, each ends in a named state, no item has two living holders, and none is without a holder that nobody shows. It begins with two sessions, one team and one watcher. Then it runs random orders with more of them and prints the seed. The short form runs in CI, the long one by hand. Each fault that the reviews of this page found is built in once by hand, and the program must find it. A real power cut is not tested; the stand-in only shows the order of the forced writes.

**Proof.** Two Orchestrators, one Overseer, 10 workers, two trial repositories, one shared and one distinct goal. One Orchestrator is killed while a command of it runs, and the other one takes its team. One worker and the watcher are killed once each. A program counts from the store, the tracker and Git: each item is done once, no message is lost or handed over twice to one session, and each message ends in a named state. The person types the two goals and nothing else; the trial repositories need no permission and no landing by a person. Usage may force fewer real workers; then the rest are stand-ins, and the result says which.

## Decisions for the person

| | Question | Recommended |
| --- | --- | --- |
| 1 | May STEER-IT start its sessions with a fixed list of commands that run without a permission prompt? It is a new permission rule | Yes, with the list below, for sessions of the network only. Without it, each worker stops at its first edit |
| 2 | Do workers of the network run in the mode in which the tool refuses instead of asking? | Yes. What is not on the list is refused, and no worker stands still at night. The other way is `--full-access` inside the wall for Codex and Copilot. It is less to build, but then nothing except the wall holds, and an agent would have to give full access to another agent, which STEER-IT refuses today |
| 3 | May an Orchestrator in Codex or Copilot read private notes, and may text from them go to these vendors? | No by default. Allow it for one workspace by a command that only a person can run |
| 4 | Where does the network stop by itself? | No new item from 90 % of a usage window, save and stop from 93 %. Both are settings. A lower number leaves paid usage unused |
| 5 | Who lands a change that has its reviews and green CI? | STEER-IT asks the person once for each repository, together with the goal: "May the team land changes with green CI and passed reviews?" With a yes, the team lands. Without it, the person lands. Tags and releases stay with the person by default |
| 6 | How does the work of a Codex worker get out of the wall? | The commit by STEER-IT inside the wall. The push by a Claude Code session of the team that read the change. A program that pushes only after a security review |

**The list of decision 1.** STEER-IT gives it to the tool at the start. No settings file changes.

| Role | Runs without a prompt |
| --- | --- |
| each session | `steer mail`, reading files of its project, reading records |
| worker | `steer next`; edits in its own lane; the test command of the project; `git add` and `git commit` there; for Codex `steer work save` |
| worker in Claude Code | also the push of its own branch and opening a pull request |
| Orchestrator | writing records and goals; start and end of workers; the landing, only after a yes to decision 5 |
| Overseer | writing a finding as an item |

Never on the list: a push to the main branch, a forced push, deleting, tags and releases, settings, and other folders. The checks before a commit and a push run as today.
