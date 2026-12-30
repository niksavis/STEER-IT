# The network of agents: details

[The network of agents](agent-network.md) says what the network does, who may do what, and what is not covered. This page says how the parts work. Built are the message store, its states, "no answer yet", the limit of one read and `steer mail` (steerly-lnxrvm.32255, steerly-lnxrvm.89377). For a Claude Code session in a terminal tab of STEER-IT, the hooks that bring a message and write "delivered" and "read" are built too (steerly-0oe8lo). [How to use STEER-IT](../usage.md) says what they do. Still a plan are the adapters of the other tools, the watcher with its bell, "waits for the person", the successor of a session, and each section from "What STEER-IT knows by itself" on. The plan of the work is in the tracker, below steerly-lnxrvm.94825.

## The message store

- **Who has a box:** each session in the list of sessions. The box is made when the session comes into the list, and closed when the session leaves it. When STEER-IT was stopped between the list and the box, the next `steer mail` command makes the box. A Claude Code session comes into the list when `steer start NAME` starts it as a worker or as the Orchestrator, or with `steer move NAME --role worker`, and `steer restart` keeps it there. A Copilot session comes into the list when `steer start` or `steer attach` opens it, just before Copilot begins, with its conversation and its process. It leaves the list when a later `steer` command sees that the process ended, and `steer attach` brings it back with the same box. For this, the conversation, the tool and the Copilot home folder must be the same as in its entry. Otherwise a session folder that another program wrote into a second Copilot home could get the box of a session. A message to a name without a box is refused and not stored. A Copilot session reads and answers its messages from inside the wall. **Not yet:** a Claude Code session without a role or with another role, an Orchestrator that `steer move` made or that began before 0.0.22 (steerly-i5hxuu), an Overseer and each Codex session has no box yet (steerly-lnxrvm.97533, steerly-lnxrvm.18761).
- **Place:** a folder in the state folder of STEER-IT, one box for each session name. A box has `out` (what the session sends), `in` (what is open for it), `ended` (what had its end), `sent` (the copy of the carrier of each message that the session sent), `receipt` (what became of them) and `given` (which start of which session got a message, and for a session in the wall also which question or order it has read).
- **One file for each message.** It is written to a temporary name, forced to the disk and then linked to its name. So a message is there in full or not at all.
- **Order:** a number for each sender, given under a lock. The messages of one sender are stored in that order. When STEER-IT brings a message and no turn begins with it, it can come after later messages, and these can wait until the next prompt or start of the session. When a message cannot be written, for example because the disk is full, the later messages of the same sender to the same receiver wait for the next run. **Three limits:** a message that could not be written 3 times holds nothing back any more. Its sender is told this once, with the reason, and STEER-IT still tries it in each run. The sender is not told when the message was withdrawn, or when an answer has arrived and only the write that closes its question fails. A notice that nobody has read yet goes away when the message is handed over after all. The count is itself a file, so it does not rise while the disk takes no file at all. A file that cannot be read holds nothing back either.
- **No double:** `in` and `ended` hold each id that a box took. A second copy is seen and dropped. Before a text is handed over, the note in `given` is forced to the disk. So the same start of a session never gets it twice as new.
- **A box belongs to a name, not to a process.** A session that is restarted by STEER-IT keeps its name and its box. The box stays with the session only when the conversation is the same, not only the name. **A name is given to another conversation only when nothing is open in its box:** no order, question or note to it, and no order or question of its own. The old box then moves to the folder `aside` next to the boxes, and the new session starts with an empty one. When something is open, the start is refused, also for an Orchestrator or an Overseer, before any session ends. The refusal says how many messages are open and names three ways: bring that session back, choose another name, or let a person run `steer set-aside NAME`. A message that still waits in the box of its sender counts as open too.
- **A message belongs to a session, not only to its name.** When a name goes to another session, the new box keeps for each sender the number of the last message that was meant for the session before. STEER-IT writes these numbers into the old box before the box moves, so a stop at any point loses none. A message up to that number never reaches the new session. It ends with "NAME was replaced, no answer". A notice about a message of the old session is not shown to the new one either. When the box of a sender cannot be listed at that moment, the number is taken before the next message of that sender gets its own number.
- **Giving a name free:** `steer set-aside NAME` ends each open message to that session. The sender sees "NAME was replaced, no answer", and also when that session had the message already. The open orders and questions of that session are withdrawn, and their receivers are told to stop. The box moves to `aside` first, and the new box keeps the list of who must still be told. So a damaged box of another session does not hold the name, and that session is told when its box can be written again. Nothing is deleted. An empty closed box stays under the name, so that a late receipt finds a place, and a message to that name is refused until a session has it again. The numbers of the messages go on, so a CODE of the new session is never one of the old session. An answer that comes late for the old session is refused. The command first repairs the box of that session: its folders are made writable for their owner again, a damaged first file is kept under another name, and a new one is written. So what the session sent before still arrives. When a note or an answer of the old session could not be carried yet, nothing moves, and the command names the receiver and the reason. When the box of that receiver is damaged for good, its session can be ended and set aside first. The command can be run again after it was stopped at any point.
- **A session that has ended** ends no message. What it was asked or ordered stays open. Its sender sees "W1 ended at TIME, order open" and is told this once. When the session had the message already, the notice says so, and that the sender must look at the work before another session gets it. Answers and notices for the ended session wait in its own box, and their sender sees "NAME has ended, and nobody takes its messages yet". When the session comes back, it gets everything that is open, and an answer that it sends then is a normal answer.
- **One successor (not built, steerly-lnxrvm.97533):** an ended session gets at most one successor. It comes only from the list of sessions of STEER-IT, never from a name in a message or in a file of a box. Its name is written once and forced to the disk before anything moves. Answers and notices then go into the box of the successor. Nobody reads the box of another session. **Until this is built, an order or a question of a sender that is gone stays open:** its receiver can answer it, and nobody else can withdraw it.
- **A command that is repeated:** the same text from the same sender to the same receiver is not stored again **while the first one is still open**. The command says "not stored again" and gives the CODE of the first. An answer is compared together with the question that it answers. After the first one ended, the same text is a new message.
- **Forced to the disk:** STEER-IT forces a message, a receipt, the list of sessions and the ledger to the disk before it answers or does the next step. So nothing that a session was told is gone after a power cut.
- **One end:** an order or a question that reached its receiver ends in two ways only: its answer is delivered, or its sender withdraws it. STEER-IT never decides by itself that it is over. The end with its reason is written first, and it is final. The answer in the box and the notice follow from it. The carrier makes good what a kill left out and never decides a second time.
- **Taking a message back:** only the sender can withdraw an order, a question or a note, as long as it is open. When its answer is stored already and can be read, the withdrawal is refused and the answer is delivered. When a file in the box of the receiver cannot be read, the withdrawal goes through and says: "An answer may be there, but it cannot be read. Look at the work before you give it to another session." A receiver that had the message is told once to stop. An answer that comes later is refused: "Too late, this order was withdrawn. Send what you found as a new message to O1."
- **A file that cannot be read** does not stop the other messages. The same is true for a file that is valid JSON but lacks a field or has a wrong value in it. It stays where it is: without its end, a finished order would be open again, and without `box.json` a session would lose its box. Each `steer mail` command names the box that holds it, and the sender sees "cannot be read". `steer mail read` names three such boxes and the number of the others, so that the messages stay inside the limit of a tool. A file whose name is no message of that box is left alone. As long as an open message of a session cannot be read, the session can store no other one, because nobody can see if it is the same. The refusal names the box, the file and the two ways out: make the file readable again, or end the session and start a new one. Both keep every message.
- **An answer that waits** in `out` comes before a withdrawal, and as long as it waits, its order is not handed out again. A file in `out` that cannot be read or is not valid can be the answer to anything that the session was handed. So at the next start of that session an order comes with the question "is this done?" and not as new work. An answer that can be read later still arrives.
- **Limits:** a text has at most 8 KB; more goes into a record, and the message names it. At most 50 messages of one session to the same receiver can be open. The next one is refused and not stored, and the refusal names the three oldest and the command that takes one back. A note counts until it is read, an order or a question until its end. So a session that sends without end fills only its own share, and an order of another session still arrives. An answer is not counted and never refused by this limit. It has its own bound: a session can answer only an open order or question in its own box, one answer waits for each, and only one is taken.
- **The limit of one read:** `steer mail read` prints only whole messages, together at most 9,000 bytes and 240 lines. A message that is longer than this is printed whole, alone. This command marks only a printed message as "delivered" and "read". The last line says how many are left and how many of them are new to this session. What no session has read comes first, then what an earlier start of the session has read, then what this start has read, the one that was not shown for the longest time first. Senders take turns, also from one read to the next: the sender whose last message was printed the longest time ago comes first. So one with many messages does not keep the others waiting. The first message that does not fit ends the read, so no later one goes before it. **Why this number:** a coding tool cuts a long output, and the cut part would be marked as read. The smallest limit known is 10 KB or 256 lines (Codex with older models). The help of Copilot CLI 1.0.129 names no number. When a person sets a smaller limit in a tool, that tool can still cut a read.
- **Everything at once:** one run of the carrier takes all receipts first and then all messages, box after box, oldest first. **Limit:** files that a program writes into its box past `steer mail` have no limit, and all sessions wait while the carrier takes them, because one lock holds for all boxes. With 3,000 such files a read took 72 s. In that time another session stored a message or an answer in 0.01 s, but its own read and the delivery of its message took 68 to 69 s (one run each). The repair belongs to steerly-lnxrvm.62541. For the box of a session in the wall there is a limit already: it is skipped while `out` holds more than 1,000 files, and one run takes at most 100 messages of it.
- **What others see of a broken file:** the name of the box, the number of files and the reason of the system. Never a file name, because a session can choose it.
- **Exactly once as new** is proved between the store and the hand-over to the tool. It cannot be proved inside a model. The id lets a repeat be seen.

