# What a Codex or Copilot session sees

STEER-IT starts Codex and Copilot inside bubblewrap. bubblewrap hides files from them. This page says what a session sees, what it can change and what stays open. Claude Code sessions are not inside bubblewrap.

This page describes the newest version. [Version 0.0.3](#version-003) protects much less.

- [The three starts](#the-three-starts)
- [Start in a project](#start-in-a-project)
- [Start at the workspace folder](#start-at-the-workspace-folder)
- [Workspace with one repository](#workspace-with-one-repository)
- [Private folders](#private-folders)
- [Files outside the workspace](#files-outside-the-workspace)
- [What stays open](#what-stays-open)
- [STEER-IT refuses the start](#steer-it-refuses-the-start)

## The three starts

| | In a project | At the workspace folder | Workspace with one repository |
| --- | --- | --- | --- |
| **When** | You start in a project or in one of its worktrees | You start in the folder that holds `.steer-it/workspace.toml` | The list of projects is empty, and no other repository lies below the workspace folder |
| **The session sees** | Its own repository, the worktrees of that repository and their Git folder | The files that Git holds, the tracker ledger and the list of projects | All files, also `.env` and files that Git does not hold |
| **It can change** | All of that, and it can commit | The ledger, and files in some folders. It cannot commit | All files except `.steer-it`, and it can commit |
| **Closed** | The other projects and all other files of the workspace, such as `AGENTS.md` and `.env` | The projects and each file that Git does not hold | |

In each start, the [private folders](#private-folders) are closed, and the session cannot change the list of projects.

Two other starts are possible:

- **A plain folder of the workspace.** The session sees all of that folder, also projects in it. It does not see the Git folder of the workspace, so Git works only inside those projects.
- **Your home folder is the workspace.** Each session sees all of the workspace, except the private folders and the data in [Files outside the workspace](#files-outside-the-workspace).

## Start in a project

The rest of the workspace is not there, also when a file or a project appears after the start. So these things do not work:

- a build that reads a neighbour project;
- a Git remote in the workspace;
- a new file or a new worktree beside the project.

### Worktrees

- You make a worktree while the session runs: the session sees it after its next start. Until then, do not let it run `git worktree prune`. Git finds no folder for the new worktree and removes its entry with everything that is staged there.
- The session removes a worktree that was there at its start: `git worktree remove` deletes the files and the entry in Git. Then it stops with "Device or resource busy". Delete the rest of that folder yourself, outside the session.

### Git folder in another place

- For a repository made with `git init --separate-git-dir`, run `git config core.worktree PATH` in it once. `PATH` is the folder of the project. First make sure that its `.git` file names the right Git folder.
- When the separate Git folder has the name `.git`, keep nothing else in the folder that holds it. A session can open that folder at its next start.
- The Git folder of another project in the list is closed, also when it lies outside the workspace.

### Links

Open the project through its real path. A link directly in your home folder is fine. STEER-IT refuses other links that a session could replace. It cannot see the link when you start the session in the cockpit, so open the cockpit in the real folder too.

## Start at the workspace folder

- **New files.** Git must hold a file before the session sees it. `steer workspace init` commits nothing, so commit a new `AGENTS.md` first. STEER-IT compares the content of the files, because a tool can change the list of files in Git.
- **Files that you changed.** The session sees the file as Git holds it, without your changes, and cannot change it. The start names these files. To show your changes, commit them outside the session, then start it again.
- **Git.** `git status`, `git log` and `git diff` work. `git add`, a commit, `git switch` and a merge stop with "Read-only file system". Do this work outside the session.
- **Unfinished merge.** The session sees your side of a file, without the marks of the conflict.
- **Submodule.** It is an empty folder.
- **Folders in which Git holds every file.** The session can work in them. It also sees each file and each repository that appears there later.
- **Other folders.** The session can change a file, but not make, replace or remove one. When your editor replaces such a file while the session runs, the session keeps the old one. What it writes there is lost.
- **No Git repository.** The session sees only the list of projects and the ledger.

The session cannot change, replace or delete the list of projects. It cannot move the workspace folder or a folder above it.

STEER-IT does not start Codex and Copilot in a worktree of the workspace repository. The session would see the main checkout as an empty folder and could still move its branch, so work could be lost. For work on the workspace repository itself, use a Claude Code session or work without one.

## Workspace with one repository

A session works here as in a project, also in a worktree of the repository.

- Worktrees and submodules of the repository do not count as other repositories. A folder that STEER-IT cannot read counts as one.
- The session can only read `.steer-it`. A `git switch` or merge that changes this folder in the main checkout fails. Run it yourself, outside the session.
- The session also reads a repository that somebody puts there while it runs.

## Private folders

The private folders are `.basicly-local`, `.orchestrator` and `.steer-it-private`. bubblewrap hides them in each worktree that exists at the start. It also hides the Git folder of each repository above the start folder.

One part of `.basicly-local` is not private: the committed configuration of basicly (`agents`, `fragments`, `permissions`, `skills` and `markdownlint-generated.yaml`). The session sees it as Git holds it, without your changes, and cannot change it.

- A `git switch`, merge or rebase that changes these files fails in the session or stops halfway. Run it yourself, outside.
- When a commit changes these files while a session runs, start the session again. Otherwise its next `git commit -a` can take the change back.

Keep the program and the file of the section [`[goal]`](usage.md#check-a-goal) in `.steer-it-private`.

## Files outside the workspace

A session sees and changes your other files as usual, except these.

### Hidden from Codex and Copilot

- The data of Claude Code and of the other tool:
  - each file and folder in your home folder whose name starts with `.claude`;
  - the Claude Code folders in `.config`, `.cache`, `.local/share` and `.local/state`;
  - the temporary files of Claude Code in `/tmp` and in the folder that `CLAUDE_CODE_TMPDIR` or `TMPDIR` names;
  - the folders that `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `COPILOT_HOME` name;
  - the message sockets of Claude Code.
- The bus and the manager of your user services.
- The private facts, the saved session prompts of basicly and the closed tracker records.
- The Herdr socket.
- The folders of STEER-IT with the open permission requests, the held calls, the socket of the cockpit and the passkeys.

These files are hidden also where the same disk is mounted a second time, as WSL does below `/mnt/wslg`. The session can read the settings of STEER-IT, but not change them. It cannot move the folders above these places.

### Top of your home folder

- A session cannot make a file there and cannot replace one, such as `.gitconfig`. A new file there is seen only after the next start.
- Without `--full-access`, Codex does not start at the top of your home folder.

### Cache folder

This is `~/.cache`, or `XDG_CACHE_HOME`.

- A session sees what exists at its start, without the folders of another tool. It can write in these folders. It cannot move, replace or remove a file or folder that is directly in the cache folder.
- What the session makes directly in the cache folder is gone after it, also a Git worktree. So a session does not start in the cache folder itself.
- A cache folder that is also your temporary folder or your runtime folder stays as it is.

**More rules of Codex.** Without `--full-access`, the file rules of Codex also deny the private facts, the saved session prompts and the homes of the other tools.

### Tracker vaults

A tracker vault holds the records of a tracker outside its repository. A session cannot open the vaults on this computer. It can read and write the tracker in `.basicly/ledger` of its own project.

- `steer tracker allow` opens one vault for one repository. Run it yourself, in a terminal, in that repository. STEER-IT refuses it inside a coding agent.
- Sessions that start in this repository, or in a worktree of it, can then read and write all records in the vault, also those of other projects. Another repository with the same vault needs its own `allow`.
- `steer tracker close` closes the vault again for the repository. `steer tracker` lists the open ones.
- A vault stays closed while `.basicly-tracker.toml` differs from the last commit. A committed change that names another vault closes it until you run `allow` again.

## What stays open

bubblewrap stops reading by accident, not on purpose. A session can go around it:

- Codex can ask another program of the same user, such as tmux, to read a hidden file. A program of the same user can also change which vaults are open.
- Without `--full-access`, a command that you allow outside the sandbox of Codex can read everything that bubblewrap shows.
- The files with your Git credentials are open, because a session needs them to push. So Codex and Copilot can download a closed vault from its Git address to another folder. If that must not happen, do not start them on a computer whose Git login can read the vault.

These files of other projects stay open:

- the worktrees of another project outside the workspace;
- the outside Git folder of a repository that is not in the list, or whose folder was moved away;
- another store of objects that a Git folder uses;
- a Git folder that you put in a place that each session needs, for example the temporary folder or the home of the tool;
- the Git data of a submodule in its main project;
- another project that you mount inside your project;
- a second mount of a project that is a mount of its own in the workspace.

These private files stay open:

- the private folders of a repository outside the workspace;
- a private folder that is made after the start, or that lies below the start folder;
- the private folders of a worktree that you moved without `git worktree move`, until you run `git worktree repair`;
- Git data that no branch, tag, stash, reflog or index names, for example a file that was staged and taken out again.

These files outside the workspace stay open:

- your other files. Codex can also read them;
- a second mount of only a part of the hidden data, such as one Claude Code folder;
- the Claude Code programs in `.local/share/claude`;
- Claude Code data on a Windows drive;
- these places when they are made after the start: a folder for data of Claude Code or of the other tool in `.config` or `.local`, a new `claude` folder in `/tmp` other than the one of your user, a folder that a variable names outside your home folder, and a second mount of the disk.

In a workspace with one repository, STEER-IT does not check a Git folder inside the workspace when you start in a worktree. The session sees all of this workspace anyway.

## STEER-IT refuses the start

The message says what is wrong and what to do. The most common ones:

| The message says | What to do |
| --- | --- |
| the start folder `…` goes through the link `…` | Go to the real folder that the message names. Then start again. |
| `….git` names its Git folder through the link `…` | Make sure that this is the Git folder of the project. Then write its real path in the `.git` file. |
| `….git` is a link to `…` | Put the Git folder in the place of the link. |
| the Git data of `…` is in `…`, which does not name this folder as its own | Look at the `.git` file first, because a tool could have changed it. If it is right, run `git config core.worktree PATH` there. In a worktree, run `git worktree repair` in the main checkout. |
| the Git data of the project `…` is in `…`, which does not name this project as its own | The same, for the project that the message names. Until then, STEER-IT refuses each start in the other projects and at the workspace folder. |
| `…` names `…` as its Git folder, and Codex needs this folder or a folder in it | Correct the `.git` file of the project that the message names. A tool could have changed it. |
| the Git data of `…` is no repository | Repair the `.git` that the message names. Remove it when the folder belongs to the project around it. |
| this folder is a worktree of the workspace repository | Start in a project or in a worktree of a project. |
| `…` lies in a worktree of the workspace, outside the workspace folder | Start in a project below the workspace folder. |
| the Git history of `…` holds private files | Git holds another file of a private folder, in a branch, a tag, a stash or the reflog. Start in a project with a repository of its own, or use Claude Code. |
| `…` has private files staged in Git | Take them out with `git rm -r --cached PATH`. |
| `…` has staged changes in `.basicly-local` | Commit them or take them out of the index. |
| `…` is a link, so another place decides which projects this workspace has | Put the file or the folder itself in the place of the link. |
| this workspace keeps its list of projects in an old place | Read `.steerly/workspace.toml` first, because a tool could have written it. Then move it to `.steer-it/workspace.toml`. This stops a start in a workspace with one repository and in your home folder as the workspace. |
| `confirm` or `north_star` under [goal] in `.steer-it/workspace.toml` names `…` | Name a real file below the workspace folder, best in `.steer-it-private`. See [Check a goal](usage.md#check-a-goal). |
| Codex cannot start at the top of the home folder with limited access | Start in a project folder, or add `--full-access`. |
| `…` is a cache folder | Start in another folder. |
| the workspace `…` is in the cache folder `…` | Move the workspace to another folder. |
| Codex cannot open this folder, because STEER-IT hides it | Start in another folder. |

For Copilot, the message says "GitHub Copilot CLI" and not "Codex".

## Version 0.0.3

With version 0.0.3, treat every file of the workspace as open to a Codex or Copilot session, wherever in the workspace it starts. The session can:

- read all files of the workspace: the other projects, `.env` files, the tracker in `.basicly/ledger`, and private folders such as `.basicly-local`, `.orchestrator` and `.steer-it-private`;
- change them with your approval or with full access. Codex can change the files below its start folder without asking, so at the workspace folder that is every project;
- read data of Claude Code or of the other tool that appears in `~/.cache` after the start, and all such data in another folder that `XDG_CACHE_HOME` names;
- move or remove a folder that is directly in your cache folder. What it makes there stays after the session.

STEER-IT 0.0.3 also starts these tools when their home folder or your cache folder goes through a link that the tool could replace. So use 0.0.3 with Codex and Copilot only in a workspace in which they may read and change every file.
