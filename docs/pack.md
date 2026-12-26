# The skills and agents that STEER-IT brings

STEER-IT can bring its own skills and agents to a session, so that a repository without them gets them too. It adds no file to the repository and changes no settings file of a coding tool.

**No session gets them yet.** This page describes the parts that exist: the script that makes the files, and the module that writes and checks a copy for one coding tool. `steer start` does not use them until a later change.

**The folder `src/steer_it/pack` holds them.** They come from basicly v0.81.6 and are a part of each installed STEER-IT.

## What is in it

| Kind | Names |
| --- | --- |
| Skills | `swarm`, `council`, `hill-climb`, `falsify-first`, `root-cause`, `blast-radius`, `test-discipline`, `plain-english`, `interface-facts` |
| Agents | `reviewer`, `researcher` |

The texts come from one release of [basicly](https://github.com/niksavis/basicly). Nobody edits them here. A wrong text is corrected in basicly, and the next release brings the correction.

## Make the files from a release

1. In `scripts/make_pack.py`, write the version, the address and the SHA-256 checksum of the basicly release in `RELEASE`. The release page on GitHub shows the checksum.
2. Run the script in the root folder of the repository:

   ```sh
   PYTHONPATH=src uv run --no-project --python '>=3.14' python scripts/make_pack.py
   ```

The script downloads the release, compares its checksum, lets basicly write the skills and agents in a temporary folder, and takes only the parts in the table. It writes `src/steer_it/pack` only when the copies for all coding tools pass the check below. When one does not, it names the file and the line, and the old files stay. They also stay when the disk is full, or when you stop the script.

The checksum covers the release of basicly only. `uvx` takes the other packages that basicly needs from the package index, in the versions that basicly allows. So read the changes in `src/steer_it/pack` before you commit them.

With `--copies FOLDER`, it also writes the copies to `FOLDER/claude` and `FOLDER/copilot`. Use them to try the files in the real tools:

```sh
claude plugin validate --strict FOLDER/claude
claude --plugin-dir FOLDER/claude
copilot --plugin-dir FOLDER/copilot --add-dir FOLDER/copilot
```

## The copy for one coding tool

`pack_copy.make` writes the copy for Claude Code or for Copilot. Each copy is a plugin folder in the form that its tool reads.

- **A skill or agent of the repository wins.** The caller names the skills and agents that the repository has itself. The copy leaves out that `SKILL.md` or that agent. The other files of the skill stay, because other skills use its scripts.
- **A script is named by its full path** in each place where the tool does not fill in the folder of a skill. So a copy works only in the folder that it was made for. The path of that folder may hold no space, quote mark or other sign that a shell reads, because the texts name it without quote marks.
- **A copy is never changed.** When the folder exists and is not exactly this copy, `make` refuses and leaves it as it is.

## The check of a copy

`make` returns the checksum of the file list in the copy. Whoever starts a session keeps this checksum outside the copy and gives it to `pack_copy.faults` later. Without it, someone who changes a file and the list together stays unseen.

The check reads the file list first. When that list is wrong, it reads no other file. It never reads an added file or a file that is larger than a whole copy may be; it only names it. It looks at the texts only when each file is as the list says.

The check names each of these faults:

- a file that is changed, missing or added, an added folder, a link in place of a file, and a file or folder that cannot be read;
- a copy that lies in another folder than the one it was made for;
- a text that needs basicly, such as a `.basicly` path or a `basicly` command;
- a link or a script path that leads to no file or out of the copy, and a script path that goes on after its end, because the check cannot follow it. After a path only a quote mark, one sign such as `.` or `,`, and then a space, the end of the line or a sign that ends a word of the shell are good;
- a folder variable that the tool does not fill in;
- an agent that names a skill which neither the copy nor the repository has;
- a `SKILL.md` with more than 500 lines, or a copy with more than 200,000 bytes;
- a missing licence file.

The checksum is the wall against a file that somebody changed. The check of the texts is no such wall: it finds mistakes in the texts of a release, and a text that is written to fool it can pass.

## Licences

Each copy holds the `LICENSE` of basicly and its `THIRD_PARTY_NOTICES.md`, which names each text that basicly took from another project.

The licence of basicly is word for word the `LICENSE` of this repository, so the script does not write it into `src/steer_it/pack` a second time. The build of the package puts it there, and a copy made from a source checkout takes it from the top folder. The checksum in `manifest.json` proves that it is the same text. When the two licences differ one day, the script writes the one of basicly into the folder.