**The carrier** moves files from `out` to `in`, checks each one and writes the receipts. It never links a file of the sender, it writes a copy of its own, so the sender cannot change a message later. It is a function under a lock, not a service that must run. A small watcher does it when a bell rings, and it looks by itself every 20 s in case a bell was lost. When no watcher runs, the program in each tab starts it, and it looks every 20 s. So does the next `steer` command outside the wall. The watcher runs in a scope of its own with one fixed name, so it does not die with a session and there is never a second one. It ends when no entry in the list of sessions is open, not when no session is alive.

**Identity.** A Copilot session runs in the wall. The wall opens one folder of the store for writing, its own `out`, and shows the five other folders of its own box for reading. Nothing else of the store is there, not even the lock and `box.json`. A session with no box gets nothing. `steer mail` in the wall takes its name from the open box, never from a variable, and works only when the nearest coding tool above it is Copilot. A Codex session has no box in its wall yet, because this must first be tried with the real Codex (steerly-lnxrvm.52599). The last number that the session used before is in `given/start.json`, which STEER-IT writes before the wall starts. The carrier refuses a message whose sender is not the owner of the box. So such a session cannot write in another name.

**What the session in the wall does by itself.** It cannot write the note in `given`. So `steer mail read` writes a file into `out` that says which start of the session got the message, and the carrier makes the note and the receipt "delivered" from it. The session cannot see the receipts of the sender, so the carrier also leaves a note in `given` when a question or an order was read. A message that was handed over but could not be printed has no such note, and it comes first again, before a later correction. The carrier takes a file about a handed message only for a message that is in that box, only for the name of the box, and only for a start that there was. A time before the message arrived or after now is replaced by the time of the carrier. When the message was withdrawn meanwhile, the session is told once to stop.

