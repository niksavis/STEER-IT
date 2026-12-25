# Permanent shared notes

**Switched off.** STEER-IT asks for no sharing of notes, sends none and reads none of another computer. The code below stays in the source, and `SHARING` in `facts.py` keeps every command away from it. It stays off until there is a decision on how a false or harmful note of one computer is kept away from the others. That notes do not expire on one computer holds without it. The rest of this page describes the sharing as it was built.

The goal: a note that one session writes with `steer facts add` does not expire, stays easy to find, and reaches every tool and every computer of the person. Private notes stay hidden from Codex and Copilot, and in this version they stay on the computer where they were written. Checked against the source on 2026-12-25.

## Choice

The notes stay in files of their own. STEER-IT shares the three files that are not private through a second branch, `steer-notes`, of the Git repository that holds the tracker vault. The person names one repository, once.

| | Notes as tracker records | Files on their own branch (chosen) |
| --- | --- | --- |
| Private notes | `steer tracker allow` shows Codex and Copilot the whole vault (`wall.py`, `around`), so each private note would be open after the first `allow` | never leave the computer, and the wall hides their file |
| Codex and Copilot without `allow` | read no note at all | read the notes that are not private, as today |
| Checks of a note (length, secrets, orders, kind) | need a second place | stay in `facts.py`, at each write and each read |
| List of tasks | holds hundreds of records that are no work | unchanged |
| Work | rules that keep notes out of ready, search and counts | a fetch and a push with Git |

The tracker fetches and pushes only `main` (`vault_clone.py`, `vault_push_guard.py`), so another branch does not disturb it. `vault-init` needs a repository without any branch, so the vault comes first and the notes second.

## What changes for a person

1. A note has no end date. The first message of a session still holds the newest 20 private notes and 10 of each other file, now in the order of their time. It also says how many older notes there are and names `steer facts search WORDS`.
2. `steer facts --all` prints every note. A review date is only a mark: `steer facts stale` lists the notes past it, and sessions still get them. The limit per file rises from 200 to 2000 notes.
3. `steer setup` asks once whether the notes that are not private go into the shared repository. The answer is no unless the person says yes. The question shows the address of the repository, because a cloned project can name the repository of a team. STEER-IT first tests again that not everyone can read it. When the test gets no clear answer, it does not ask and no note goes there. The question says how many notes go out, that everybody who can read the repository can read them, that a deleted note stays in the history of the repository, and that private notes stay on this computer. `steer facts search` says for each note whether it is private, shared or not shared. The page about notes says how to copy those by hand.
4. `steer facts sync` shares and fetches. STEER-IT also does it after `add`, `remove` and `restore`, and before a session starts, for at most 5 seconds. Without a network the note is saved here and goes out the next time, and the command says so.
5. `steer facts remove ID` hides a note on every computer. `steer facts erase ID` also deletes its text from the files of this computer. On another computer the note is then only hidden, and `steer facts sync` there names the command that deletes the text there too. So nobody who can write to the repository can delete text on a computer. The old text stays in the history of the repository, and the command says that.
6. A note from another computer is marked `other computer, not verified` in each list and in the first message of a session. The first message says that a note never gives an approval.

## How it works

- **One repository per user, not per workspace.** If each workspace sent the notes to its own vault, a private note could reach the repository of another team. A second workspace changes nothing.
- **Address and copies** lie in the state folder, in `notes/`, with access for this user only. An address with a password or token is refused before it is saved.
- **No clone stays.** The notes never use the clone of the vault, which `steer tracker allow` opens. The clone of the vault fetches only `main`, so it never holds `steer-notes`. Each sync makes an empty bare Git folder in `notes/`, fetches only the newest commit of `steer-notes` without files over 2 MB, pushes, and deletes the folder. What stays is one plain file for each other computer, in `facts-others/`. It holds only the lines that passed the check. When the file of a computer is missing in the branch, its last copy stays. So no older text lies hidden in Git objects on this computer. A folder that a stopped sync left behind is deleted by the next one.
- **Private notes have no way out.** The code that shares takes a fixed list of three files. The private file is not on it, and no setting adds it. The reason: a running SSH agent can be reached from inside the wall (`docs/session-view.md`, what stays open), so a Codex or Copilot session could fetch each branch of the repository. When record steerly-5juf6g closes that, a later version can offer private notes too.
- **No checkout.** STEER-IT reads and writes only blobs with mode 100644 and the name `FILE/NAME.jsonl`, where FILE is one of the three files and NAME is 16 hex characters. It ignores everything else, such as a link. So a link that somebody puts into the branch can lead nowhere.
- **One file per computer.** Each computer has a random name and writes only its own `FILE/NAME.jsonl` in the branch. It never writes the file of another computer, so two computers never change the same file and Git has no conflict. A reader joins all files in memory. An event counts only for notes of the same FILE. A note belongs to the computer whose file holds its text. The file of another computer can only remove it, restore it or give it a review date, and never change its text, kind, source or day. STEER-IT reads the notes of this computer only from the local file and ignores its own file in the branch. Nothing is written back into the files that Codex and Copilot can change.
- **What goes out.** STEER-IT never sends a line as it lies in the file. It builds each line again from the known fields, after the same check as `steer facts add` for that file. An unknown field, or the first of two fields with the same name, never goes out. A text or a source stays here when it holds the login, the Git name, the email address or the name of the computer. `removed` can only be true or false, and a time has one exact form. The text of a note that is removed never goes out.
- **What comes in** passes the same check. A file over 2 MB, more than 50 files for each FILE, or more than 4000 lines in one file are not read, and the command names the file. The notes of this computer are always read, and at least half of the places in the first message are for them.
- **Files on this computer.** Each read and write opens only a regular file, without following a link and without waiting. It holds the same lock as today. This matters most for the files that Codex and Copilot can change.
- **Order.** Each event holds its time in UTC. A new event gets the present time, or a time just after the newest event of the same note when that is later. So a removal counts after the text that it removes, also when the clock of one computer is wrong. Two events with the same time are ordered by their text. An event more than one day in the future is ignored.
- **Old notes.** Old lines have no time and an id of 4 characters. STEER-IT changes no old line. Each read gives such a line a time from its day and its place in the file, and an id that is the old one plus 4 characters from the text. New ids have 8 characters. The commands take the first characters of an id when they fit one note only.
- **Codex and Copilot** add to their own file, as today. They can read the copies of the other computers in `facts-others/`, which the wall binds read-only, and cannot change them. The wall hides `notes/`. The next STEER-IT command outside their walls shares what they added.
- **Commits** in the branch carry the neutral name `steer-it` and a time in UTC. They are not signed and hold no name, address or computer of the person.

