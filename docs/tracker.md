# The tracker inside STEER-IT

STEER-IT keeps goals, tasks, decisions and reports in a tracker. The tracker comes with the package. You install nothing else for it.

## Read and write records

`steer ledger VERB` runs the tracker on the ledger of the folder you are in. A ledger is the folder `.basicly/ledger` of a repository. `steer workspace init` makes one for a workspace.

Most projects need no ledger of their own. In a project that `steer workspace add` put on the list, `steer ledger` and `steer report` use the ledger of the workspace. They do so in each subfolder and Git worktree of the project too. When a command makes a task that way, it says that the workspace holds it.

There is one exception. STEER-IT cannot find the workspace from a worktree when both the worktree and the Git folder of the project are outside it. A Git folder is outside only when you put it there yourself, for example with `git init --separate-git-dir`. The first task in such a worktree makes a new tracker there, as in every repository that is not on the list. The command then says that a new tracker was made in this folder, and that it is not the tracker of a workspace. To use the tracker of the workspace, run the command in the folder of the project.

A project that has the folder `.basicly/ledger` or the file `.basicly-tracker.toml` keeps its own ledger. There, `steer ledger --workspace VERB` uses the ledger of the workspace. Write `--workspace` before the verb. When more than one workspace holds the folder, such as a git worktree in a second workspace, it uses the one that lists the project. When none or more than one lists it, or STEER-IT cannot read a list, the command writes nothing and names the folders in which you can type it without `--workspace`. To give a project its own ledger, make the folder `.basicly/ledger` in it and then its first task.

Codex and Copilot sessions in a project cannot see the files of the workspace. There, `steer ledger` and `steer report` say so and write nothing, unless the project has its own ledger.

| Command | What it does |
| --- | --- |
| `steer ledger ready` | lists the records that can start now |
| `steer ledger show ID` | prints one record with its comments |
| `steer memory ask WORDS` | searches the code, the project memory, records, notes, lessons and goals and prints one JSON answer |
| `steer memory about THING` | shows who calls a function, which commits changed it and for which task |
| `steer ledger start --title TEXT --why TEXT --check TEXT` | makes one task and claims it |
| `steer ledger finish ID --result TEXT -- COMMAND` | keeps the check that passed and closes the task |
| `steer ledger comment ID --text TEXT` | adds a comment |
| `steer ledger sync` | shares and fetches records, when the ledger has a vault |

A claim in a ledger without a vault holds the id of the coding agent session that made it, so the cockpit can show which session works on the task. In a ledger with a vault, the claim shows the name in `git config basicly.holder`. Set that name yourself before the first claim there.

## Use one workspace on two computers

There are two ways. With a shared repository, each task reaches your other computers by itself. Without one, you carry the tasks with your own Git commits.

### Share the tasks through a private repository

When another computer already has a Git copy of this workspace, first commit `.basicly/ledger` on both, pull and push, so that one computer has every task. Then share from that one.

1. Make an empty private Git repository, for example on GitHub. Let Git on this computer sign in to it, as you do for your other repositories.
2. On the computer that has your tasks, run `steer setup FOLDER --share ADDRESS`. FOLDER is the workspace. ADDRESS is `https://HOST/OWNER/NAME`, `ssh://git@HOST/OWNER/NAME` or `git@HOST:OWNER/NAME`.
3. Read what it says and answer `y`. It names the number of tasks, comments, earlier versions and deleted tasks, who can read them and the files that change. Before your answer it sends nothing, and Enter alone means no. It asks only a person in a terminal, so a script cannot share your tasks.
4. Wait until it says `Done`. Let no agent write tasks before that.
5. On each other computer, run the same command for the folder that holds your projects there.

Everyone who can read the repository can read your tasks.

**Earlier versions and deleted tasks go too.** The tracker keeps each title and text that you replaced and each task that was deleted, and sharing sends all of it. A name or a secret that you removed from a task is still in there, and everyone who can read the repository can read it. Run `steer setup FOLDER --earlier` to see these earlier versions and deleted tasks on your computer. It sends and changes nothing. STEER-IT cannot share only the present state of your tasks.

The same holds for each later change. When you replace a text or delete a task after the sharing, the earlier version stays in the history of the repository, and you cannot take it back.

In the tasks that it sends in this step, STEER-IT replaces your Git name, your email address, your login and the name of the computer. A login that is also the beginning of each task id stays, and the question names it. A computer name of four or more letters that is also that beginning makes STEER-IT refuse, before it asks and before it sends anything.

Each later task and comment goes to the repository as it is written, with your Git name and your email address. Nothing is replaced in it.

In this version you cannot turn the sharing off again. To keep later tasks on this computer, take away its access to write to the repository, on the web page of the repository. New tasks and comments then wait on this computer, you see them there, and each write says that it is not confirmed as shared. They go out as soon as the computer can write to the repository again.

STEER-IT makes no repository and never changes who can read one. Over the web, it tests without your login if everyone can read the repository, and then refuses it. The test uses the proxy and the certificates of your Git settings. When the test gives no clear answer, STEER-IT says so and asks if the repository is private. Look at its web page first. Enter alone means no, and then nothing is sent. STEER-IT also refuses an address with a password or a token, and does not print that address.

#### When the repository becomes public later

STEER-IT repeats the test before it sends tasks, when its last answer is 10 minutes old or older. The test takes 3 seconds at most. A write that only waits on this computer starts no test.

| The test says | What STEER-IT does |
| --- | --- |
| Everyone can read the repository | It sends no task there, and refuses a claim with the reason. New tasks and comments wait on this computer, and so does the claim. The cockpit tells you once. `steer status` and `steer doctor` say it until the repository is private again. |
| It is private | It sends the tasks, and also those that waited. |
| No clear answer | It goes on sending. After 24 hours of such answers, the cockpit tells you once to look at the web page of the repository. After the answer that everyone can read it, STEER-IT sends nothing until the test says that it is private. |
| This computer has no network | The tasks wait, as before. |

