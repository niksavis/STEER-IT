# The tracker inside STEER-IT

STEER-IT keeps goals, tasks, decisions and reports in a tracker. The tracker comes with the package. You install nothing else for it.

## Read and write records

`steer ledger VERB` runs the tracker on the ledger of the folder you are in. A ledger is the folder `.basicly/ledger` of a repository. `steer workspace init` makes one for a workspace.

| Command | What it does |
| --- | --- |
| `steer ledger ready` | lists the records that can start now |
| `steer ledger show ID` | prints one record with its comments |
| `steer ledger start --title TEXT --why TEXT --check TEXT` | makes one task and claims it |
| `steer ledger finish ID --result TEXT -- COMMAND` | keeps the check that passed and closes the task |
| `steer ledger comment ID --text TEXT` | adds a comment |
| `steer ledger sync` | shares and fetches records, when the ledger has a vault |

A claim in a ledger without a vault holds the id of the coding agent session that made it, so the cockpit can show which session works on the task. In a ledger with a vault, the claim shows the name in `git config basicly.holder`. Set that name yourself before the first claim there.

## Use one workspace on two computers

There are two ways. With a shared repository, each task reaches your other computers by itself. Without one, you carry the tasks with your own Git commits.

### Share the tasks through a private repository

1. Make an empty private Git repository, for example on GitHub. Let Git on this computer sign in to it, as you do for your other repositories.
2. On the computer that has your tasks, run `steer setup FOLDER --share ADDRESS`. FOLDER is the workspace. ADDRESS is `https://HOST/OWNER/NAME`, `ssh://git@HOST/OWNER/NAME` or `git@HOST:OWNER/NAME`.
3. Read what it says and answer `y`. It names the number of tasks, who can read them and the files that change. Before your answer it sends nothing.
4. Wait until it says `Done`. Let no agent write tasks before that.
5. On each other computer, run the same command for the folder that holds your projects there.

Everyone who can read the repository can read your tasks. Git keeps what was sent in its history, also when you delete a task later. In the tasks that it sends in this step, STEER-IT replaces your Git name, your email address, your login and the name of the computer. A login or computer name that is also the beginning of each task id stays, and the question names it.

Each later task and comment goes to the repository as it is written, with your Git name and your email address. Nothing is replaced in it.

STEER-IT makes no repository and never changes who can read one. Over the web, it tests without your login if everyone can read the repository, and then refuses it. The test uses the proxy and the certificates of your Git settings. When the test of an `https` address gives no clear answer, STEER-IT refuses it too. For an SSH address it then asks you to look at the page of the repository yourself. It also refuses an address with a password or a token, and does not print that address.

On the first computer, `.basicly-tracker.toml` then names the repository. The tasks as they were stay in `.basicly/ledger-archive`.

When a run stops half way, no task is lost. STEER-IT reads the tasks and writes nothing to them until the run has finished, and each refused write names the command that finishes it. When the run stopped in the short moment in which it moves the tasks, reading names that command too. Run it. To stop sharing instead, delete the file `.basicly/ledger-sharing`. What was sent stays in the repository.

STEER-IT cannot stop a program that writes to the tracker files directly, without `steer ledger`. When an agent does this while the tasks are sent, its task stays on this computer, but the repository cannot take it. STEER-IT then says so. Make a new empty private repository, run the command with its address and delete the old one.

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
