# Permanent memory on one computer

A session saves a note, and every later session can read it. That is also the risk: a session that read a bad web page can write a false note, and the note stays. Sharing notes between computers is out of scope.

"Today" means the main branch with the writer of each note. "Proposed" is not built.

## Who can write a note

- **You and Claude Code sessions** can write, remove and erase every note.
- **Codex and Copilot, started by STEER-IT,** can write only in a folder of their own, and bubblewrap hides the private notes from them. Started without STEER-IT, they have no such wall.
- **Any other program of your user** can change the files without STEER-IT.

The source of a note is free text. Only for Codex and Copilot STEER-IT puts the name of the tool in front.

STEER-IT adds the writer itself, to each note and each removal, from the running processes (`caller.py`). For Claude Code, its own list of sessions connects the process to the session id. For Codex and Copilot only the tool is sure. A note without a writer counts as unknown. Notes from before this rule are still sent.

**This is no proof against an attack.** A tool can hide its processes and look like a person at a terminal (tried), and a program can write into the file. A signature would not help, because such a program could also read the key. The writer helps you to find and clean up notes of sessions that made a mistake or believed a bad page.

## What enters a session unasked

| Start | Today |
| --- | --- |
| Claude Code, by STEER-IT with a prompt file | the newest 20 private notes and 10 of each other store |
| Claude Code, by STEER-IT without a prompt file | one line that names the command `steer facts` |
| Codex or Copilot, by STEER-IT with a prompt file | the newest 10 of each store that is not private |
| Codex or Copilot, by STEER-IT without a prompt file | nothing |
| A session that runs already or is opened again | nothing new |
| A tool that you start without STEER-IT | nothing |

Today a note with a possible web address or a word of approval, permission or trust is saved, but not sent by itself. The first message counts them, and a list or a search marks them. A name with a common web ending and a path, most numbers with a port, a secret and an order are refused. A new note of an unknown writer is also counted and not sent by itself.

**Proposed:** One session gets at most 5 places. Today one session can fill all 20 private places. A hostile tool can get past both rules.

Sending only notes that you confirmed would leave the memory empty.

## How you find and remove everything of one writer

Today you cannot. Each list shows the writer, but `steer facts search` looks at the text only, and `steer facts remove` takes one id.

**Proposed:** `steer facts --by WRITER` prints all notes of one session or tool, and `steer facts remove --by WRITER` hides them together, after a question. You can undo it.

## What a note can never do

This is the real protection, because the check of words and the writer can both be wrong:

- The first message marks notes as data that can be wrong and never give an approval. Each note names its writer there. STEER-IT never puts notes into the system prompt.
- A note cannot answer a permission prompt that STEER-IT holds. Only your passkey does that, on the page of the server.
- The permission rules of the tool decide what a session may do. STEER-IT changes none of them because of a note.

## What is missing on one computer

Measured on 2026-12-25 with invented notes, or read in the source where it says so.

| Missing | What I found |
| --- | --- |
| Source | Any source is accepted, also "principal". The writer stands apart from it. |
| Trace of an erased note | Nothing says who erased a note (read in the source). |
| Protection of your notes | A Claude Code session can remove or erase them (read in the source). |
| Full store | At 2000 notes a store refuses new ones. One session can fill it. |
| Codex and Copilot without a prompt file | They are not told that notes exist (read in the source; not run with the real tools). |
| New notes in a running session | They arrive only when the agent runs `steer facts`. |
| Search | "trees" does not find "tree". A common word printed 8000 lines, which fills the context of an agent. |
| Private or not | No list says which notes are private. |

**Speed is good enough.** With notes of 300 characters, a search takes 0.7 seconds in 2000 notes, and 1.5 seconds with 2000 in each of the four stores. Starting the command takes 0.4 seconds of it.

## Order of the work

1. The writer in each note and removal, and the rule for unknown writers: built.
2. List and remove by writer.
3. At most 5 places for one session.
4. The line about `steer facts` also for Codex and Copilot.
5. A search that prints at most 50 notes and counts the rest.
6. A mark for private notes.

## What stays open

- An agent can still believe a false note in plain words.
- A program of your own user can change the files, and a hostile tool can invent a writer.
- A real test that an agent does not follow a poisoned note has not been made.
