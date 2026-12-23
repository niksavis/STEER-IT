# What a Codex or Copilot session sees

STEER-IT starts Codex and Copilot inside bubblewrap, a Linux program that hides files from another program. Without bubblewrap they do not start. This page says what a session sees, what it can change and what stays open. Claude Code is not inside bubblewrap: it can reach all files that you can reach, and its own permission settings decide.

Three answers first:

- **Can a session read the other projects of the workspace?** Not their files, when it starts in a project. But it can read the earlier conversations of the same tool, also those about other projects. See [What stays open](#what-stays-open).
- **Can it read my SSH keys, my Git credentials or my browser data?** Not directly, when they are in your [home folder](#your-home-folder). But a session can use your SSH keys through a running SSH agent, and it can read the whole disk through Docker if your user may use Docker. Passwords in the variables of your terminal and files on other disks are open too. See [What stays open](#what-stays-open).
- **Does bubblewrap stop a session that wants to read a hidden file?** No. It prevents accidental reading, [not deliberate reading](#what-stays-open).

This page describes the newest version. `steer --version` prints yours. [Version 0.0.3](#version-003) protects much less.

A few words that this page uses:

- **Workspace folder:** the folder with `.steer-it/workspace.toml`, the list of your projects. See [Set up a workspace](usage.md#set-up-a-workspace).
- **Tracker ledger:** the folder `.basicly/ledger`, with the records of the [tracker](tracker.md).
- **Committed file:** a file that is in the last commit or that you added with `git add`.
- **Cockpit:** the terminal screen of STEER-IT that shows your sessions. See [The cockpit](usage.md#the-cockpit).
- **Full access:** `--full-access` lets Codex or Copilot run every command without asking you. bubblewrap still hides the same files.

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
| **Use it to** | Work on one project. For two projects, start two sessions | Read shared files and write in the ledger | Work when your workspace is one repository |
| **When** | You start in a project or in one of its worktrees | You start in the folder that holds `.steer-it/workspace.toml` | The list of projects is empty, and no other repository lies below the workspace folder |
| **The session sees** | Its own repository, the worktrees of that repository and their Git folder | The committed files, the tracker ledger and the list of projects | All files of the workspace |
| **It can change** | All of that, except [some files of basicly](#private-folders) | The ledger, and [more in some folders](#start-at-the-workspace-folder) | All files, except `.steer-it` and [some files of basicly](#private-folders) |
| **It can commit** | Yes, unless your Git signs commits. See [What does not work](#what-does-not-work-in-a-session) | No | Yes, unless your Git signs commits. See [What does not work](#what-does-not-work-in-a-session) |
| **It reads `.env`** | The one in the project: yes. The one in the workspace folder: no | No, unless it is a committed file | Yes |
| **Closed** | The other projects and all other files of the workspace, such as `AGENTS.md` | The projects and each file that is not committed at the start | The private folders |

In each start, the [private folders](#private-folders) are closed, except those below the start folder and those that are made later. The session cannot change the list of projects.

**A plain folder of the workspace** is special. The session sees all of that folder, also projects in it. It does not see the Git folder of the workspace, also when that folder lies outside the workspace. So Git works only inside those projects. The private folders of these projects stay open, because they are below the start folder.

**Your home folder can be the workspace.** Then start in a project. STEER-IT refuses a start at the home folder itself.

## Start in a project

The rest of the workspace is not there, also when a file or a project appears after the start. So these things do not work:

- a build that reads a neighbour project;
- a Git remote in the workspace;
- a new file or a new worktree beside the project. A worktree in a folder inside the project works.

### Worktrees

- You make a worktree while the session runs: the session sees it after its next start. Until then, do not let it run `git worktree prune`. Git finds no folder for the new worktree and removes its entry with everything that is staged there.
- The session removes a worktree that was there at its start: `git worktree remove` deletes the files and the entry in Git. Then it stops with "Device or resource busy". Delete the rest of that folder yourself, outside the session.

### Git folder in another place

- For a repository made with `git init --separate-git-dir`, run `git config core.worktree PATH` in it once. `PATH` is the folder of the project. First make sure that its `.git` file names the right Git folder.
- When the separate Git folder has the name `.git`, for example `/data/shop/.git`, keep nothing else in `/data/shop`. The next session can read and change all of it.
- The Git folder of another project in the list is closed, also when it lies outside the workspace.

### Links

Always open a project through its real path, also when STEER-IT does not refuse the start. A link directly in your home folder is the one exception. A session could replace a link, and then the same path leads to another folder at the next start. `pwd -P` prints the real path of a folder.

STEER-IT refuses `steer start`, `steer attach` and `steer up` through a link that a session could replace. It cannot see the link in two cases:

- You opened the cockpit through the link and start the session there.
- A program such as `env -C` goes to the folder and starts STEER-IT. It does not tell STEER-IT which path it used.

## Start at the workspace folder

- **New files.** Commit a file before you expect the session to see it. `steer workspace init` commits nothing, so commit a new `AGENTS.md` first. STEER-IT compares the content of each file with Git and does not trust the list of files in Git, because a tool can change that list.
- **Committed files without a change.** The session can change such a file. It cannot replace or remove it, and it cannot make a file beside it.
- **Folders in which all files are committed.** Here the session can also make, replace and remove files. It also sees each file and each repository that appears there later, also a new `.env`.
- **Files that you changed.** The session sees the committed file, without your changes, and cannot change it. The start names these files. To show your changes, commit them outside the session, then start it again.
- **Git.** `git status`, `git log` and `git diff` work. `git add`, a commit, `git switch` and a merge stop with "Read-only file system". Do this work outside the session.
- **Unfinished merge.** The session sees your side of a file, without the marks of the conflict.
- **Submodule.** It is an empty folder.
- **Your editor replaces a file while the session runs.** Outside the folders in which all files are committed, the session keeps the old file. What it writes there is lost.
- **No Git repository.** The session sees only the list of projects and the ledger.

The session cannot change, replace or delete the list of projects. It cannot move the workspace folder or a folder above it.

STEER-IT does not start Codex and Copilot in a worktree of the workspace repository, except in a workspace with one repository. The session would see the main checkout as an empty folder and could still move its branch, so work could be lost. For work on the workspace repository itself, use a Claude Code session or work without one.

## Workspace with one repository

A session works here as in a project. It can also start in a worktree of the repository, inside or outside the workspace folder.

- Worktrees and submodules of the repository do not count as other repositories. A submodule from an old version of Git can have its own `.git` folder in it. That one counts as another repository. If you added it yourself, run `git submodule absorbgitdirs PATH` once. A folder that STEER-IT cannot read counts as one.
- The session can only read `.steer-it`. A `git switch` or merge that changes this folder in the main checkout fails. Run it yourself, outside the session.
- The session also reads a repository that somebody puts there while it runs.
- When the Git folder of the repository lies outside the workspace and STEER-IT cannot check it, STEER-IT refuses the start, also in a worktree. It does not check a Git folder inside the workspace when you start in a worktree, because the session sees all of this workspace anyway.

## Private folders

Three folder names are private: `.steer-it-private`, `.basicly-local` and `.orchestrator`. STEER-IT makes `.steer-it-private` in the workspace folder and keeps it out of Git. Put a file there to keep Codex and Copilot from reading it by accident. It is no safe place for a secret.

bubblewrap hides these folders in the workspace folder, in the start folder and the folders above it, and in the worktrees of the repository. They must exist when the session starts. bubblewrap also hides the Git folder of each other repository above the start folder.

One part of `.basicly-local` is not private and cannot be changed: the committed configuration of basicly (`agents`, `fragments`, `permissions`, `skills` and `markdownlint-generated.yaml`). The session sees the committed files, without your changes.

- A `git switch`, merge or rebase that changes these files fails in the session or stops halfway. Run it yourself, outside.
- When a commit changes these files while a session runs, start the session again. Otherwise its next `git commit -a` can take the change back.

Keep the program and the file of the section [`[goal]`](usage.md#check-a-goal) in `.steer-it-private`.

## Files outside the workspace

A session sees the files outside your home folder as usual, except the closed parts of the workspace and the [hidden places](#hidden-from-codex-and-copilot). In your home folder it sees only what the next section names. What it changes outside without asking you depends on Codex and Copilot. bubblewrap does not close the network. Codex has its own rules for both.

### Your home folder

A session sees an almost empty home folder. A file that is not in this list is not there for the session, also when you make it later. When a session writes a file in another place there, it gets the error "Read-only file system". The cache folder `~/.cache` is different: a session can write there, but the files are gone after it, except in the folders of the tool itself, such as `~/.cache/copilot`. For `~/.cargo` and `~/.gradle`, see [Caches of build tools](#caches-of-build-tools).

| It sees | Can it change it? |
| --- | --- |
| The repository in which it starts, with its worktrees and its Git folder, or the start folder | Yes, within the limits of [the three starts](#the-three-starts) |
| The home of the tool itself, such as `~/.codex`, with its login and its earlier conversations, also those about other projects | Yes |
| [Caches of build tools](#caches-of-build-tools), but not your own ones | Yes |
| A [tracker vault](#tracker-vaults) that you opened | Yes |
| Your programs: `~/.local/bin`, `~/.local/lib`, `~/.cargo/bin`, `~/.rustup`, `~/.nvm`, `~/.pyenv`, `~/.volta`, `~/.asdf`, `~/go/bin`, `~/.local/share/pnpm`, the versions of fnm and mise, the Python versions and tools of uv, the tools of pipx, and the folders on `PATH` that the rule below this table allows | No |
| Your skills in `~/.agents/skills` | No |
| A cleaned copy of your Git settings: your name, your email address and settings that hold no password and run no program | No |
| Your file for ignored files and your file for attributes, when `ignore` or `attributes` is in its name | No |
| The settings of uv, Go and Cargo, without comments, when STEER-IT is sure that they hold no password and no token | No |
| The certificates in a file that a variable such as `SSL_CERT_FILE` names, without a key or other text from that file | No |
| The settings of STEER-IT | No |

"No" holds for a place in your home folder. When a link leads from one of these places to a folder outside your home folder, for example on another disk, that folder stays as open as other [files outside the workspace](#files-outside-the-workspace).

A session does not start in a folder that holds these programs or skills, or that lies above or in one of them, also when only a link leads there. So it does not start in `~/.nvm` or `~/.agents`, and not in `~/dotfiles` when `~/.local/bin` is a link to `~/dotfiles/bin`. Otherwise it could change what every other session runs. Use Claude Code there.

A link on the way to one of these places works, for example when `~/.codex` or `~/.local` is a link. Other links in your home folder are not there, also when they lead to such a place.

A folder on `PATH` in your home folder is shown only when no link leads to it that a session could have changed. A link directly in your home folder, in a folder above one of the program folders of the table, such as `~/.local`, or in such a program folder itself is fine. The start names each folder that it leaves out. If the link is yours, name the real folder on `PATH`.

STEER-IT does not open the folders with your other keys and logins, such as `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`, `~/.docker` or `~/.config/gh`, also when one is on `PATH`. In `~/.local/share`, it opens a folder on `PATH` only when a program lies in it.

You can open more in three ways. A session can read everything in such a folder, so keep no private file there:

- put a folder on `PATH`, by its real path;
- set the home of the tool to another folder with `CODEX_HOME`, `COPILOT_HOME`, `COPILOT_CACHE_HOME` or `COPILOT_PKG_CACHE_HOME`. STEER-IT refuses a folder that holds private data;
- open a vault with `steer tracker allow`.

#### What does not work in a session

Do these things yourself, or in a Claude Code session:

- **A push or a fetch that needs your login.** Git says "this session cannot read your passwords and keys". `gh` is signed out, unless a variable such as `GH_TOKEN` holds a token. If you signed in to Copilot only through `gh`, you may have to sign in to Copilot again.
- **A signed commit.** Git says "it cannot sign". Commit yourself, or run `git config commit.gpgsign false` in the repository. This also holds for your own commits there.
- **A download from a private package server.** The session does not see `~/.npmrc`, `~/.pypirc`, `~/.netrc` and the login of Cargo.
- **Your settings of uv, Go or Cargo with a password or a setting that STEER-IT does not know.** The start names the file. The tool then works with its default settings. To show the file again, move the password to another place, for example the login of the tool.
- **A new program for all projects,** such as `uv tool install`, `uv python install`, `npm install -g` or `rustup update`. These folders cannot be changed.
- **A program in another folder of your home folder.** Put the real path of its folder on `PATH` before you start STEER-IT. A folder behind a link that a session could have changed is left out. When it needs more files beside that folder, install it outside your home folder.
- **A build tool that keeps data in a place of its own there.** It gets "Read-only file system". The tools that [Caches of build tools](#caches-of-build-tools) names have a place to write. We have not tried a real download with pnpm, Gradle, Maven and NuGet in a session.
- **Your shell settings.** The session does not read `~/.bashrc` and `~/.zshrc`, so your aliases are missing.
- **A Git setting of yours that runs a program,** such as an alias or a diff tool. The settings of the repository work when the session can see the files that they name.
- **Your shared Git hooks.** Hooks from `core.hooksPath` in your own settings do not run on the commits of a session, also not a secret scan. Keep important hooks in a folder inside the repository, and name that folder in the `core.hooksPath` of the repository.

### Hidden from Codex and Copilot

These places are hidden, in your home folder or outside it, also when one is on `PATH`:

- The data of Claude Code, and the data of Copilot from Codex and of Codex from Copilot:
  - each file and folder in your home folder whose name starts with `.claude`;
  - the Claude Code folders in `.config`, `.cache`, `.local/share` and `.local/state`;
  - the temporary files of Claude Code in `/tmp` and in the folder that `CLAUDE_CODE_TMPDIR` or `TMPDIR` names;
  - the folders that `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `COPILOT_HOME` name;
  - the message sockets of Claude Code.
- The bus and the manager of your user services.
- The [private facts](usage.md#share-facts), the saved session prompts of basicly and the closed [tracker vaults](#tracker-vaults).
- The socket of Herdr, a program that shows sessions in tabs.
- The folders of STEER-IT with the open permission requests, the tool calls that wait for your answer, the socket of the cockpit and the passkeys.

These files are hidden also where the same disk is mounted a second time, as WSL does below `/mnt/wslg`. The session can read the settings of STEER-IT, but not change them. It cannot move the folders above these places.

### Caches of build tools

- A session does not use the caches of your own programs. uv, pip, pre-commit, npm, pnpm, Go, Cargo, Gradle, Maven and NuGet get caches of their own. So a session cannot put a changed package in a cache that you use later.
- **All Codex sessions share these caches, and all Copilot sessions share others.** A changed or private package from one project can reach a session of the same tool in another project.
- Of `~/.cargo`, a session shares only the folders `registry` and `git` with other sessions of the same tool, and of `~/.gradle` only `caches` and `wrapper`. Everything else that a session writes in these two folders is gone after it, also a config file.
- **What it costs.** The first build in a session downloads its packages again, and each of the two tools needs as much disk space as your own cache for the same packages. In a small test, `uv sync` took less than half a second longer.
- uv says "Failed to hardlink files; falling back to full copy". This is no fault: uv cannot link files from this cache.
- To get the disk space back, end the sessions of the tool and delete `~/.local/state/steer-it/sessions/codex/caches` or `~/.local/state/steer-it/sessions/copilot/caches`. With `XDG_STATE_HOME`, the folder `steer-it` is there. If the delete stops with "Permission denied", run `chmod -R u+w` on that folder first, because Go makes its files read-only.
- Everything else that a session puts in `~/.cache`, or in the folder that `XDG_CACHE_HOME` names, is gone after it, except in the folders of the tool itself. So a session does not start in the cache folder itself.

### More rules of Codex

Without `--full-access`, the file rules of Codex also deny the private facts, the saved session prompts and the homes of the other tools.

### Tracker vaults

A tracker vault holds the records of a tracker outside its repository. A session cannot open the vaults on this computer. It can read and write the tracker in `.basicly/ledger` of its own project.

- `steer tracker allow` opens one vault for one repository. Run it yourself, in a terminal, in that repository. STEER-IT refuses it inside a coding agent.
- Sessions that start in this repository, or in a worktree of it, can then read and write all records in the vault, also those of other projects. Another repository with the same vault needs its own `allow`.
- `steer tracker close` closes the vault again for the repository. `steer tracker` lists the open ones.
- A vault stays closed while `.basicly-tracker.toml` differs from the last commit. A committed change that names another vault closes it until you run `allow` again.

## What stays open

bubblewrap prevents accidental reading, not deliberate reading. A session can go around it:

- A session can ask another program of the same user, such as tmux, to read a hidden file. A program of the same user can also change which vaults are open.
- Without `--full-access`, a command that you allow outside the sandbox of Codex can read everything that bubblewrap shows.
- The variables of your terminal stay open, also passwords and tokens such as `GH_TOKEN`. Start STEER-IT from a terminal without them.
- STEER-IT looks at each program folder twice, at the beginning and at the end of a start. A session that runs at that moment could still exchange a folder on `PATH` after the second look.
- A running SSH agent stays open. Your own Git settings do not use it in a session, but a program there, or a Git setting of the repository, can use your keys through it. So a session can download a closed vault from its Git address. `ssh-add -l` shows the keys in your agent. If a session must not use them, keep them out of the agent as long as a session runs.
- Other services of your user stay open too, such as Docker. A program that may use Docker can read the whole disk.

These files of other projects stay open. The first three are closed when they lie in your home folder:

- the worktrees of another project outside the workspace;
- the outside Git folder of a repository that is not in the list, or whose folder was moved away;
- a second Git folder from which another project borrows its objects, as after `git clone --shared`;
- a Git folder that you put in a place that each session needs, for example the temporary folder or the home of the tool;
- the Git data of a submodule in its main project;
- another project that you mount inside your project;
- a project in the workspace that is a mount, when the same disk is mounted in a second place;
- the earlier conversations of the same tool, also those about other projects;
- the packages of other projects in the shared [caches of build tools](#caches-of-build-tools) of the same tool.

These private files stay open:

- the private folders of a repository outside the workspace and outside your home folder;
- a private folder that is made after the start, or that lies below the start folder;
- the private folders of a worktree that you moved without `git worktree move`, until you run `git worktree repair`;
- Git data that no branch, tag, stash, reflog or index names, for example a file that was staged and taken out again.

These files outside the workspace stay open:

- each file outside your home folder that your user can read, for example on another disk, or on the Windows drives in WSL with your Windows user folder;
- a second mount of only a part of the hidden data, such as one Claude Code folder;
- these places when they are made after the start: a new `claude` folder in `/tmp` other than the one of your user, a folder that a variable names outside your home folder, and a second mount of the disk.

## STEER-IT refuses the start

The message says what is wrong and what to do. In this table, `…` stands for a name or a path. Other messages say what to do in the same way.

| The message says | What to do |
| --- | --- |
| the path `…` goes through the link `…` | Use the real path that the message names. Then start again. |
| `….git` names its Git folder through the link `…` | Make sure that this is the Git folder of the project. Then write its real path in the `.git` file. |
| `….git` is a link to `…` | First make sure that this is the Git folder of the project, because a tool could have made the link. Then put the folder in the place of the link. If it belongs to another project, remove only the link. |
| the Git data of `…` is in `…`, which does not name this folder as its own | Look at the `.git` file of the project first, because a tool could have changed it. If it names the right Git folder, go to the project and run `git config core.worktree "$(pwd -P)"`. In a worktree, run `git worktree repair` in the main checkout instead. |
| the Git data of the project `…` is in `…`, which does not name this project as its own | Do the same in the project that the message names, not in the one that you start in. Until then, STEER-IT refuses each start in the other projects and at the workspace folder. |
| `…` names `…` as its Git folder, and Codex needs this folder or a folder in it | Correct the `.git` file of the project that the message names. A tool could have changed it. |
| the Git data of `…` is no repository | Repair the `.git` that the message names. Remove it when the folder belongs to the project around it. |
| this folder is a worktree of the workspace repository | Start in a project or in a worktree of a project. This does not stop a workspace with one repository. |
| `…` lies in a worktree of the workspace, outside the workspace folder | Start in a project below the workspace folder. In that worktree, also in a project in it, the session would see the other projects. This does not stop a workspace with one repository. |
| `…` in the Git data of `…` is a link | A tool could have made this link. First look at `git log`. If it shows your commits, save those that you did not push with `git format-patch`. Then remove the link, and put the file or the folder back from a backup, or clone the project again from its original address, not from this folder. Do not copy what the link names, because that can be the data of another project. |
| `…` lets `…` use Git objects from another place | If you made this repository with `git clone --shared` or `--reference`, clone it again from its original address, not from this folder, and without this option. A commit that you did not push is not in the new clone, so push it first, or save it with `git format-patch`. If not, a tool could have made the file `alternates` that the message names: remove it. Do not run `git repack` before that, because it can copy the objects of another project into this one. |
| extensions.refStorage in `…` names another place for the branches of `…` | Did you set this yourself? Then leave it, and use this repository only with Claude Code. If not, a tool could have written it: run `git config --file PATH --unset-all extensions.refStorage` with the file that the message names. |
| the Git history of `…` holds private files | A file of a private folder was committed once, and it is not one of the [files of basicly](#private-folders) that a session may see. STEER-IT looks in each branch, tag and stash and in the reflog. Start in a project with a repository of its own, or use Claude Code. |
| `…` has private files staged in Git | Take them out with `git rm -r --cached PATH`. |
| `…` has staged changes in `.basicly-local` | Commit them or take them out of the index. |
| `…` is a link, so another place decides which projects this workspace has | Put the file or the folder itself in the place of the link. |
| this workspace keeps its list of projects in an old place | Read `.steerly/workspace.toml` first, because a tool could have written it. Then move it to `.steer-it/workspace.toml`. This stops a start in a workspace with one repository. |
| `confirm` or `north_star` under [goal] in `.steer-it/workspace.toml` names `…` | Name a real file below the workspace folder, best in `.steer-it-private`. See [Check a goal](usage.md#check-a-goal). |
| Codex cannot start at the top of the home folder | Start in a project folder. |
| Codex cannot open `…`, because every session uses the programs or skills in `…` | Start in another folder. To work on this one, such as `~/.agents`, `~/.nvm` or the folder that a link leads to, use Claude Code. |
| Codex cannot open `…`, because this folder is your home folder, or it holds or belongs to private data in it | Start in the folder of a project. Do not keep a project in a folder such as `~/.config` or `~/.cache`. |
| `CODEX_HOME` or another variable names `…`, which is your home folder, or it holds or belongs to private data in it | Set this variable to a folder that holds nothing else, or remove it. |
| `…` is in `…`, a folder that STEER-IT does not show to a session | Install Codex or Copilot in another folder, for example `~/.local/bin`. |
| Git cannot read `…`, so STEER-IT cannot take the passwords out of it | Run `git config --file PATH --list` with the file that the message names. Git says which line is wrong. Correct it, then start again. |
| `…` is a cache folder | Start in another folder. |
| the workspace `…` is in the cache folder `…` | Move the workspace to another folder. |
| Codex cannot open this folder, because STEER-IT hides it | Start in another folder. |

For Copilot, the message says "GitHub Copilot CLI" and not "Codex".

## Version 0.0.3

A newer version closes the points of this section for a session that starts in a project or at the workspace folder. Your files outside the home folder stay open. Two starts still show more: a workspace with one repository, and a plain folder with projects in it. See [The three starts](#the-three-starts).

With version 0.0.3, treat every file of the workspace as open to a Codex or Copilot session, wherever in the workspace it starts. The session can:

- read all files of the workspace: the other projects, `.env` files, the tracker in `.basicly/ledger`, and private folders such as `.basicly-local`, `.orchestrator` and `.steer-it-private`;
- change them with your approval or with full access. Codex can change the files below its start folder without asking, so at the workspace folder that is every project;
- read your other files, such as SSH keys, Git credentials and browser data;
- read data of Claude Code or of the other tool that appears in `~/.cache` after the start, and all such data in another folder that `XDG_CACHE_HOME` names;
- move or remove a folder that is directly in your cache folder. What it makes there stays after the session.

STEER-IT 0.0.3 also starts these tools when their home folder or your cache folder goes through a link that the tool could replace. So use 0.0.3 with Codex and Copilot only when they may read your other files too, and may change every file of the workspace.