What was sent before the repository became public cannot be taken back. To go on, make the repository private on its web page. STEER-IT notices it with a later write.

STEER-IT cannot see everything:

- The test covers only what `steer` sends. Another program that writes to the tracker directly, such as a tracker hook of basicly, a computer without STEER-IT or one with an older version, sends without a test.
- For up to 10 minutes after the last test, tasks can still go to a repository that has just become public.
- The test asks only if everyone can read the repository without a login. It does not see that a new person got access, or that everyone with an account on that host can read it.
- An address of another form than those in step 2, for example in a `.basicly-tracker.toml` that you wrote yourself, never gets a clear answer.

On the first computer, `.basicly-tracker.toml` then names the repository. The tasks as they were stay in `.basicly/ledger-archive`.

When a run stops half way, no task is lost. STEER-IT reads the tasks and writes nothing to them until the run has finished, and each refused write names the command that finishes it. When the run stopped in the short moment in which it moves the tasks, reading names that command too. Run it.

To stop sharing before the run has finished, do these two steps in this order. What was sent stays in the repository.

1. Run `steer setup FOLDER`. It puts the tasks back into their place and says that they are not shared yet. When it says that the tasks are only on this computer, nothing is shared and you are done. When it says neither, the tasks are in the repository already, and these steps cannot stop the sharing any more: leave out the second step.
2. Run `rm FOLDER/.basicly/ledger-sharing`. Do not delete this file before the first step: a run that stopped while it moved the tasks then leaves the tracker closed.

#### When this computer has tasks that the repository does not have

The repository takes the tasks of a workspace once, in one piece. It cannot take the rest later in these cases:

- A program wrote to the tracker files directly, without `steer ledger`, while the tasks were sent.
- This folder is a Git copy of the workspace, and it has a task or a comment that was not there when the other computer shared.
- A `git pull` changed `.basicly/ledger-archive` after the tasks moved.
- Two computers sent the tasks of their own workspaces at the same time.

STEER-IT then stops and no task is lost. It names each task that is only in this folder, or that has a comment only there. It prints one command that moves the old files to a new folder `.basicly/ledger-kept` and joins the repository. It never overwrites an earlier folder of that name. Run the command, then add the named tasks and comments again with `steer ledger`. Keep the folder until you have done that. Do not delete the repository: it may hold tasks that no other place has.

After two computers sent their own workspaces, the list has two orchestration records. `steer setup` names both and asks you to close one.

When a stopped run left the file `.basicly/ledger-freeze.lock` and STEER-IT cannot prove that the run has ended, it names the file and changes nothing. Make sure that no `steer setup` runs, delete the file and run the command again.

`steer setup` refuses to join a folder that has tasks of its own with a repository that holds the tasks of another workspace with the same id prefix. Codex and Copilot sessions cannot read a shared repository until you [open it](session-view.md#tracker-vaults) with `steer tracker allow`.

### Carry the tasks with your own commits

Commit the folder `.basicly/ledger` of the workspace, and pull and push it with Git as you do with other files. When both computers added tasks, `git merge` and `git pull` keep the tasks of both.

STEER-IT writes two small files into that folder for this. `.gitattributes` tells Git to keep the lines of both sides. `.gitignore` keeps out the files that the tracker makes again by itself. STEER-IT writes only the rules that your repository does not have yet. It never changes a rule file of yours, and a merge rule of yours stays in force, also a different one. When such a rule can stop Git from keeping both tasks, STEER-IT says so and names what is missing.

A workspace from an earlier version gets the two files at the next `steer setup`, `steer workspace init` or write with `steer ledger`. When another computer has the workspace already, add a task or a comment there with `steer ledger`, do what it prints and commit the folder before you pull. Make that first pull with `git pull --no-rebase`: a rebase repeats your older commits and can stop at files that Git no longer holds. If you pulled in another way and Git reports a conflict in this folder, run no `steer ledger` command. Run `git merge --abort`, or `git rebase --abort` after a pull with a rebase. No task is lost. Do those steps and pull again with `git pull --no-rebase`. Git may still hold files that the tracker makes again by itself, and two computers cannot join those. STEER-IT then prints a `git rm --cached` command at each write. Run it in the folder of the workspace before that commit. It takes the files out of Git and leaves them on your disk.

The ids of new tasks start with the same word as the id of the orchestration record. `steer ledger config set prefix WORD` changes that word for new tasks. In an older workspace, the tracker may have taken the word from the name of the folder. When STEER-IT writes its rule files there, it corrects that word and says so. When it cannot tell if you chose the word, it keeps it and prints the command that changes it. After that your choice stays, also in a clone. Choose the word on one computer, commit and pull before you change it on another. When both rule files are your own, STEER-IT refuses the word that the tracker takes from the name of the folder by itself, because it cannot tell it from your choice.

GitHub does not use these rules when it checks a pull request, so it can show a conflict there. Merge such a branch on your computer.

## Checks before a write

Before a write, STEER-IT refuses a text that holds a secret or the path of your home folder. The same check runs for `steer report`, `goal`, `decide` and `lessons`. It comes from the package, so a repository cannot switch it off.

## Where the tracker comes from

The build copies the tracker and four checks of [basicly](https://github.com/niksavis/basicly) into `steer_it/bundled`. The file `manifest.json` there names the basicly version and the SHA-256 of each copied file. In a source checkout, STEER-IT runs the same files from `.basicly/core`.

A ledger can be made for one tracker version. When STEER-IT brings another version, it changes nothing and names both versions.
