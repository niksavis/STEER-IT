# Permanent memory on one computer

A session saves a note, and every later session can read it. That is also the risk: a session that read a bad web page can write a false note, and the note stays. Sharing notes between computers is out of scope.

"Today" means version 0.0.6 with the pull requests 248 and 249. "Proposed" is not built.

## Who can write a note

- **You and each Claude Code session** can write, remove and erase every note.
- **Codex and Copilot** can write only in a folder of their own. bubblewrap hides the private notes from them.
- **Any other program of your user** can change the files without STEER-IT.

The source of a note is free text, so a session can write "principal" there. Only for Codex and Copilot STEER-IT puts the name of the tool in front.

**Proposed:** STEER-IT adds the writer itself, to each note and each removal. The running processes show whether a person at a terminal or a tool started the command (`caller.py` reads this today). For Claude Code, its own list of sessions connects the process to the session id. For Codex and Copilot only the tool is sure, and their session id is a claim.

This is no proof against a program that writes into the file by itself. A signature would not help, because such a program could also read the key. A note without a writer counts as unknown.

## What enters a session unasked

Nobody checks a first message before the agent.

| Start | Today |
| --- | --- |
| Claude Code, by STEER-IT with a prompt file | the newest 20 private notes and 10 of each other store |
| Claude Code, by STEER-IT without a prompt file | one line that names the command `steer facts` |
| Codex or Copilot, by STEER-IT with a prompt file | the newest 10 of each store that is not private |
| Codex or Copilot, by STEER-IT without a prompt file | nothing |
| A session that runs already or is opened again | nothing new |
| A tool that you start without STEER-IT | nothing |

There are two classes today. A note with a possible web address or a word of approval, permission or trust is saved, but not sent by itself. The first message counts them, and a list or a search marks them. A web name with a path, four numbers with a port, a secret and an order are refused.

**Proposed**, two more rules for the first message:

1. A note of an unknown writer is not sent by itself.
2. One session gets at most 5 places. Today one session can fill all 20, and then no older note is sent.

Sending only notes that you confirmed would leave the memory empty.

## How you find and remove everything of one writer

Today you cannot. `steer facts search` looks at the text and not at the source, and `steer facts remove` takes one id.

**Proposed:** `steer facts --by WRITER` prints all notes of one session or tool, and `steer facts remove --by WRITER` hides them together, after a question at a terminal. A removed note keeps its text, so you can undo it. Only you can do this.

## What a note can never do

This is the real protection, because a check of words only guesses. A note gives no right, no approval, no address to open and no command to run:

- The first message marks notes as data that can be wrong and never give an approval. **Proposed:** each note names its proved writer there. Notes never enter the system prompt.
- No command of STEER-IT reads a note to decide something. An approval that needs a person needs a terminal.
- The permission rules of the tool decide what a session may do, whatever a note says.

## What is missing on one computer

Measured on 2026-12-25 with invented notes, or read in the source where it says so.

| Missing | What I found |
| --- | --- |
| Writer | A note with the source "principal" is accepted from any session. |
| Trace of a removal | The file does not say who removed a note (read in the source). |
| Protection of your notes | Each Claude Code session can remove or erase them (read in the source). |
| Full store | At 2000 notes a store refuses new ones. One session can fill it. |
| Codex and Copilot without a prompt file | They are not told that notes exist (read in the source; not run with the real tools). |
| New notes in a running session | They arrive only when the agent runs `steer facts`. |
| Search | Every word must stand in the text. "trees" does not find "tree". A common word printed 8000 lines, which fills the context of an agent. |
| Private or not | No list says which notes are private. |

**Speed is good enough.** A search takes 0.7 seconds with 2000 notes, and 1.5 seconds with 2000 in each of the four stores. The start of the command takes 0.4 seconds of it.

## Order of the work

1. The writer in each note and removal, and the rule for unknown writers.
2. List and remove by writer.
3. At most 5 places for one session.
4. The line about `steer facts` also for Codex and Copilot.
5. A search that prints at most 50 notes and counts the rest.
6. A mark for private notes.

## What stays open

- An agent can still believe a false note in plain words.
- A program of your own user can change the files and can invent a writer.
- A real test that an agent does not follow a poisoned note has not been made.