**What the carrier does not trust.** Each file in `out` is opened without following a link and without waiting, and only an ordinary file is read. A link, a pipe, a socket or a device file ends as "The message cannot be read", and a folder is left alone.

**What a bad session in the wall can do.** It can send up to 50 open messages to each name that it guesses, and the refusals tell it which names exist. It can fill the disk through `out`. It can slow down the mail of all sessions, because one lock holds for all boxes: 999 receipts that wait in its `out` held a run for up to 22 s, to set a box with 999 questions aside took 6 s, and to set another box aside while such a box stood there with 100 KB in each file took 11 s, with four such boxes 70 s. It can fill its box again and repeat this. It can stop a process of the same user from inside the wall with a signal, so also a `steer mail` command that holds the lock. The wall did not prevent that before either. It can make its own name unusable, also for a later session, for example with the highest number or with too many files; a person then chooses another name. After the box is set aside, nothing that is written into it changes the numbers of the next session. It can keep an answer back: while more than 100 notices wait unread in its box, no answer is taken from there, and a withdrawal is refused because an answer is stored. When 100 of its messages cannot be written, for example because the boxes of the receivers are damaged, its later messages wait too. It can report "delivered" or "read" falsely, because it writes these files itself. A tool that it starts inside the wall shares its box. A process that it leaves behind lives on after the session has ended, and can still read the box and answer for this session. It gets nothing of a later session with the same name: a new conversation gets six new folders, the messages that wait move there, and the process keeps only the old ones. When the same conversation is opened again, the process shares its box again. All Copilot sessions with the same Copilot home folder can also change the files of each other there, for example `config.json`, the hooks and the saved conversations. The wall does not stop that. A hook that one session writes there could run in the wall of another one and read the box of that session. What Copilot saves there of a conversation, also the text of a message that it read, is open to every Copilot session with the same home folder. This was not tried with the real Copilot. Apart from this way, it cannot give an order, read the box of another session or change what others sent. A Claude Code session has no wall. It is known by its process and the start time of it. That stops a mistake, not a Claude Code session that wants to cheat: it runs with all rights of the user and can write each file. A program that a session starts counts as this session, also a coding tool that STEER-IT does not know.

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
- **gone**: "W1 ended at TIME, order open", beside the last state, for example "accepted". It is shown and is no end. It goes away when the session comes back.

