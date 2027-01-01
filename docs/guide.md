# STEER-IT user guide

[All pages of the documentation](README.md)

## Before you start

Use [the install command](../README.md#install) first. You can run `steer needs` to check your agents without creating a workspace. A message that a tool is missing means STEER-IT could not check that tool.

Start with a project you trust. Your coding tools can change files and run commands.

- **Claude Code** uses your Claude Code settings.
- **Codex** can change files in its start folder and asks you before it goes further. STEER-IT starts it so that you approve, not a second agent of Codex. A rule for apps in your Codex settings, or a command that you allowed before, stays. A line at the top of a new Codex tab says how the tab started, not what you change later. To change it for one session, type `/permissions` in the tab ([details](usage.md#start-one-session)). `git commit` needs your approval there. Use `--sandbox read-only` on [the command line](usage.md#start-one-session) for less. A Codex conversation that opens again is read-only until you change it with `/permissions`.
- **Copilot** asks you before it edits a file or runs a command that changes something.

The limit is on changes, not on reading: Codex reads a file without asking, and Copilot usually asks first. STEER-IT hides most of your home folder from both, such as SSH keys, saved passwords and other projects. Files on other disks, the variables of your terminal and a running SSH agent [stay open](session-view.md#what-stays-open). This prevents accidental reading, not deliberate reading. Version 0.0.3 has no such protection: there, both tools can read almost all your files.

Full access lets Codex or Copilot run every tool and command without asking you. Only you can give it: choose Access in the New session panel, or add `--full-access` to `steer start`.

Install the coding tool you want to use and sign in to it first. STEER-IT is free, but the provider of the tool may charge you. Hosted tabs require tmux 3.2 or newer. Codex and Copilot require Linux and [bubblewrap](https://github.com/containers/bubblewrap) to start.

## Start your first session

A workspace is a folder that holds your projects. Each project has its own Git repository. If you have a workspace already, open a terminal there, do the last two commands of step 1 when it has no project yet, and go on with step 2.

STEER-IT brings its tracker with it, which stores goals and tasks. You install nothing else for it. A project on the list of the workspace uses the tracker of the workspace, also from its worktrees, with [one exception](tracker.md#read-and-write-records). See [the tracker](tracker.md).

1. From a folder outside any Git repository or other workspace, make a practice workspace and an empty project. STEER-IT creates a Git repository and a tracker in `mission`. It adds `launch` to the project list and can add a Claude instructions file inside it. See [the files that change](usage.md#set-up-a-workspace).

   ```sh
   steer workspace init mission
   cd mission
   git init launch
   steer workspace add launch
   ```

2. For Claude Code, run `claude` once in `mission` and once in `launch`. Sign in when it asks, answer yes when it asks if you trust the folder, then type `/exit`. Claude Code starts no background session in a folder that you have not trusted. It then says `Workspace not trusted`.
3. In `mission`, run `steer`. When the cockpit asks about activity, press `a` to show more detail or `n` to skip it.
4. Press `s`. In the field `Folder`, select the project. The panel starts with the project that you used last. Then select an installed tool. Use `Tab` to move between fields and the arrow keys to change a choice. Choose a model and reasoning effort or leave both at `default`. You can type a model name. Press `Ctrl+R` to show the role and tracker record.
5. For the first message, try “List the files here without changing anything.” Press `Enter` to start. Press `Alt+H` or `F12` to see the list again.

If the list says `did not start`, press `Enter` to read the reason in the tab and `x` to close it. If the tab is empty or shows only `Pane is dead`, run the same start in a plain terminal to read the reason, for example `steer start try --tool claude` in the folder of the project.

If the cockpit says `no signal`, the tool has not told STEER-IT whether it is busy or waiting. Open the tab to check. If there are no tabs, check `tmux -V` for 3.2 or newer and start with `steer`, not with `steer --plain`.

### Use the same tasks on a second computer

Make an empty private Git repository and run `steer setup FOLDER --share ADDRESS` on each computer. FOLDER is your workspace and ADDRESS is the repository. STEER-IT says what it will send and asks first. Let no agent write tasks while it sends them. Later tasks go there as they are written, with your Git name and your email address. When everyone can read the repository, STEER-IT sends no more tasks there and [tells you](tracker.md#when-the-repository-becomes-public-later). See [one workspace on two computers](tracker.md#use-one-workspace-on-two-computers).

### Choose a model

Claude Code offers common model aliases. Copilot offers `auto`. Codex uses its local list of models and effort levels when available. You can also type a model name for any of the three tools.

Changing the tool clears both choices. Changing the model resets effort. A tool can reject an effort level for a specific model. If that happens, try the default effort.

## Cockpit keys

The table is for the newest state of the repository. The keys with `Alt` and a letter, `Home`, `End`, `PgUp` or `PgDn` are not in version 0.0.29 or older. The key `z` for the usage is not in version 0.0.30 or older: there, it is `u`. Version 0.0.3 has no `F6`: there, `w` selects the first session that needs you, and `1` to `9` also switch tabs.

| Key | What it does |
| --- | --- |
| `↑` `↓` or `k` `j` | Select a session |
| `PgUp` `PgDn` | Go one page up or down |
| `1` to `99` | Type the number of a session to select it. The number stays with the session |
| `Space` | Change between the cards and the board while one of them shows, in a window that has room for them. With the details, the last changes or the ended sessions, and in a smaller window, the same as `l` |
| `l` | Look at the screen of the selected session. Your keys do not go to the session |
| `Tab` | Type into the selected session right here. Works for a session that has a tab |
| `Esc` | Close what is open. With nothing open, go back from the board, the details, the last changes or the ended sessions to the front page. While you type into a session, `Esc` goes to that session: press `Alt+H` or `F12` |
| `Enter` | Show the selected session full screen. A Claude Code background session gets a tab first. A second or held `Enter` does not reach the session. Keys that you press within about 1 second after the tab opens can get lost, also after `F12`: STEER-IT drops them so that they do not reach the session by mistake |
| `Alt+H`, `Alt+Home` or `F12` | From a session you type into, back to the list. Otherwise, switch between the cockpit and the last session shown |
| `Alt+I`, `Alt+End` or `F6` | Go to the session that has waited longest, except the one you look at. It works from the list and from a tab. Pressed again, it goes on to the next one that waits. The key line names it only while another session waits |
| `Alt+K`, `Alt+PgUp` or `F9` | The previous tab. In a Codex tab, `F9` does not mute the voice |
| `Alt+J`, `Alt+PgDn` or `F10` | The next tab. The keys for the tabs do not reach the session |
| `f` `F8` | Answer [the questions and tasks that sessions have for you](#tasks-for-you). On the front page, `[f] answer here` opens the question or the task that the red box shows. Without one there and on the selected session, it opens the list, and the bottom line names `f` with the number of tasks. `F8` works from a tab too, so it does not reach the session: in a Codex tab, it does not turn the voice on or off |
| `Alt+1` to `Alt+4`, `Alt+0` | While [a question stands above a session](#a-question-above-its-session): answer it, or hide it. In the 3 seconds after the question went away, these keys do nothing. At every other time they go to the session. While [the end of the last answer](#a-question-in-the-last-answer) stands there, only `Alt+5` and `Alt+0` belong to STEER-IT |
| `F7` or the wheel | In a tab: show the earlier output. See [Scroll back and copy](#scroll-back-and-copy) |
| `n` | Say that the text beside [`may ask`](usage.md#asks-you-and-may-ask) of the selected session is not a question. It goes away, and an older question of the session shows next. When no question of it shows any more, press it again to bring back each one that you took away |
| `h` | Show or hide idle Codex helpers. A helper that has work or a question stays visible |
| `w` | The same as `F6` in the list |
| `d` | Details of each session, and back. `Esc` also goes back |
| `t` | Open or close the timeline in words: the last changes of all sessions. `Esc` also closes it. In version 0.0.3, `t` gives the mouse back to the terminal |
| `z` | Hide or show the usage of each tool |
| `e` | Show or hide sessions that ended. `Esc` also hides them |
| `s` | Start a session: Claude Code, Codex or Copilot. Or open a [terminal tab](#open-a-terminal-tab) |
| `x` or `Del` | Ask to stop the selected session. Wait for the prompt, then press `y` to confirm or `n` to cancel. For a hosted Codex session, this closes its tab and keeps the conversation unarchived. |
| `b` | Goals and tasks of the workspace; there, `a`, `c` and `x` [add, change and end a goal](goals.md#add-change-or-end-a-goal-in-the-cockpit) |
| `g` | Let the sessions go on that the marked line above the keys names. They hold back messages because one session sent 20. Press it again for the next ones. It also takes the line of a [room](#give-the-orchestrator-room-for-a-day-alone) that ended away |
| `v` | Read the goal that an agent proposes, when the last lines name one. See [goals that an agent proposes](goals.md#goals-that-an-agent-proposes) |
| `r` | Give the selected session [room](#give-the-orchestrator-room-for-a-day-alone) for more messages, or end its room. It asks first |
| `a` | Show or stop showing what each agent is doing. See [Privacy](#privacy) |
| `m` | Give the mouse back to the terminal, to mark text |
| `?` | Show all keys |
| `c` | Load the installed version of STEER-IT, when the last lines name one that is newer than this cockpit. See [change the cockpit to a newer version](usage.md#change-the-cockpit-to-a-newer-version) |
| `q` | Quit the cockpit. The sessions in the tabs keep running, and `steer` brings them back, after `steer update` to a newer version in the cockpit of that version. After a restart of the computer it opens the tabs again: see [tabs after a restart](usage.md#tabs-after-a-restart) |

### The keys for the tabs

Four actions work from each tab, also from the tab of the cockpit. Each has a key for a full keyboard, a key for a small keyboard without `Home`, `End`, `PgUp` and `PgDn`, and its F key:

| Action | Full keyboard | Small keyboard | F key | Name in the settings |
| --- | --- | --- | --- | --- |
| The cockpit, and back | `Alt+Home` | `Alt+H` | `F12` | `cockpit` |
| The previous tab | `Alt+PgUp` | `Alt+K` | `F9` | `previous_tab` |
| The next tab | `Alt+PgDn` | `Alt+J` | `F10` | `next_tab` |
| The session that waits longest | `Alt+End` | `Alt+I` | `F6` | `waiting` |

- `Home`, `End`, `PgUp` and `PgDn` without `Alt` go to the program in the tab, as before.
- A key for the cockpit that you hold down acts once. The keys for the tabs and for the waiting session repeat while you hold them.
- The keys with `Alt` work only in a cockpit with tabs. In `steer --plain`, only `F6` works.
- In a terminal tab with zsh, `Alt+H` no longer opens the help of zsh. Set another key when you use that help.
- A terminal sends a key with `Alt` as `Esc` and the letter. STEER-IT tells the two apart by the time between them. Over a slow connection, such as `ssh`, an `Esc` and an `h`, `i`, `j` or `k` that you press right after it can arrive together. The same can happen for at most 5 seconds after the start, or after a change of the window size or of the colour theme, when your terminal does not answer every question that tmux asks it: two keys less than half a second apart then count as together. STEER-IT then takes them as the key with `Alt` and changes the tab. The text in the input line stays. The program gets neither the `Esc` nor the letter. When this happens to you, turn off the keys with a letter, as shown below.

To change the keys, add a table to `~/.config/steer-it/config.toml`. An action that you leave out keeps its keys:

```toml
[keys]
cockpit = ["Alt+Home", "Alt+Q"]
waiting = ["Alt+End"]
next_tab = []
```

Each action takes a list of up to four keys: `Alt+` and a letter; `Alt+`, `Ctrl+` or `Shift+` and one of `Home`, `End`, `PgUp`, `PgDn`; or one of `F1` to `F5` and `F11`. An empty list turns off the keys of that action. The F key in the table always works. A key that you turn off goes to the program in the tab again. An open cockpit takes the change after a few seconds, and the bottom line and `?` show the new key. When STEER-IT cannot use a key, it says so and the action keeps the keys from the table above.

### Tasks for you

A session can give you a task with [`steer ask`](usage.md#give-the-person-a-task). While one is open, the cockpit shows `FOR YOU` and the number of tasks above the key line. In a window of at least 120 columns and 40 rows, it shows up to 5 of them.

The red box at the top of the front page shows the open question of a session whole: its text, the reason and each option with its number. The note of a task that stays open and its record show there too. `recommended` stands behind the option that the session recommends. When several sessions wait, the box shows the question of the selected session, or else the one that waits longest. When no session waits for you, it shows a task to do with its commands. What has no room is counted, as in `2 more lines`. When a session waits with a prompt of its own tool, that prompt keeps its line in the box.

Two presses answer: `f` opens this question, and its number chooses the option. On the front page, `1` to `9` only select a session. When the box shows no question and no task, `f` opens the task of the selected session.

Press `f`, or `F8` from a tab. Without a question on the front page, the list opens. The list has the open tasks of all sessions, also of sessions that do not run now. An answered task leaves this list at once. Under it, `SENT` holds your 5 newest answers that are not confirmed yet or that are from the last 24 hours. In a window of at least 100 columns, the selected task shows beside the list. When the session closes the task that you look at, no key answers another task until you select one.

| Key | What it does |
| --- | --- |
| `↑` `↓` | In the list, select a task. In an open task, select an option. When the task is longer than the window, scroll |
| `PgUp` `PgDn` `Home` `End` | Scroll the task. `PgUp` and `PgDn` also work while you type an answer |
| `Enter` | Open the selected task. In an open task: send the selected option, say that the work is done, or start to type an answer. In a task that you answered and that is not confirmed yet: go to the tab of the session |
| `1` to `4` or a click on the option | Send this option |
| `c` | Type an answer in your own words, for each kind of task. `Enter` sends it. `Esc` stops, and the text stays there until you send it or the cockpit closes. When the session closes the task first, the page shows your text once more, so that you can copy it |
| `x` | Remove the task without an answer. The session reads that you removed it. |
| `u` | Take your answer back, until STEER-IT writes it into the input line of the session or the session has read it. |
| `Tab` | Go to the session that gave you the task |
| `Esc` | Back to the list, then back to the sessions. `f` closes both |

An open task shows the whole question with all its options. The recommended option is highlighted and selected, so `Enter` sends it. When the session asks for an approval, the task shows each exact command under `You decide on exactly this:`. Each row of text that the session wrote starts with a thin line. In an option, this starts with its second row. So the text of a session cannot look like a command or an option of the page.

An answer counts only when the end of the task was on the screen for half a second, with the cockpit in front of you. When the session changes the task while you read it, the page says so, and the first key that answers does nothing. The page tells you when the window is too narrow for an answer. A second `Enter` counts only after one second, so an `Enter` that you hold down answers nothing. So a key that you meant for something else answers nothing. After you answer, your work with this task is over, of each kind: it leaves `FOR YOU` and its count at once. How the answer gets to the session is the work of STEER-IT. It never asks you to look into a tab, to send something for it or to say that an answer arrived. The task stays under `SENT`, where you can see what was sent and where it is now.

**A task of the kind `do` ends with one press.** `Enter` marks it as done. STEER-IT types nothing into the session. A session with the message hooks of STEER-IT gets a notice when it rests. Any other session sees it when it lists its tasks. Until the session read it, `u` opens the task again. You can also tell the session in its chat that you did it: it can then close the task itself. When you answer such a task in your own words with `c`, or remove it with `x`, this goes to the session as an answer, as described below.

**For a Claude Code session in the background, one press gives your answer to that session, and its work goes on.** Choose the option here. STEER-IT writes the answer into the input line of the session and sends it, and you open nothing. The session gets the text as your own message. When STEER-IT cannot prove that sending is safe, it waits and sends the answer when it can. This also works for a session that started before STEER-IT had message hooks. The message starts with 4 Braille signs that STEER-IT uses to find its own text. Then come your answer, and after it the question, the option and the commands, named as the text of the session. The page says what happens:

| The page says | What it means |
| --- | --- |
| `goes out in 5 s` | You have 5 seconds to take the answer back with `u`. |
| `waits:` and a reason | The session works, its input line holds text, it asks something in its own tab, you look at that tab now, another terminal shows it, its tab is too small for the message, or another running session has the same name. STEER-IT looks again each second and writes the answer when the reason is gone. It never sends or deletes a text of yours in the input line. A background command that still runs does not hold the answer back. `u` still takes the answer back. |
| `goes into the input line of the session now` | STEER-IT writes. |
| `written, and STEER-IT sends it when that is safe`, or `written, not sent yet:` and a reason | The text stands in the input line, and STEER-IT did not press `Enter` yet. You opened that tab while it wrote, a turn began, or something else changed there. STEER-IT sends the answer itself when that ends. From now on, `u` cannot take it back. |
| `sent, the report of the session is not here yet` | STEER-IT pressed `Enter` and waits for the proof. |
| `given to the session at` a time | There is a proof that the session got exactly this answer. |
| `the session works on it since` a time | The session got the answer, and a turn started with it. |
| `the session got it with your own changes at` a time | You changed the text in the input line and sent it. That message of yours counts, and the session hears this when it lists its tasks. |
| `no proof yet that the session got it` | STEER-IT writes nothing a second time. The session also gets the answer when it looks for its answers, and the output says that both are one answer. |
| `The session read your answer at` a time `and did not confirm yet that it has it` | The session printed the answer. It confirms it when it closes the task. |

STEER-IT finds the proof itself, in this order:

1. A hook that Claude Code runs when a message is sent. STEER-IT compares the message with the answer that waits for this session.
2. The conversation file of this session, when you said yes to the second level of the [activity question](#privacy). Only a message of yours after the answer counts, with the 4 signs of exactly this answer. A tool result, a text of the session or a message of another session does not count.
3. The session itself. With `steer ask --close NUMBER --note TEXT` it says that it has the answer. It gives no answer with it.

STEER-IT keeps the result and the time, never the text of the message. What it sees on the screen alone never counts as a proof.

So that no answer gets lost in silence, the cockpit shows `answer not confirmed yet` beside a session until there is a proof, where the row has room for it. [`steer needs --json`](usage.md#asks-you-and-may-ask) names each such answer too. You do not need to act on it.

A task comes back to you only as a new question, with the reason in plain words. This happens when the session ended without a proof that it got your answer and did not come back within 10 minutes, or when the session changed the question. Your own words then stand there as a draft. After a change of the question, this is also so when the session had your words already, for 30 days after your answer. When STEER-IT had already written the answer, the task says that the session can have acted on it. STEER-IT sees such an end while a cockpit runs. When the session ended, an answer that it printed does not come back, and neither does one that you gave after the session ended.

STEER-IT presses `Enter` at most once for each answer, and the text that it writes has no line end and no control sign. Directly before that `Enter`, all of this must be true: the session rests, the whole answer and nothing else stands in the input line under the name of this session, the tab is not in your sight, and nobody opened it or moved the keys into it in the last 5 seconds. A tab that shows beside the list is also in your sight. STEER-IT also looks for another terminal that shows the session. While one shows it, STEER-IT does not press `Enter`. It does not see a terminal that opens and closes between two of its looks. When one of them is not true, STEER-IT presses nothing and looks again later. It can also not see keys that you typed while a session hangs and does not draw them: when such a session hangs for longer than these 5 seconds, they can be sent with the answer. It writes only into a tab that runs `claude attach` with the job id of that session, or into its own tab of that session when you opened `claude agents` there and it shows the session again. It opens this tab when there is none, and the tab does not come to the front by itself. Before each piece of the text, it checks that the tab still shows this session and that only its own text stands in the input line. When the tab shows another session, it writes nothing more, and the answer goes the way of the other sessions.

While STEER-IT can still send the text itself, no notice and no `steer ask --wait` gives the same answer to the session. Claude Code 2.1.358 gives a permission prompt no keys while text stands in the input line. When the cockpit closes before the answer arrived, the next cockpit goes on with it: it sends a whole text that stands in the input line, and gives any other answer the way of the other sessions. An answer that is not written yet also goes that way when STEER-IT cannot write it for 1 minute and only you could change the reason, for example another terminal that shows the session or a second session with the same name. An answer, or a part of one, can stay in the input line when something stops STEER-IT. STEER-IT does not delete it. While only such a text stands there, the notice of an answer still reaches the session, and the next answer goes the way of the other sessions after 1 minute. When you add or change a word, the line counts as yours, and both wait until it is empty. The whole message must fit in the rows that the input line of the session shows, which follow the height of the tab: 7 rows in a tab of 24 lines, 15 in one of 40. A longer message, or one in a narrow window, goes the way of the other sessions, and the page says so.

Only a key or a click in a cockpit that a person started makes STEER-IT write such a text. No command, message or file of an agent does. STEER-IT cannot keep out another program that runs under your user name: such a program can send keys to each terminal of yours, also without STEER-IT.

Before and after your answer, the page says how this session hears it. For a session that does not get your answer as a message, the rest of this section holds. A session without the message hooks of STEER-IT gets no notice, and neither does Codex or Copilot: see [how the answer arrives](usage.md#give-the-person-a-task). Such a session gets your answer when it looks for it.

`Enter` on that page goes to the tab of the session. When STEER-IT cannot prove which tab belongs to the session, or two running sessions have the same name, it says so and opens nothing.

### A question above its session

When you go to the tab of a session that has an open question for you, the question stands above the session: its text, the reason, the options and the mark `recommended`. The recommended option is green, and no option is chosen before you answer. This happens each time you open that tab, until the question has an answer. Every other key still goes to the session, so you can type there as before, also at the moment when the question comes or goes. A task of the kind do does not show there.

| Key | What it does |
| --- | --- |
| `Alt+1` to `Alt+4` or a click on the option | Send this option. The question goes away or the next one takes its place, and nothing is typed into the session. A key that you hold or press again and again sends one answer only: when another question comes, the next answer counts only when you pressed none of these keys for about 2 seconds, and the page says so. For up to 2 seconds after the question went away, a click into the session is not taken. The question must stand on the screen for half a second first, also when you come back to it |
| `F8` | Open the question on the page of the tasks, to answer in your own words. In the minute after an answer, it opens that answer when no other question stands there. Else press `Esc` for the list and open the answer there. `u` takes it back until the session read it. The page also says how the session hears it. While a form that you did not finish is open in the cockpit, `F8` opens nothing, and the last row says that you close the form first |
| `Alt+0` | Show the session in the whole window until you change the tab |
| The wheel on the question | Scroll a question that is longer than its place |
| `Alt+H` or `F12` | Go to the list of the sessions |

The session keeps at least 8 rows. In a window that is too low for that and the question, the session shows alone, and the question waits in the list. When a session has more than one open question, they come one after the other.

### A question in the last answer

A session can also ask only in the text of its answer. STEER-IT then guesses that it asks: the cockpit shows `may ask`. When you go to the tab of such a session, the end of that answer stands above the session: the whole question in white behind a thick edge, and in grey the paragraphs before it that say what it is about. Passwords and tokens are masked.

Type your answer into the session right below, as always. STEER-IT types nothing there, and it offers no options: a list in the text is only text. The keyboard stays in the session, and `Alt+1` to `Alt+4` go to its tool. When the answer ended with several numbered questions, each stands there with its number. Older questions that you did not answer stand before the newest one, after the words `Asked before:`. An older question goes away when a later answer asks it again in the same words, with the same text behind the question mark; otherwise both stay.

| Key | What it does |
| --- | --- |
| `Alt+5` or a click on its name in the last row | Say that this is not a question. It goes away here and on the front page, and the next open question of the session takes its place. When no question of it shows any more, `n` on the front page brings back each one that you took away |
| `Alt+0` | Hide the text until the next answer of this session, or until you press `Enter` on its page in the cockpit |
| The wheel on the text | Show the rest of the text: what the answer said before, and what stands below the question |

The text goes away when you type a message into the session. It stays while the session works on for another reason, such as a schedule or a message of another session, and the first row then says `and works on`. While the session asks for a permission, has a question of `steer ask` or has not read your last answer yet, that comes first, and the text stands there again after it. In a Codex or Copilot session, the text goes away with the next turn. The text takes at most half of the window, and more only for a long question. The session keeps at least 8 rows. When a question is longer than its place, you see its end, `…` marks the cut, and the last row names the wheel for the rest. In a very low window, the session shows alone.

In the cockpit, the page of the selected session (`d`) shows the same text. When it does not fit there, `[Enter] read it all` opens the session with the text above it. `Tab` puts the keyboard into the session below the list, and `Enter` opens its tab.

For a Claude Code session this needs your yes to the second level of [the activity question](#privacy). For Codex and Copilot, your yes to their activity is enough. Without it, you see the one line as before.

### Open a terminal tab

1. Press `s` and select the folder.
2. In the field `Tool`, select `terminal` with `←` and `→`. It is the last choice. Change the name if you like.
3. Press `Enter`. Your shell opens in that folder, in a tab of its own.

To close the tab, type `exit`. After a restart of the computer, the tab opens again in the same folder, not in the folder that you changed to with `cd`. The programs that ran in it and their output are gone. A session that you start by hand in this tab does not go on after a restart: start it with `s` instead. A terminal tab is not a session, so it is not in the list. `Alt+K`, `Alt+J`, `F9`, `F10` or a click on its tab shows it. `steer` typed in it shows the cockpit, also inside a tmux that you open there. Do not type `steer` in a popup of that tmux, in a screen or over ssh to the same computer: STEER-IT can then open inside itself. No tab is lost. Press `Alt+H` or `F12` and then `q` to end it. `steer --plain` has no tabs, so it opens no terminal.

### Scroll back and copy

Claude Code, Codex and Copilot fill the whole screen and show their earlier output themselves: use the wheel or their own keys. In every other tab:

1. Turn the wheel up, or press `F7`. The tab shows its earlier output, up to 10,000 lines. The program keeps running. When a tab has no earlier output, `F7` says so.
2. Move with the wheel, `↑` `↓`, `PgUp` `PgDn`, `Home` and `End`.
3. To copy, go to the first letter with the arrows, press `Space`, go to the last letter and press `Enter`. With the mouse: hold `Shift` and drag, then use the copy key of your terminal. Most terminals can do that, and it marks only what the window shows. A drag without `Shift` does not mark text here yet; that comes in a later version.
4. Press `Esc` to go back to the program. The wheel also goes back when you reach the newest line and nothing is marked.

The text goes to the clipboard of your terminal, if your terminal lets programs write to it. STEER-IT says that it sent the text; it cannot see if the terminal took it. When nothing arrives there, look in the settings of your terminal for the clipboard or for OSC 52.

To copy inside Claude Code, Codex or Copilot, hold `Shift` while you drag. Then most terminals mark the text themselves, and you copy it with the copy key of your terminal. Without `Shift`, the tool can say "copied" although the text did not reach your clipboard: STEER-IT does not let a program in a tab write there.

### When a program takes too much memory

Linux ends a program that takes more memory than there is. STEER-IT starts each tab and each background session of Claude Code in a part of its own (a systemd scope), so that only this program ends. The other sessions, the cockpit and the other tabs go on. `steer doctor` says if this works on your computer.

This needs bash and systemd 254 or later with a user session. Without them, everything starts as in older versions, and one program can take other sessions with it.

On many computers, systemd ends these parts when you log out, for example at the end of an SSH connection. STEER-IT uses them only where a logout takes nothing with it that would stay without them. If `steer doctor` says that lingering is not on, the command `loginctl enable-linger` lets your programs run on after a logout, and then STEER-IT uses the parts too, a minute later at most. A restart of the systemd user manager (`systemctl restart user@UID`) still ends all these parts with their sessions. The conversations stay saved.

`steer doctor` answers for the terminal where you type it. Inside a tab of STEER-IT the answer can be another one.

STEER-IT cannot protect these:

- Background sessions of Claude Code, when their background process was started outside STEER-IT or by an older version of it. All background sessions share that process, and it stays where it started. It gets the protection the next time STEER-IT starts it. When Linux ends the shared process itself, all background sessions end.
- A session that you start with `steer start` in your own terminal, outside the cockpit. It stays in the part of that terminal.
- A tab that was already open when you updated STEER-IT, until you open it again.
- Programs that each take little memory, but too much together. Linux then chooses which one ends.

## Coordinate work across projects

Suppose a checkout sometimes charges twice. The goal is to make the same test pass in the shop and in the payments service.

- The **Orchestrator** gives each project a task and keeps the decisions in the tracker.
- A **worker** changes one project and reports which test ran and what happened.
- The **Overseer** checks the evidence and looks for repeated failures. It does not grant permission.
- **You** decide what the agents may do.

Press `b` to see goals and tasks. Run `steer status` for session state. To prepare a handover, run `steer brief RECORD` with the tracker ID in place of `RECORD`.

STEER-IT brings the Orchestrator, the Overseer and the worker. In the workspace folder, start the first two:

```sh
steer start Orchestrator --role orchestrator
steer start Overseer --role overseer
```

[Roles](roles.md) says how to start a worker and how to choose the tool, the model and your own text. See [what works across tools today](design/metaharness.md) for the limits of automatic delivery.

When you leave sessions alone for long, look at the cockpit from time to time. After 20 messages from one sender without a word of yours in the receiving session, the next ones wait. No message is lost. A marked line above the keys names the sessions. Press `g` to let the named ones go on. Then the next ones show, if there are more. Or write in the receiving session. [Messages between sessions](usage.md#send-messages-between-sessions) says why.

### Give the Orchestrator room for a day alone

An Orchestrator that leads workers for hours needs more than 20 messages from one sender. You can give it room before you leave.

First prepare the sessions. A session gets messages by itself only when it is in the list of sessions of STEER-IT and open in a tab of STEER-IT, with nothing typed in it. A Herdr tab does not count. Without such a tab, messages wait until the session runs `steer mail read`. Close each `claude agents` view, also in other terminals: messages can wait while one is open, and STEER-IT cannot read text that you typed there.

- **The Orchestrator:** start it new with `steer start Orchestrator --role orchestrator`. This begins a new conversation. When one runs already, end it first: run `steer stop Orchestrator`, or type `/exit` when it runs in a window of its own. An Orchestrator that `steer move` made, or that a version before 0.0.22 started, is not in the list. Select the new one in the cockpit, press `Enter` and leave the tab open. `Alt+H` or `F12` brings you back to the list.
- **Each Claude Code worker:** start it with `steer start NAME --role worker`, or press `s` in the cockpit and give it a name. Then it is in the list. Select it in the cockpit, press `Enter` and leave the tab open.
- **A Claude Code worker that is not in the list,** because a version before 0.0.24 started it, or because you started it without `--role`: give it a first message and let it rest. Run `steer move NAME --role worker` in a terminal: it refuses and prints a command. Run that command in an empty shell tab of STEER-IT. It opens the conversation without the other options of its start. Then run `steer move NAME --role worker` again in another terminal, read what can get lost and answer `y`. Leave that tab open.
- **A Claude Code worker that the Orchestrator starts while you are away** can write to it with `steer mail`. A message to this worker is stored and does not start its work, because the worker is open in no tab: it reads the message when it runs `steer mail read`. So for a whole day alone, start the workers before you leave, and leave each one open in a tab as above.

Then give the room:

1. Select the Orchestrator in the cockpit and press `r`.
2. Read the question above the keys. `r` changes the size: 8 hours and 200 messages, 4 hours and 100, or 12 hours and 400.
3. Press `y`. A line above the keys shows until when the room lasts and how many of its messages are used.

`steer mail room Orchestrator --hours 8 --messages 200` in a terminal does the same, and `--end` ends the room. Only you can give or end it. A coding agent is refused.

- The messages from and to that session use the room. Only one session has room at a time. Messages between two other sessions keep the limit of 20.
- A full day alone brings at most the messages of the room, 200 or the number that you chose, 400 at most, plus 20 from each sender to each receiver. Each message can start a turn, and a turn uses your plan.
- When 98% of the 5-hour window of Claude Code is used, the room rests until the next window, and the line says so. The normal limit still brings messages. When STEER-IT finds no new reading, the line says "usage unknown" and the room works up to its number of messages.
- When the room ends, the limit of 20 holds again. One line says so, and `g` takes it away and lets the sessions go on that it names.

## Privacy

STEER-IT sends nothing over the internet. It has no telemetry and no server on the internet. What it reads and writes stays in files on your computer.

- The only network listener is the passkey page. It listens on 127.0.0.1, so only programs on your computer can reach it.
- STEER-IT never reads a password, a token or a login file of an agent.
- STEER-IT opens the session files of an agent only after you say yes. These files hold the conversation. The cockpit asks you one time: "Show what each agent is doing?" Press `a` for yes or `n` for no. No other key turns the reading on.
- There are two levels, and a yes to this question allows both. The first level shows what each agent does. The second level also shows the last answer, the last calls and the command or question that waits for you, for Claude Code sessions only. For Codex and Copilot, the first level also shows the end of an answer that asks you something. STEER-IT hides the passwords and tokens that it recognizes and saves none of these texts.
- The prompt log is apart from these levels. When you use `steer hook` or the gate, it keeps the command of each permission request, with recognized passwords and tokens hidden, whatever you answer. It is in the runtime folder of your login, and `steer prompts --json` shows it.
- STEER-IT keeps your answer as `read_sessions` for the first level and `read_answers` for the second level in `~/.config/steer-it/config.toml`. It does not ask again.
- When you said yes in a version that had only the first level, the cockpit asks one time about the second level: "Show more of each Claude Code session?" Until you answer, STEER-IT reads only the first level.
- To choose a level, run `steer activity on` for the first level or `steer activity all` for both. To stop all of these reads, run `steer activity off`. In the cockpit, `a` turns the reading off and on again at the level that you chose.
- To change your answer, run one of these commands, or press `a` in the cockpit. An agent can turn it off, but only a person in a terminal can turn it on. In a cockpit that an agent session started, `a` only turns it off. After "off", STEER-IT stops the reads at its next refresh.
- If STEER-IT cannot save an off in `config.toml`, it writes the file `~/.local/state/steer-it/read-sessions-off`, and every STEER-IT process stops the reads. `steer activity on` removes that file. If STEER-IT cannot write that file either, it says that the reads could not be stopped.
- The cockpit keeps the number of each session, the names of Claude Code sessions, the titles of their tasks and the color of each project in three files in `~/.local/state/steer-it`: `cockpit-numbers.json`, `cockpit-titles.json` and `cockpit-colours.json`. It never saves the name of a Codex or Copilot session, because that name can repeat your first message.
- When you take a question away as not a question, or a session takes its questions back, STEER-IT keeps that in `settled-questions.json` in the same folder. The file holds only digests and times, no text and no name.
- Without a terminal, STEER-IT does not ask. Until you have answered, it opens no session file.
- Some text of an agent reaches STEER-IT without a session file. The table below names it: the reason that Claude Code gives for a wait, the tool input of a permission request, and the visible screen of a Herdr pane, for `steer send --deliver` and for the session that you select in a cockpit with tabs, the title and screen of a hosted Codex or Copilot tab, to see if it asks you something and to show you its words, and the screens of the tabs of STEER-IT, to find a Claude Code session and its input line.

### Without your yes

The cockpit still shows each session and whether it runs. It shows less:

- Idle Claude Code sessions show no last line. A working Claude Code session shows "busy", with no tool name.
- Codex and Copilot sessions show their id instead of their name. In a tab of the cockpit, STEER-IT sees when they wait for you at a question or a permission prompt, and the front page shows its words. Outside Herdr, it cannot tell whether they work or are idle, and outside these tabs it does not see that they wait.
- A Codex helper thread (a subagent) shows as its own session.
- `steer attach`, `steer stop` and `steer up` find a Copilot session by its id, or by the name of a session that STEER-IT started. When another Copilot session could have the same name, `steer up` does not start it, and it names the two ways out.
- The usage area shows no Codex or Copilot numbers.
- `steer start --role worker` does not see a Codex or Copilot worker that you started outside STEER-IT and named by its role. It still sees a worker that STEER-IT started.

### What STEER-IT reads

These reads happen with or without your yes:

| File or command | What STEER-IT takes from it |
| --- | --- |
| `claude agents --json`, a command of Claude Code | the name, process id, session id, state, the reason it waits, and the folder of each session |
| `~/.claude/sessions/PID.json` | the session id, the time of the last state change and the agent type |
| `~/.codex/thread-writer-locks/` and `/proc` | which Codex sessions run, their process id and folder; from the environment of a Codex process, only the variable `HERDR_TAB_ID` |
| `/proc` of a Claude Code process in a tab or a window | its program, start options, terminal, start time and state, the namespaces that it runs in, and for `steer health` its memory and processor time |
| `/proc` of the Claude Code process of a listed session | from its environment, `HOME`, `XDG_STATE_HOME` and `STEER_IT_BESIDE`, to see if it uses the same state folder of STEER-IT, and `XDG_RUNTIME_DIR`, for the cockpit |
| `/proc` of the parents of a command that depends on who asks, such as `steer restart`, and of a process that asks the cockpit for an action, with its parents | their program, command line, parent process, start time and input terminal, to see if a person or a coding agent asks. Only when the cockpit is asked, also the names of their environment variables, not the values |
| `ss`, a command of Linux, and `/proc` of the background service of Claude Code | at `steer restart` and at `steer move NAME --role ROLE`: which service a tab or a window with Claude Code is connected to, the service's view of the file system, and the folder of the file `daemon.log` that it holds open. From `daemon.lock` in that folder, only the process number. In that folder and in yours, STEER-IT looks if `jobs`, `sessions` and `projects` are the same folder, and by the names in `jobs` and `projects` if that folder holds the session. It opens no file in them for this check |
| `settings.json` in your Claude Code settings folder, and `settings.json` and `settings.local.json` in `.claude` of the session's folder | the permission mode (`permissions.defaultMode`) and the autocompact size (`autoCompactWindow`) that a session starts with, for `steer restart` and `steer move`. `steer health`, `steer status`, `steer brief` and the hook of STEER-IT in Claude Code read that size too |
| `~/.codex/models_cache.json` | the available model names and reasoning effort levels for the Codex start dialog |
| `~/.copilot/session-state/*/inuse.*.lock` and `/proc` | which Copilot sessions run, their process id and folder |
| `~/.codex/sessions/` and `~/.copilot/session-state/*/` | the names of the files and folders, to find a session by its id, and the time of the last change of a file, for the list in a tab with more than one conversation. STEER-IT opens no file in them |
| the tracker of your workspace and of its projects | the tasks and their comments: titles, descriptions, states, priorities, dates, which task is below which, who took a task, orders, decisions, and the goals with their changes |
| the file that you give to `steer goal start` | the goals in it, to show them to you before the question |
| the Git data of the workspace and its projects, and the files at the workspace folder | at the start of a Codex or Copilot session, to decide what it may see |
| the last commit, the authors and the commit ids of the project, the name and the mail address in your Git settings, the name of your user and of this computer | at `steer memory add`, `check`, `release`, `ask` and `about`, to tell private words from words of the project. These names are only compared, and STEER-IT saves none of them. `steer memory ask --file` shows the writer of each commit to you and to Claude Code, and not to [Codex and Copilot](usage.md#ask). A name of an author that is also a word in the files of the project counts only with a capital letter, but in the answers for Codex and Copilot it counts in small letters too |
| `basicly.local.toml` in the project and the workspace | the words that you denied, at the same commands |
| the files that Git tracks in the project, and with `--all-projects` or in the folder of a workspace in each of its projects | at `steer memory ask` and `steer memory about`, for the [index of the code](usage.md#ask-for-code): the lines that pass the check. It opens no `.env` file, no file of a private folder and no link |
| the commits of the project: ids, dates, subjects and the names of the changed files | at `steer memory about`, to [show the commits and tasks of a thing](usage.md#see-what-belongs-to-one-thing). STEER-IT saves none of them |
| your Git settings with the files that they include, and the settings of uv, Go and Cargo | at the start of a Codex or Copilot session, to make a [cleaned copy](session-view.md#your-home-folder) for it without passwords and tokens |
| a certificate file that a variable such as `SSL_CERT_FILE` or your Git settings name | at the start of such a session, a copy for it, when the file holds no key |
| the event that the Claude Code hook receives | the session id, folder and title; for a permission request, the tool and its input |
| the event that the message hooks of a Claude Code session that STEER-IT started receive | the session id; the text of each prompt, only to see if it is a message that STEER-IT brought, a text of another program or your own; the text of each prompt that the session schedules, to know it again; and if the command `echo STEER-IT receipt` ran or opened a permission dialog. STEER-IT saves no word of a prompt, only a hash of each of the last 50 scheduled ones |
| `~/.claude/projects/*/SESSION-ID.jsonl`, the conversation file of a Claude Code session, only while your answer to this session is written and not confirmed, and only after your yes to the second level of the activity question | the newest messages, to find the 4 signs of that answer in a message of yours. STEER-IT saves only the result and the time |
| the tabs of STEER-IT, while a message waits for a Claude Code session, and before STEER-IT restarts or moves one | the visible screen, to find the session and to see if its input line is empty |
| the Claude Code settings files | the hook commands and `disableAllHooks`, only for `steer doctor` |
| `~/.local/state/basicly/usage-snapshots/` | the Claude Code usage percent and reset time that the basicly status line writes |
| the Herdr pane of a Claude Code session | the visible screen, for `steer send --deliver`, to check that the input box is empty |
| the title and the screen of each Codex and Copilot tab of the cockpit | whether a question or a permission prompt is open, at each reading of the list, and then its words and its options, for the front page. They stay in memory. STEER-IT saves none of it and gives none of it to an agent |
| the title, the screen and the place of the cursor in a Codex or Copilot tab, when an agent runs `steer stop` for it | if a question is open and if the input line is empty. STEER-IT saves none of it and gives none of it to the agent |
| the screen of a tab with a Claude Code session, while Claude Code says that the session waits and not for what | the words and the options of the question, for the front page, in the same way |

These reads happen only after your yes:

| File | What STEER-IT takes from it |
| --- | --- |
| `~/.claude/projects/*/SESSION.jsonl`, the Claude Code conversation | the last line of the last answer, and the tool in use with its short description or file name |
| the same file, only after your yes to the second level | while a session waits for you: the whole command, file path or address of the open call, or the text of the question. With one to three running sessions: also the last lines of the last answer, and the last calls, each with its short description or file name, its time and how long it took. For each session: each question at the end of an answer that you did not reply to yet, read back to your last message and at most 64 MB, with the text of that answer before it and the choices below it, 4,000 characters at most and only in memory, and who started each turn, to know when you replied. For a question that a session saved with `steer state set`, also of a session that ended: if you typed a message after it. To recognize a prompt that STEER-IT typed itself, it compares the words of the prompt with its own texts and keeps nothing of them. Passwords and tokens are masked. Only the cockpit shows these texts, not the page or a log. `steer needs` shows the questions, without the text around them |
| the conversation file that the Claude Code hook names | the session title |
| `~/.codex/sessions/**/rollout-*.jsonl`, the Codex conversation | the folder, who started the conversation, the last line of the last answer, the start and end times, and the usage limits. While the session is idle and that answer ends with a question: the text of the answer up to that question, 4,000 characters at most, only in memory. Passwords and tokens are masked. Only [the block above the session](#a-question-in-the-last-answer) and the page of the session in the cockpit show it, not `steer needs`, the page or a log |
| `~/.codex/session_index.jsonl` | the session name |
| `~/.copilot/session-state/*/events.jsonl`, the Copilot conversation | the state, the last line of the last answer, and the credits used. While the session is idle and that answer ends with a question: the text of the answer up to that question, 4,000 characters at most, only in memory. Passwords and tokens are masked. Only [the block above the session](#a-question-in-the-last-answer) and the page of the session in the cockpit show it, not `steer needs`, the page or a log |
| the Herdr pane of the Claude Code session that you select in a cockpit with tabs | the visible screen, about once a second while the cockpit shows it. STEER-IT reads no other tab for this, sends no key to it, hides text that looks like a secret and saves none of it |
| `~/.copilot/session-state/*/workspace.yaml` | the session name and folder, for the cockpit and for `steer start`, `attach`, `stop` and `up` with Copilot |

### What STEER-IT writes

| Folder | What it holds |
| --- | --- |
| `~/.config/steer-it/` | `config.toml` with your answer, the page port and [your own keys](#the-keys-for-the-tabs), and your registered passkeys |
| `~/.local/state/steer-it/` | each `yes` to a goal until the task store has it; the goals that agents propose, and which of them you refused; the sessions that STEER-IT saw, with name, folder, process id, state times and the path of the Claude conversation file; the history of the live view; the notes that sessions share; the memory of each project, in `memory`, with an index of the lines of its code in `code.sqlite` and the empty file `code.lock`, and the notes that wait for you, in `memory-waiting`; usage stops; the gate log; the tracker folders; the messages between sessions with their text, in `mail`; for each Claude Code session with the message hooks, and for each of its conversations, its session id, the names of the senders, the ids of messages, times, counts and the hashes of scheduled prompts; the place of the cockpit; for each workspace the project that you used last in the New session panel; the build caches of Codex and Copilot sessions and the cleaned copies of your settings for them |
| `~/.local/state/basicly-briefs/` | the briefs of sessions that STEER-IT started |
| `$XDG_RUNTIME_DIR/steer-it/` and `$XDG_RUNTIME_DIR/steer-it-verifier/` | open permission requests with the tool input, the server socket and the socket of the cockpit. These folders are in memory, and they are gone after you log out |

When you set `XDG_CONFIG_HOME` or `XDG_STATE_HOME`, the first three folders move there. When a session starts from the cockpit, STEER-IT writes its first prompt to a temporary file and deletes the file after the start. A workspace that you set up with `steer workspace init` holds its files in the workspace folder, as part of your project.

### Programs that can go online

STEER-IT itself makes no network call. Some programs that it starts can:

- The agents that you start through STEER-IT talk to their own services, as they do without STEER-IT.
- `steer update` runs `uv tool install`, which downloads the version that you name.
- `steer up` runs `codex login status` to check that Codex is ready.
- `steer decide` runs `gh pr view` and `git ls-remote` to check a merge or a push.
- `steer goal set` runs the confirmation program of your workspace when you name one.
- `steer clean` runs `git fetch` and `git ls-remote` for each repository to read the branches and pull requests of origin, and `gh pr view` for a pull request whose last commit is the last commit of a local branch that is not merged. With `--dry-run` it does not run `git fetch`.

### Remove all STEER-IT data

1. Run `steer activity off`.
2. If you added the STEER-IT hooks to Claude Code, remove them from `~/.claude/settings.json`.
3. Delete the folders:

   ```sh
   rm -r ~/.config/steer-it ~/.local/state/steer-it ~/.local/state/basicly-briefs "$XDG_RUNTIME_DIR/steer-it" "$XDG_RUNTIME_DIR/steer-it-verifier"
   ```

4. Remove the program: `uv tool uninstall steer-it`. If you used `steer update`, also delete the versions: `rm -r ~/.local/share/steer-it`.

## Use STEER-IT and build it at the same time

Keep the released STEER-IT for your work, and open the build that you change as a second one beside it:

1. Make a workspace for tests with `steer workspace init FOLDER`, and put a clone of a project in it. The second one refuses the workspace that your released one uses.
2. In that folder, run `uv run --project CLONE steer beside trial`. `CLONE` is your clone of STEER-IT, and `trial` is a name that you choose.
3. Look at the first line. `TEST  trial` with the version and the build stands on each of its tabs. Your released one shows no such line.
4. To try a newer build, end the second one and open it again with the same name. It goes on with its own state.
5. Run `steer beside trial --end` from the same clone. It ends the sessions that the second one started and names the folders that stay.

Both still share the computer, your usage limits and your settings of the coding tools. See [a second STEER-IT](usage.md#open-a-second-steer-it).

## The six groups of `steer needs`

`steer needs` shows six groups. Each group shows the newest session first.

| Group | Sessions in it |
| --- | --- |
| ASKS YOU | Running sessions with an open prompt, and the kind of prompt, or with an open question of `steer ask` |
| MAY ASK | Sessions with a question at the end of an answer that you did not answer yet, also while they work on. One line for each question. This is a guess: see [Asks you and may ask](usage.md#asks-you-and-may-ask) |
| WORKS, OR WAITS FOR YOU | Running Codex and Copilot sessions in the middle of a turn. Their files do not always show that they wait |
| WORKS | Running Codex and Copilot sessions that work, when the Herdr terminal reports it |
| IDLE | The other running sessions that ended their turn. After your yes (see [Privacy](#privacy)), with the last line of their last message |
| NO LONGER RUNS | Claude Code background sessions whose process ended while they waited for you, or while they held a task that they saved with `steer state set` |

`steer needs --json` prints the same list as one JSON object for another program. The field `asks` of each session is `asks you`, `may ask` or `null`. The field `may_ask` is the list of the questions in the text of its answers, or `null`. The field `answers_not_confirmed` is the list of your answers that this session did not confirm yet, or `null`: see [`steer needs --json`](usage.md#asks-you-and-may-ask).

## `steer`

`steer` alone opens the cockpit, with a tab for each session. It uses the workspace that you run it in. In a folder outside every workspace it uses the last one, because STEER-IT saves it. When a cockpit already runs, `steer` opens that one: a cockpit without a workspace takes yours at once and keeps its tabs. When it shows another workspace, `steer` names both. To change, open the cockpit, press `q` in it and run `steer` again; the sessions keep running. It also starts the STEER-IT server when none runs, and says so on the screen. Without a terminal it says so, names `steer needs` and ends with exit code 2.

```sh
steer
```

## `steer watch`

`steer watch` shows the sessions in the whole terminal and keeps them current. The sessions that wait for you stand first, the longest wait at the top. Press an arrow key to select a session and Enter to open it. With the mouse, click a session to select it and click it twice to open it. Each session has a number: type it to select the session. A timeline shows when each one worked. The last line names the keys that work now, and `?` shows all of them. It needs a terminal. See [the cockpit](usage.md#the-cockpit).

```sh
steer watch
```

## The Claude Code hook

`steer hook` is a PermissionRequest hook for Claude Code. With the hook, `steer needs` also shows what a Claude Code session asks permission for. The hook records the tool name and at most 200 characters of the request. It never allows or denies anything. It works on Linux only.

Add it to your Claude Code settings. Set `"async": true`, so that the prompt does not wait for the hook:

```json
{
  "hooks": {
    "PermissionRequest": [
      {
        "hooks": [
          { "type": "command", "command": "steer hook", "async": true }
        ]
      }
    ]
  }
}
```