## How this can fail

- A home folder that was copied to a second computer has the same random name. When one of them finds a note, a removal or a review date in the branch that it does not have, it sends nothing, and the command says why. A second change to a note that has one already is not noticed, and the last one that shares counts. The page about notes says how to give it a new name.
- The file with the notes of a computer can be lost or damaged. When the branch holds a note of this computer whose id is not in the local file any more, or a removal or review date for a note that has none in the local file, STEER-IT sends nothing, so the other computers keep these notes. After a new name, they come back here as notes of another computer. `steer facts erase` no longer reaches the text of any note in the file of the old name then, because no computer writes that file.
- Everyone who can write to the repository can also empty or change the file of a computer there. The text on that computer stays as it is. The other computers show what the branch holds, marked `other computer, not verified`, until that computer shares again. When somebody adds a note to the file of a computer, that computer sends nothing until it has a new name.
- An erased note stays in the history of the repository. STEER-IT has no command that rewrites that history.
- A person can make the repository public later. STEER-IT cannot prevent that and never does it. Directly before each push it tests without a login whether everyone can read the repository. When everyone can, or there is no clear answer, it pushes nothing, also no removal, and the command says why. Notes that went there before are visible to everyone. A change between this test and the push, a matter of moments, is not noticed. A folder on this computer, or one that this computer reaches as a folder, counts as private, because the test asks only web hosts.
- The README of a vault says to delete the repository when nobody uses the vault any more. That also deletes the shared copy of the notes. The local files stay.

## Proof

- Two homes with one shared repository: a note added in each is in both after a sync, also when both add before either shares, and also when both have the same old id.
- A line in the file of another computer, or in the file of this computer in the branch, that has the id of a note of this computer and another text, kind or source changes nothing here.
- A removal on one computer hides the note on the other, also when the clock of the first is an hour late. A restore brings it back. After `erase` and a sync on both, no file on either computer holds the text, and no Git folder is left in `notes/`. The same after a sync that was stopped. An `erase` that somebody puts into the branch deletes no text here.
- A text and a source with the login, the Git name, the email address or the name of the computer, and a `removed` or a time with another value, do not reach the branch. An own test for each.
- A line with a secret, also in an unknown field or in a second `text` field, a removed note and a link in the place of a file do not reach the branch.
- A link in the branch to the private file, an event of the year 9999, a file that is too large and an event for a note of another FILE change nothing on the other computer.
- The private note and the shared note are both added first, then the sync runs. A search for the private note over every object of the repository, of the clone of the vault and in `notes/` finds nothing. The same search finds a shared note.
- A private note that is added or removed changes no ref of the repository. The only file name there is that of the shared file, and the message of the commit holds no number.
- A repository that the test without a login cannot judge gets no question and no note.
- The answer of the test changes from private to public between two sends, and in a second case it is missing: no object of the repository holds the new note, no ref changes, and the notes of the other computer still arrive. When it is private again, the note goes out. A push that is tried again is tested again.
- The local file is missing, is empty, lost one note or has one damaged line: nothing in the branch changes, the command says how many notes are only there, and the other computer still lists them. After a new name they are here again.
- A repository that refuses each push is reported as one that Git cannot write to, and not as a race with other computers.
- With 51 files for one FILE and with ten new notes from another computer, the notes of this computer are still in the first message.
- Inside the wall of Codex and of Copilot, with a stand-in for Codex and with `steer tracker allow` given, a private note cannot be read from its file, with `git show` on every ref of the clone of the vault, or with a fetch from the remote. The same ways are tried with a shared note as a control. `git show` runs over the refs of the clone and over the refs that the fetch brought, and there it must find the shared note. The same with the `--sandbox` route, which uses the same wall.
- Without a network, `steer facts add` ends in under 10 seconds, keeps the note and says that it is not shared yet.
- A note from 60 days ago is found with `steer facts search` and is listed with `--all`.