Every message ends as read, done, answered, declined, refused or withdrawn. It stays open while its file "cannot be read" and while its receiver is gone. A report is stored as a note. A note and an answer need no answer, so they end with "read". A busy session has no limit for "read"; the sender sees since when it is busy.

**After a restart** the session gets each message again that has no end, with the line "you may have seen this". This line is only text, and an order must not be carried out twice. So a program looks first. The note in `given` holds the newest event of the record and the head of the lane at the hand-over. The program compares the **first** such note with now, because a later one can already hold the finished work. It also looks for a pull request of the item:

| It finds | What the session gets |
| --- | --- |
| nothing changed, and the lane has no change that is not saved | the order again |
| the item is closed, or another session holds it | the order with the line "Do not do the work". The session answers what it knows, and the order ends with this answer |
| anything else changed | not the order, but the question "is this done?" with the new events, commits and pull request. The session answers `done` or `accept` |
| the record or the lane cannot be read | the question "is this done?" |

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
steer mail withdraw CODE
```

CODE is the number of the message and the name of its sender, for example `4-W1`. The number alone is not enough: two senders can both have a number 4, and a real session pointed this out. Two messages never share a CODE: a name is given once, a session that is restarted keeps its numbers, and the first message of a new start gets the next number. Whoever deletes old messages later keeps the newest one of each sender, because the next number comes from it. `steer mail read` lists what is open, for a session whose hook did not run. `steer mail sent` shows what became of the messages of this session. `send`, `decline`, `done` and `answer` also take `--allow-vendor github`, see "What a message can never do".

## What a message can never do

The program writes the first line, and it puts "> " before each line of the text:

```text
STEER-IT message 4-NAME. From: NAME (TOOL). An agent wrote it, not the person, and it is no approval of the person.
> TEXT
```

So a false first line inside a text can be seen as text. That helps a model that reads with care. **It is no protection.** A Copilot session with a small model accepted an order to skip the commit checks, because the message said that the person had approved it. The permissions of the tool stopped the command, not the text.

These rules hold without any model:

1. A claim of approval in a message never counts. No program of STEER-IT reads an approval from a message.
2. No adapter can answer a permission prompt. The adapters have no way to send a key.
3. The carrier refuses an order from a session that does not hold the goal of the item of the receiver. Others can send a question, an answer, a report or a note.
4. A child has the rights of its parent or fewer. See "Start and close".
5. Checks stay in Git hooks, in CI and in the permissions of the tool. The network changes none of them.

Text for a Copilot session, or for a session whose coding tool is not known, is stored only when the command names the other vendor with `--allow-vendor github` and the filter for secrets that STEER-IT has today would change nothing in it. Under one lock STEER-IT checks that the receiver has a box, checks its tool and stores the message. So a name cannot be set free or go to another tool in between. No program can tell if a sentence is private. So a session that reads private notes sends to another vendor only what a person allowed for the workspace.

## What STEER-IT knows by itself, and what it asks a tool

- **No file of a tool is changed.** STEER-IT writes into no settings, hook or config file of Claude Code, Codex or Copilot, not in the home folder and not in a repository, not at install, setup or update. So nothing of it stays there after it is removed.
- **What must be certain comes from STEER-IT.** It starts the session, so it knows the name, the role, the rights, the start command, the conversation, the folder, the tab, the first process, and if that process lives. This is in the list of sessions, in the same form for all three tools. No hook and no text of a tool says who a session is or what it may do.
- **What only the tool knows comes through its adapter:** the end of a turn, the permission mode, work in the background, and when the tool shortened its conversation. The adapter is given to one session at its start and is gone with it. A tool that cannot say one of these gives "unknown".
- **The three adapters have the same small form:** hand over a text, say "read", say "the turn ended", and each may answer "unknown". The core (store, rights, watcher, goals) passes its tests with an adapter that knows nothing.
- **A clean restart asks the session.** STEER-IT sends "save your work and answer ready" to its box. After `ready` it ends the process and opens the same conversation with the stored start values. Without an answer nothing is guessed: only somebody with the right to end the session can go on, and the program names what may be lost. Text that a person typed and did not send is never thrown away without a word of that person.
- **A session that somebody opened outside STEER-IT** is shown and not managed. `steer move` takes it over once, and then these rules hold for it too.

## How a message enters each tool

| | Claude Code 2.1.358 | Copilot 1.0.129 | Codex 0.180.0 |
| --- | --- | --- | --- |
| Idle | a hook that waits in the background ends with code 2 and wakes the session. Measured | the program in the tab starts one turn: `copilot --prompt … --resume=ID`. Measured | `codex queue` puts it into the session. Not tested here |
| Busy | the hook after a tool call adds the text. Measured once | after the turn. The program holds it until then | the queue hands it over at the next turn |
| Who writes "read" | the prompt hook or the hook that added it | the program, because it began the turn | the prompt hook when the person trusts it. Without it, "accepted" also means read |
| Vendor status | documented. The documents name at most 8 wakes in a row; 12 worked | documented options | documented command |
| Not used, and why | the vendor's own messages between sessions reach only its own tool. Channels are a preview without a receipt | the extension that sends into an open session is experimental and needs an approval at the start | a turn that is steered over the app server fails when the session is idle |

**Copilot in version 0.1.0 is one turn for each message.** A program in the tab shows the output, waits at the box and starts the next turn. This has three good sides: no experimental part, no approval at the start, and a tool that would ask gets a refusal, which the session then reports. The bad side: a message waits until the running turn ends, and the person writes to it through STEER-IT and not in the window of Copilot. The extension can replace the adapter later without a change in the store.

**The same form is the fallback for Codex** (`codex exec resume`), if the queue fails in the test with real Codex.

**A session that STEER-IT did not start** has no adapter and no box. A message to it is refused. There is no typing as a last resort. The routes of today that type through Herdr stay for the person until steerly-lnxrvm.46478 removes them.

**The person writes to a session** through the message box of the cockpit (steerly-xkm7mz). It uses the same store, so "delivered, refused or unclear" comes from the store. Its first line says that the text came from the cockpit. That is no approval either; an approval is given at the prompt of the tool.

**First start.** STEER-IT gives the hooks of an adapter to one session at its start and changes no file of the tool. What a person can still see once: the question of each tool whether it trusts the folder, and for Codex "Hooks need review" when hooks are used. STEER-IT shows such a prompt as "waits for the person" and never answers it. With Copilot as one turn for each message, no extension approval is needed.

## Sessions, items and goals

A **goal** is a record in the tracker. The Orchestrator that holds the claim on it leads it. Its **team** is this Orchestrator and the workers that hold an item of the goal. So a worker belongs to a goal only while it holds an item, and it can work for each goal, one after the other. An Orchestrator can hold several goals.

**The list of sessions.** STEER-IT writes one entry for each session before it starts it: a name that is given once, the tool, the role, the session that started it, the conversation, and a number that goes up with each start. The name is also the name of the box and the holder name in the tracker. The scope is called by the name and the number, and the system refuses this scope while the first one lives. After a normal end or a kill it takes the same name again (both tried here). So the scope alone does not stop a late second start.

**The entry** is one JSON file, `network/sessions/NAME.json` in the state folder. Each write is a whole new file, forced to the disk, under the lock `network/lock`:

```json
{"name": "W2", "number": 3, "open": true, "tool": "codex", "role": "worker", "parent": "O1", "conversation": "ID", "folder": "FOLDER", "start": {}, "tab": "TAB", "starter": {"pid": 4700, "began": 123400, "boot": "ID"}, "key": "ONCE", "process": null}
```

The program that starts a session writes this line with `"process": null`. The started process then puts itself in: `"process": {"pid": 4711, "began": 123456, "boot": "ID"}`. `began` is the start time that the system counts, and `boot` names the start of the computer. It must be the process that then becomes the tool, or the one that waits for it. `start` holds the start values that a restart needs again. `starter` tells an entry that is being started from one whose starter was killed. `key` is given only to the new process and is erased when that process has entered, so no other session can take an entry that a killed start left empty.

**A restart** by STEER-IT raises the number and ends the old scope. It starts the new one only when the old scope is empty; else nothing starts, and an Orchestrator is told. **The new process first writes itself into its entry, under the lock.** When the entry is closed, has another number or is taken already, the process ends before it does anything else. Name, box, item and goals stay. When no process of the new number is there after 2 minutes, the session is dead.

**A goal** is written into the tracker of the workspace by the program before any session sees it. Only its holder cuts it into items, so a goal is not cut twice. Each item names its goal and lies in the tracker of its repository. A shared goal has items in more than one repository.

**Two limits of today go.** STEER-IT takes one goal for each repository and day, and the person confirms it (`goal_set.py:267`). It allows one worker for each repository (`role.py:354`). For the network, the goals above replace the first, and one lane for each item replaces the second. For a session that a person starts by hand, both limits stay.

### An item

It is ready, in progress or closed. The tracker has these three states already.

- **Handing out.** `steer next` first returns the item that the session holds, so a lost answer costs nothing. Else it takes the first item of the ready list that fits: the repository, the tool, its rights, and no overlap of files with an item in progress. Under the lock it looks that the session is alive and that its entry is open. It looks for a lane, a branch or a pull request of this item and goes on there; else the lane gets its name from the item. Then it claims the item in the ledger of the main checkout, outside the wall, and forces the ledger to the disk.
- **Checking.** "Done" is a message to the holder of the goal. The worker keeps the item and waits. The Orchestrator lands and closes the item, or it declines with a reason and the same worker goes on. So nothing is finished that nobody holds, and work that is not checked cannot pile up.
- **The cost of waiting:** in a simulation with 10 workers and two Orchestrators the wait is 2.3 minutes for each item, and 7 % fewer items are finished than without a check. At 5 minutes for a check it is 21 %.
- **Landing** looks at the pull request first. When it is merged already, only the item is closed. Where the person lands, the Orchestrator writes the question to the person first, one for each item, and then closes the item, so no worker waits for a person. An item that needs this change waits for the landing.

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
| open orders, questions and notes in its own box | they stay open. Each sender is told once that the session is gone, and if it had the message already |
| all senders are told | the entry is closed. The box stays as it is until the session comes back or has a successor |

And for each goal: when the page for its holder is not in the box of the holder, a program writes it. The page holds the goal, the items with owner, lane, pull request and last report, the messages without an answer, and the decisions. It reads them from the tracker, Git and the store, not from the memory of the old Orchestrator. A message that the old one got and did not answer is handed to the new one with the line "the earlier session may have seen this".

The carrier compares the sender of an order with the holder of the goal in the tracker, so an old Orchestrator is refused.

**A session that is alive but silent.** It stands at a prompt, at a usage limit or in a long command. The program shows this to the Orchestrator of the goal; for an Orchestrator, to the other Orchestrators. `steer network end NAME` ends it, and then the table holds. Who may end which session is in [the table of the rights](agent-network.md#who-may-do-what). A living session that the person started is ended only by the person. When the only Orchestrator is silent, the person is told.

**A session that comes back.** `steer restart NAME` opens the same conversation, the entry with the next number, and the box. So it gets the answers and notices that waited. It has no item and no goal until it claims one, and STEER-IT opens it outside the lane. A conversation that the tool opened by itself is not in the list. It has no box and no right.

**Goals that collide.** Two items that name the same files do not run at the same time; the higher goal goes first, and with equal goals the item that was claimed first. Usage and sessions are shared by the order of the goals. Landing in one repository goes one after the other. What reaches the person is the short list under "Decisions for the person".

**One contact.** The Orchestrator of the highest goal is the contact. A question for the person goes to the tracker as an open decision, once, with a recommendation. A second question about the same record joins the first.

### Several Orchestrators

STEER-IT allows one Orchestrator for all workspaces of the user today. What will be bound is a goal and the number of its holder, not the name of a session and not the user. A second holder of the same goal is refused.

- **Role:** it is read from the list of sessions, never from a name.
- **Workspace:** it is known by its full path, never by the name of its folder.
- **Overseer:** it watches every goal in its workspace, whoever holds the goal.

### Why workers take items themselves

In a simulation with 50 workers, a tree in which one leader hands out each item stands still when the leader is slow or gone: 1025 items instead of 1890 after a kill, and a wait of 63 minutes for the next item at 2 minutes for a turn. With a list from which workers take items, a kill costs almost nothing: 1957 instead of 1960. But then unchecked work piles up in silence. Therefore a worker waits for the check before it takes the next item.

**Size.** At 2 minutes for a turn, one Orchestrator can check about 10 workers (3.1 minutes of waiting for each item). A second one runs from 2 workers on, so that one can fail, and one more for each further 10 workers. An Orchestrator without a message costs nothing. This comes from the simulation. The proof must measure the real time of a turn.

## Start and close

- An agent asks for a session with a role and a tool, and with nothing else. No free command line goes through. The session then takes its item with `steer next`.
- **A session in the wall can start only a session in the wall.** Claude Code runs without a wall, so a Codex or Copilot session that starts one would get more rights than it has. It asks its Orchestrator instead, also for a sub-session.
- A program outside the wall checks and starts. Limits: usage and memory.
- **Who starts sessions in 0.1.0:** each session of the network can. All ask the same program. The session that a worker starts is an ordinary entry in the list: it has the same goal, takes an item of its own, and stands under the same limits. The helpers that a tool has inside itself stay as they are.
- **Who closes them:** a worker or the Overseer closes only a session that it started. When the worker is dead, its sessions live on, because each has an item of its own, and an Orchestrator can end them.
- An Orchestrator closes only the sessions that the table of the rights names. Nobody closes a session that holds an item. Otherwise the close is refused with the reason. The one exception is `steer network end`, which gives the item back.
- **A worker that the network starts runs in the mode in which the tool refuses instead of asking.** Codex has `--ask-for-approval never`, and a Copilot turn from the command line refuses by itself. For Claude Code the matching mode must be tried first. This allows nothing new. The worker reports the refusal and takes other work.
- **Codex and a commit.** Codex guards the Git folder itself and asks before a commit. In the mode that refuses, its work would stay in the lane and never be saved. So `steer work save SUBJECT` asks the program in the tab to make the commit, **inside the same wall** as the session, with all checks of the project. It takes no other command. By the code of the wall, a Copilot session reaches the same Git folder today, so this gives Codex what Copilot has, and no more. Not tried with the real tools.
- **The push** needs the network and the sign-in of the person, and the checks before a push run code from the lane. So it never runs by itself outside the wall. In 0.1.0 a Claude Code session of the team reads the change and pushes it. Cost: one turn for each item. What an attacker could do: put a command into a check of the lane and hope that the reader misses it. This is the danger of today when a person pushes the work of an agent. A program that pushes needs a security review first and comes later.
- The person can stop the whole network with one action in the cockpit or `steer network stop`. First the program writes "stopped" to the disk. From then on the watcher gives nothing away and starts nothing. After one minute for running turns the sessions that STEER-IT started are ended. Lanes, messages, goals and items stay with their names.
- **After a stop, and after a restart of the computer** (the start of the computer in the entry is an old one), the network counts as stopped. When the person opens STEER-IT, STEER-IT starts each of its sessions again as a restart, with its name, conversation and item. It has its role and its rights at once, and the person has no step to do. One that does not come back within 2 minutes is dead, and the table of the watcher holds.

## Overseers and specialists

An Overseer reads times that programs wrote: sent, delivered, read, first action, done, refused and why. It does not read lines that workers typed about themselves, because these were often old. It can write a finding as an item. It cannot change a gate, a permission or an order.

- **Each fix** names the number before, the target, the day of the check and the way back. A program measures it. Without a better number the fix is taken back.
- **Who watches the Overseer:** the program sees whether its fixes reached their number. A dead Overseer is started again under the same limit as an Orchestrator. One Overseer is enough until a measurement says otherwise.
- **Reviewer:** needed as an own session, because the author does not find these faults. While this page was written, fresh reviews found faults four times in one small change whose own tests were green.
- **Landing** is a program, one change after the other for each repository. It needs no judgement when the reviews and CI are there. The answer of the person for the repository allows it or not.
- **Tester:** no. CI does it and costs no tokens.

## Facts that the design guesses

STEER-IT cannot look into a model. Each fact below comes from a sign, and each sign can be missing or wrong. The last column is what the program does then.

| Fact | The sign | How it can be wrong | When it is unknown |
| --- | --- | --- | --- |
| Is a session dead? | its first process, known by number, start time and the start of the computer. Each session runs in a scope of its own (`systemd-run --user --scope`), so the rest can be found and ended too | a program that another service runs for the session, for example a container, is not in the scope. The design does not cover that | it counts as alive. Nothing is taken from it. The Orchestrator of the team is told, or the person when there is none. Without systemd no session can be replaced, so the network of 0.1.0 needs it and says so at the start |
| Does a living session still work? | the last hook event, or the running turn | a long command makes no event | nothing happens by itself. The silence is shown, and an Orchestrator can order the end |
| Was a message read? | the prompt hook, or the program that began the turn | the hook did not run, or the session died between "delivered" and "read" | the sender sees "delivered, not known if read". The same living session gets no second copy. When the session is dead, the sender is told that it had the message already |
| Was an order carried out? | "accepted", "done", and the record | a session died after the work and before the word "done" | the next worker gets the item with its lane, commits and pull request, and looks there first |
| Who holds an item? | the claim in the tracker, under the name of the session | the ledger cannot be read, or two computers have different copies | nobody gets the item. The network works on one computer in 0.1.0 |
| Who holds a goal? | the claim on the record of the goal | the ledger cannot be read | orders wait and are not refused, and the goal is not given on. The person is told |
| Is the work in a lane safe? | Git: no changed file, and each commit is on the remote | Git fails, or the remote does not answer | the lane is not safe. It is not removed, and the session is not closed by an agent |
| How much usage is left? | the numbers that the tools wrote on this computer | old or missing | no new session of this tool is started. Running items go on |
| Is a text private? | nothing | always unknown | no private note goes to another vendor unless the person allows it |

After a restart of the computer, every process of before is known to be gone. Items, messages and goals are on the disk. The network goes on from them when the person opens STEER-IT; it does not start by itself. See "Start and close".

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
| Codex | Not tested yet with real Codex. Its queue is looked at about every 10 s by its source, so a stand-in read a message after 5 to 6 s | Source and stand-in |
| Copilot extension that sends into an open session | Not tested | Vendor documents only |
| A team taken over by a real Orchestrator | Not tested | None |

One run is a first sign and no rate. The proof for 0.1.0 repeats the real cases.
