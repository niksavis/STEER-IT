# Private notes on two computers

The goal: a private note that a session writes on one computer is on the other computer of the person too, and nobody else can read it on the way. Checked against the source on 2026-12-25 with gpg 2.4.8.

The branch `steer-notes` of the private repository can be read by everyone with access to the repository. A Codex or Copilot session can fetch it too, because it can use a running SSH agent. So a private note goes there only locked, and the key never goes there.

## What a person does

1. On the first computer, `steer setup FOLDER --share ADDRESS` asks a question of its own after the one about the other notes. The answer is no unless the person says yes. STEER-IT makes a key, and `steer facts key` prints it.
2. On the second computer the person says yes too and types the key. STEER-IT writes nothing until the key opens a file that is there.
3. The yes counts for one repository. When the notes go to another repository later, `steer setup` says that private notes stay here and asks again, with no as the default. After a yes it uses the key that is here, unless that key opens none of the files there: then it writes nothing and names the steps to another key. When the repository is the same again, setup says that the private notes go there too, before it asks.
4. From then on private notes travel with `steer facts sync`, and with each command that shares the other notes.

Without `gpg`, without a yes or without a key, private notes stay on the computer, and STEER-IT says so.

## The key

- 24 random characters from a set of 32 (digits and capital letters without I, L, O and U), so 120 random bits. They come from the random source of the system.
- 4 more characters are a check. They come from SHA-256 of the 24. They hold no secret of their own, and who guesses a key gets no help from them: the check rules out keys that are wrong anyway, and only the full key gives the right check. They find a typing mistake; a wrong key passes about once in a million. STEER-IT reads O as 0 and I and L as 1.
- `gpg` gets the 24 characters, not the check.
- The key lies in `notes/private.json` in the state folder, with access for this user only. The wall of Codex and Copilot hides that folder, and the permission profile of Codex refuses it as a second barrier.
- `steer facts key` prints it only when input and output are a terminal and no agent started the command. This is a help against a slip, not a barrier against a program of the same user: such a program can read the file.
- The key is never in a command line, an environment variable, a message, a log or the repository. `gpg` reads it from a pipe.

## The locked file

- One file for each computer: `facts-private/NAME.gpg`. NAME is a random name of 16 characters. It does not name the computer. Who reads the history can see which files change in the same commit, and so which files belong to one computer.
- `gpg --symmetric` with AES-256. The key goes through the slow function of OpenPGP with SHA-512 and 65,011,712 bytes. No option file of the person counts, no helper process of `gpg` starts and no password stays in a cache.
- STEER-IT takes a text only when `gpg` ends without an error **and** reports each step of an opened and unchanged file. An end without an error is not enough: `gpg` also gives out a file that is only packed and not locked.
- The first line inside holds the form, NAME and a number that grows with each change. STEER-IT keeps the number of its own newest file after the push went through. NAME must fit the place of the file, so a file cannot stand in for that of another computer. A file whose number is not higher than that of the copy here is older, and STEER-IT does not take it.
- The lines after it pass the same checks as the other notes when they go out and when they come in, with the rules for private notes.
- A computer with a key always has a file there, also without a private note. So the next computer sees that a key exists and asks for it instead of making another one.
- When nothing changed, STEER-IT sends the same bytes again, so there is no commit.

## What goes wrong and what happens

STEER-IT guesses none of these. When it cannot tell, nothing changes on this computer and the command says so.

| Case | What happens |
| --- | --- |
| The file of another computer is changed, cut, only packed, locked with another key or in the wrong place | not taken; the copy from before stays |
| The file of another computer is older than the copy here | not taken; the command names it |
| The own file in the repository does not open | no private note goes out; shared notes still do |
| The own file in the repository is older or gone | the next command that shares says so and writes the newest one again; a session start writes no private file then and leaves the message to that command |
| The own file there holds a note, a removal, an erase or a review date that this computer does not hold, for example after an older copy was put back | no private note goes out; the command says why and names the steps to share again |
| The own file there holds a line that this computer cannot read | the same, because it cannot tell which file is older |
| The copy here is damaged | not replaced; the command names the file to delete |
| `gpg` is missing, is too old for an option, hangs or fails | no private note goes out; shared notes still do |
| Both computers made a key at the same time | each keeps its own notes; both say that the file of the other does not open |

## Limits

- Everyone who can read the repository sees the number of the files, their size and the time of each change.
- Who can write to the repository can delete or damage the locked files. The notes on the computers stay.
- An old file that somebody shows to a computer that has no copy yet cannot be told from a new one.
- The whole history opens with the key. A deleted private note stays in it, locked. A new key does not change old files.
- When the key is lost everywhere, the locked files are lost. The notes on the computers are not locked.
- A program that runs as the person, and so also a Claude Code session, can read the private notes and the key on the computer.
- The strength against somebody who has the files rests on the 120 random bits and on AES-256 in `gpg`.
- Not tested: a `gpg` older than 2.4.8, a repository on a web host, a real second computer.

## Proof

- Two homes with one bare repository and one key: a note added on each is on the other after a sync, also after a removal and a restore. Enter alone shares nothing.
- No object of the repository holds a text, a source, an id or a day of a private note, or the key. The same search finds a shared note.
- Inside the wall of Codex, with a stand-in, and of Copilot: the key file, the private notes and their copies cannot be read from the file, with `git show` or with a fetch. A shared note is found the same way.
- A file that is changed, cut, not locked, locked with another key, older, that of another computer or under a new name changes nothing, and the command says so. The same when the own file is put back or deleted right after a send.
- A key for one repository sends nothing to another one before a new yes.
- An older copy of the home folder is put back, and the person changes an erased note in it: nothing is sent. After the steps that the command names, sharing works again, the newer notes are back and the erased note is not. The same for the other notes.
- `gpg` is missing or hangs, the settings are damaged, or everyone can read the repository: no private note goes out, and shared notes still do where they may.
