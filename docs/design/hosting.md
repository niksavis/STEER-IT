# Hosting every session in a hidden tmux engine

Record: steerly-ugvocr.46806, goal steerly-ugvocr. Status: design, no code. Date: 2026-12-18.

STEER-IT runs its own hidden tmux server and shows every agent session in it. The person runs `steer-it`, sees the cockpit full screen, and moves between the cockpit and the sessions with F12, F9, F10, F8 and F6, or a click on a tab. The person's own tmux server and tmux config stay untouched. tmux sits behind one small Python interface, so another engine, such as an emulator of STEER-IT's own, can replace it later.

Limits first:

- Any program that runs as the person's user can still find the engine socket on purpose. It can then read or type into every hosted window. STEER-IT closes the easy path. It does not close every path.
- bubblewrap hides the engine socket from Codex and Copilot. The wall hides the folders of STEER-IT, `cc-socks`, `bus` and `systemd` in the runtime folder (`other_data` in `src/steer_it/wall.py`) and the Herdr folders (`herdr.folders()`, passed in by `src/steer_it/codex.py` and `src/steer_it/copilot.py`). `tests/test_wall.py` proves it with a socket in each folder.
- tmux 3.6a has no kitty keyboard protocol (`input.c:333-343`). The principal accepted this.
- A kill of the tmux server ends every hosted process. STEER-IT opens each tab again with its conversation, and it cannot save a turn in progress.

## What the person sees

1. `steer-it` opens the cockpit full screen.
2. Enter shows the selected session full screen.
3. F12 in any session shows the cockpit. F12 in the cockpit returns to the last session.
4. A tab bar on the bottom line shows the cockpit as the first tab, named STEER-IT, and every hosted session as a tab with its number and name. The shown tab is inverted and bold. The tab of a session that waits for the person is red, unless it is the shown tab.
5. F10 shows the next tab and F9 the previous one. Both wrap around. A click on a tab shows that tab. The mouse wheel reaches a program that asked for the mouse. In every other tab, the wheel and F7 show the earlier output, and text that the person marks there goes to the clipboard of the terminal.
6. F6 goes to the session that has waited longest for the person, from the cockpit and from every tab. Digits in the cockpit open nothing.
7. `s` in the cockpit starts a new session inside STEER-IT. No new terminal window or tab opens.
8. Sessions that run outside STEER-IT, in Herdr or in a plain terminal, still show in the cockpit, as they do today.

The scratch prototype proved three of these: F12 both ways, a bar that changes from outside, and a red window for a waiting session.

## Sources

- The tmux 3.6 manual on the build machine (`man tmux`, Ubuntu package 3.6a).
- The tmux source at tag 3.6a, github.com/tmux/tmux. File and line numbers below refer to that tag. `CHANGES` at that tag gives the version that added each feature.
- Claude Code 2.1.352 key binding docs, Codex 0.179.0 source (`keymap.rs`), and Copilot CLI 1.0.128 docs, for the key choice.
- The scratch prototype, run on 2026-12-18 with tmux 3.6. "Measured" in this note means measured there.

## The engine

- A private server: `tmux -S <XDG_RUNTIME_DIR>/steer-it/<folder>/engine`. The folder has mode 0700. STEER-IT never uses `-L` or the default socket, so it never talks to the person's server.
- `-f` with STEER-IT's own config file. `-f` replaces the system config and `~/.tmux.conf` (`tmux.c:399-408`).
- STEER-IT unsets `TMUX` for every tmux call it makes, so that no call depends on the pane that it runs in.
- The cockpit is the first window. STEER-IT tracks it by its window id, which it stores in the server option `@cockpit` (`set -g @cockpit @1`).
- The cockpit window gets `set -w -t @1 remain-on-exit on`, so it never closes. Any end of the cockpit program, also an exit with 0, leaves a dead pane with the same id (measured on tmux 3.6). Without that setting, an exit with 0 removes the window. The next `new-window -d` then takes index 0, F12 prints "Can't find window: @1", and when the cockpit was the only window the server ends (measured).
- In host mode, `q` in the cockpit detaches the client (`detach-client -s steer-it`) instead of ending the cockpit. The cockpit and every session keep running, and `steer` attaches again.
- When the cockpit program ends, for example by a crash, the engine detaches the client, and `steer` says that the cockpit stopped and shows its last output. The next `steer` starts it again in the same pane with `respawn-pane -k -t @1`. The window keeps its id, so `@cockpit` and the F12 binding stay valid (measured). STEER-IT never opens a second cockpit with `new-window` while a dead one exists.
- `steer` saves the workspace that it runs in, in the file `workspace` of the state folder (`last_workspace.py`). A cockpit without a workspace looks at that file each second. It changes its folder when `steer` saved a workspace after the cockpit started, so no tab closes and no second cockpit starts. The cockpit compares the identity of the file, not its age, so a clock that goes back changes nothing. A workspace that was saved before the start never moves a cockpit whose own `workspace.toml` is damaged. When `steer` runs in a folder with a damaged file, it saves nothing, names the fault and what the cockpit shows, and asks before it attaches. A cockpit with another workspace keeps it: `steer` reads the folder of the cockpit process, names both workspaces and asks before it attaches. When the person leaves with Ctrl+C, nothing is saved. After `q` the cockpit changes to the saved workspace.
- The restart is never automatic. A hook that ran `respawn-pane -k` on every `pane-died` restarted a cockpit that fails at start 353 times in 2 seconds, erased its error each time, and left the person no way out (measured on tmux 3.6).
- Control mode (`-C`) is not needed. Plain commands and hooks did everything in the prototype. Control mode could later replace polling.

## Keys

STEER-IT owns every key that tmux would take. All other keys reach the session.

```tmux
set -g prefix None
set -g prefix2 None
unbind -a -T prefix
unbind -a -T root
unbind -a -T copy-mode
unbind -a -T copy-mode-vi
bind -n F12 if -F '#{==:#{window_id},#{@cockpit}}' { if -F '#{W:#{?window_last_flag,1,}}' { last-window } } { select-window -t @1 }
bind -n F10 if -F '#{!=:#{session_windows},1}' next-window
bind -n F9 if -F '#{!=:#{session_windows},1}' previous-window
bind -n MouseDown1Status select-window -t =
bind -n DoubleClick1Status select-window -t =
bind -n TripleClick1Status select-window -t =
```

- `unbind -a` without `-T` clears only the prefix table (`cmd-unbind-key.c:57-72`). So each table needs its own line.
- `@1` stands for the window id of the cockpit. The test after `if -F` is a format, so it reads `@cockpit`. A target after `-t` is not a format. `select-window -t '#{@cockpit}'` fails with "can't find window" on the command line and shows that error in a binding (measured on tmux 3.6). So STEER-IT writes the id itself into the binding. The cockpit keeps its id for the life of the server, so STEER-IT writes the binding once, at `start`.
- A key that is bound in the root table runs its binding (`server-client.c:2534-2535`) and then jumps to the end of the function. Only a key with no binding reaches the pane (`forward_key`, `server-client.c:2587-2591`).
- The inner `if` runs `last-window` only when a last window exists. That avoids the "No last window" message.
- F10 and F9 run only when the session has more than one window. That avoids the "No next window" message. `next-window` and `previous-window` wrap around by themselves.
- tmux reads a second click within the double-click time as `DoubleClick1Status`, also on another tab (measured on tmux 3.6). So the double-click and triple-click keys also select the tab under the mouse.
- F8 in a tab goes to the pane of the cockpit, and the cockpit opens the list of the tasks for the person. Codex uses F8 to turn its voice on or off, and in a tab that key no longer reaches it.
- Alt with a digit from 0 to 4 has a binding in each table. While the option `@above` is set, the digit goes to the pane of the cockpit as one key, `ESC [ 49 ; 3 u` for Alt+1. At every other time the binding sends the key to the program, as if it had no binding.
- `@above` holds the window id of the session under a question. The session stays in the pane below the cockpit, so the shown window is the one of the cockpit. The bar still marks the tab of that session, and F9 and F10 count from it.
- After an answer, the option `@answered` puts a note in the bar for 6 seconds. It is no `display-message`, because tmux draws no output of a pane while such a message shows. The next question would then take a key before the person saw it.
- When the question goes away, the session gets the whole window only if its pane still has the keyboard. So F8 at that moment stays in the cockpit.
- F6 in a tab goes to the pane of the cockpit, and the cockpit shows the next waiting session. A digit in the cockpit opens no tab: a person who types an answer in the wrong place must not land in another session.
- STEER-IT loads the tab settings and the tab keys again at each `start`, so an engine that already runs gets them too.

### Scroll back and copy

The wheel and F7 have bindings, and the table `copy-mode-vi` holds only the keys that STEER-IT names.

- A program that asked for the mouse, or that fills the whole screen, gets the wheel as before, with `send-keys -M`. So does the cockpit.
- In every other pane, the wheel up opens the copy mode of tmux and scrolls three lines. F7 opens it one page up. A tab without earlier output stays with its program: the wheel does nothing there and F7 says that there is none, in the bar and for six seconds. It is no message of tmux, because tmux stops the drawing of every pane while such a message stands. Otherwise the copy mode would take the next letters that the person types. In a program that fills the whole screen, F7 says that the program shows its earlier output itself, and that Shift and a drag copy text there. In the cockpit, F7 goes to the cockpit.
- In the copy mode, Space sets the start of a mark and Enter copies up to the cursor. `mode-keys vi` is set because the letter under the cursor is then part of the mark.
- A drag with the mouse has no binding, so it marks nothing in a tab. With Shift, most terminal programs mark the text themselves and tmux does not see the drag. The guide names that way for every tab; it was not tried in a real terminal program. A program that asked for the mouse gets it as before. steerly-lnxrvm.85385 holds the copy with a drag. tmux names the place where the button goes up, so a drag that ends on the bar or on the line at the top reaches another binding than one that ends in the tab. And after a drag to the edge of the tab, tmux goes on to scroll (measured on tmux 3.6).
- `copy-mode -e` ends the mode at the last line. While a mark is set, the wheel and PgDn stop at the last line and keep the mark. The test for it is `selection_active`: newer versions of tmux set `selection_present` to 0 while the mark is empty (measured on tmux 3.6).
- F6, F8, F9, F10 and F12 keep their bindings, because tmux looks in the root table when the table of the mode has no binding. A tab that the cockpit opens or docks leaves the mode first, so the keys of the person reach the program.
- `set-clipboard external`: tmux writes the copied text to the terminal with OSC 52. A program in a tab cannot write to the clipboard that way, and it cannot read what the person copied in another tab. So Claude Code and Codex can say "copied" although nothing arrived (measured). The rule stays, because a tool in the wall could otherwise put a command there that the person pastes into a shell outside the wall.
- tmux does not write to the clipboard while it still redraws the window. That can lose a copy only when a program sends the keys all at the same moment (measured).

### Keys after a session opened

Enter opens a session, and Enter also answers a question in it. So the press that opened a session must not reach it. `show` and `dock` first move each client to a key table that holds keys back:

1. `opened`, for 0.3 s: Enter, Tab, digits, letters, Shift+Tab, Escape, Ctrl-C, the arrows, clicks and the wheel are dropped.
2. `same`, until no Enter, Tab or digit came for 1.1 s: only these are dropped, also from the keypad and with Shift, Ctrl or Alt. A letter goes to the session and ends the hold.

- Both tables pass every other key and end nothing: a paste keeps its brackets, so a newline in it is no Enter, and a focus event does not end the hold. F9, F10 and a click on a tab work and keep the hold. F12 works and ends it.
- 1.1 s is longer than the first wait of most keyboards before a held key repeats. A keyboard that is set to a longer wait can still send its first repeat.
- `assume-paste-time 0`: by default, tmux takes keys that come within 1 ms for pasted text and runs no binding for them. A fast double press went to the session that way (measured on tmux 3.6).
- When a tmux call fails during the hold, STEER-IT tries again, so the keys do not stay blocked.
- A session that docks only because the selection moved never becomes the active pane.
- For a session in a Herdr tab or in the own terminal, the cockpit reads and drops keys until none came for 0.7 s, or for 1.1 s when the session waits or can wait. Then the session opens.
- On tmux 3.2, a key that these tables pass on is lost, because `send-keys` without a key came in 3.3.

Why F12. Ctrl+Space is taken by Codex 0.179.0 (`keymap.rs`, `START_TRANSCRIPT_SELECTION`) and by Copilot CLI (voice dictation). Ctrl+] is taken by Claude Code 2.1.352 (`app:openArtifact`, `selection:openLink`) and by Codex (`skip_question`). F12 is unbound in all three. Open: whether the person's terminal takes F12 itself. That is checked on the person's terminal in slice 1.

Each of F12, F9, F10 and F6 also has two keys with Alt, one for a full keyboard and one for a keyboard without Home, End, PgUp and PgDn (`src/steer_it/keys.py`, table in the [guide](../guide.md#the-keys-for-the-tabs)). They are bound in the same three key tables.

- The new keys for the cockpit and for the waiting session send F12 and F6 on to the page. The page never gets the key with Alt, because it would read Esc and a letter, and Esc closes what is open there.
- A key that the settings turn off keeps a binding: it does nothing over the page and goes to the program in every other tab. `@steer_keys` holds the keys that were bound last, so a change of the settings also reaches a tmux that runs already.
- tmux gives no event for the release of a key, and a held key repeats. The first press of the new key for the cockpit acts at once. A second press acts 0.15 s later, and only when no further press follows in that time. The count ends 1.1 s after the last press. So a hold that starts less than 1.1 s after an earlier press does nothing more. A keyboard that repeats a held key more slowly than every 0.15 s can change the view again while the key is down. F12 has no such guard.
- `escape-time` is 0, so Esc and a letter count as a key with Alt only when both arrive in one read. Measured: together or 1 ms apart they do, 5 ms apart they do not.
- That holds only while no question of tmux to the terminal is open. At the start, tmux asks for the name, the version and the colours. Until each answer came, and for at most 5 s, tmux waits up to 500 ms after Esc for the rest of a key, whatever `escape-time` says (`tty-keys.c` and `tty.c` of tmux 3.6). Measured with a terminal that leaves a question open: Esc and an `h` 300 ms later open the cockpit in the first 5 s, and the program gets neither key. The colour question comes again after a change of the theme, and after a change of the window size when the last question is more than 30 s old. Measured in both cases: the same limit holds for at most 5 s. tmux tells STEER-IT neither this state nor the time between the two keys, so no binding can tell them apart.

## The bar and the waiting mark

- `status-right` holds the F6 part, which shows only while another session waits, and then `#{@steer}`. `status-right-length 110` keeps both whole. STEER-IT runs `set -g @steer TEXT`. The bar redraws by itself in about 13 ms (measured), with no `refresh-client -S`.
- `status-interval 0`, so tmux never redraws the bar on a timer.
- The tabs: `window-status-format` and `window-status-current-format` draw each window as its index and name, and the cockpit as STEER-IT. tmux redraws them when a window opens, closes or is shown. `renumber-windows on` keeps the numbers without gaps, and a cockpit that starts again in a new window goes to the front with `new-window -b`.
- A waiting session: `set -w -t WINDOW window-status-style fg=colour209,bold`. `set -u` on the same option clears it. The cockpit sets the mark when the waiting state of a session changes. It reads the Claude status each second, and it looks four times a second whether a state file of `steer state set` was saved.
- No style of the bar has a background or inverse video, because some terminals draw cell backgrounds at reduced opacity. `window-status-bell-style underscore` underlines the name of a window that rings the bell. The default of tmux is `reverse`. `message-style` has yellow letters in place of the yellow background of tmux. `mode-style` gives marked text yellow, bold and underlined letters. tmux 3.6 shows only the yellow, because it ignores the other two there (measured).

## Windows and events

- Open: `new-window -d -n NAME -e VAR=val`. `-d` keeps the shown window.
- Close: `kill-window`.
- List: `list-windows -F` with the window id, the name, `pane_dead`, `pane_dead_status` and `pane_dead_signal`.
- Shown window: the `session-window-changed` hook, or `list-clients -F`.
- End of a session: two hooks, and STEER-IT listens to both. A program that exits with 0 fires `pane-exited`. A program that fails stays, because of `remain-on-exit failed`, and fires `pane-died` instead. Measured on tmux 3.6: exit 3 fired only `pane-died`, with `#{pane_dead_status}` 3, and exit 0 fired only `pane-exited`. A program killed by a signal fires `pane-died` with an empty `#{pane_dead_status}` and the signal in `#{pane_dead_signal}`: 9 after SIGKILL, 15 after SIGTERM (measured). Under `failed`, tmux removes the pane only on a normal exit with 0 (`server-fn.c:338-341`). Each hook needs `#{hook_pane}` to name the pane. Since 3.2, pane hooks are pane options, so STEER-IT sets them with `set -g`.
- `remain-on-exit failed` keeps a pane whose program failed, so the person can read the error.
- `remain-on-exit-format ''` keeps tmux from writing its line "Pane is dead" there. To write it, tmux scrolls the screen by one line, and an error of one line is then out of view (measured on tmux 3.6). The option exists since tmux 3.3; tmux 3.2 ignores it, because of `set -q`, and still scrolls.
- A start from the cockpit that ends with an error within 30 seconds and before its session is seen has a row under the sessions that wait. A later end counts as a session that ran, because the cockpit cannot see each session of Codex and Copilot. A row whose tab is empty names the exit code. The row goes when the person closes its tab with `x` or starts the same name again. A cockpit that was started again knows nothing of earlier starts and shows no row for them.

## Settings that pass through

| Setting | Value | Why |
| --- | --- | --- |
| `mouse` | on | scroll and click reach the session |
| `focus-events` | on | sessions see focus in and out |
| `extended-keys` | on | modified keys such as Shift+Enter reach the session |
| `terminal-features` | `RGB`, `clipboard` | true color and copy to the system clipboard |
| `allow-passthrough` | off | a session cannot send raw escape codes to the outer terminal |
| `set-clipboard` | external | only STEER-IT writes to the clipboard, not the program in a tab |
| `history-limit` | 10000 | earlier output of each session, for the wheel and F7 |
| `escape-time` | 0 | Esc reaches the session at once |
| `window-size` | latest | the window follows the client that was used last |

## The environment of a hosted session

- tmux copies the global environment when the server starts. `update-environment` does not include `PATH`. So STEER-IT starts the server from the person's login environment, and it passes per-session values with `-e`.
- tmux sets `TERM=tmux-256color` in every pane. It also sets `TMUX` and `TMUX_PANE`, and STEER-IT removes both (see "Security").
- Assumed, not tested: Claude Code, Codex and Copilot hooks run as before, because each tool reads its hooks from its own config in the person's home folder. Slice 2 checks it for each tool.

## Hiding tmux

| What tmux shows | How STEER-IT handles it |
| --- | --- |
| "No last window" | the F12 binding checks for a last window first |
| "Can't find window" | the cockpit window has `remain-on-exit on`, so its id always exists; STEER-IT restarts a dead cockpit with `respawn-pane -k` |
| `[detached]` and `[exited]` | the client prints them in the person's terminal when it ends; STEER-IT clears that line after `attach` returns |
| `[server exited]` | the crash path below |
| an error from a binding | the bindings use only commands that cannot fail on the state they check |
| a message that never goes away | `display-time 0` keeps a message until a key press, so STEER-IT sets a short `display-time` |
| `display-message` with `status off` | still shows, so STEER-IT never runs `display-message` without `-p` |

## Security

Decision of the principal, 2026-12-18, option A:

- Hosted windows get no `TMUX` and no `TMUX_PANE`.
- The socket sits in a 0700 folder under `XDG_RUNTIME_DIR`.
- Codex and Copilot run inside bubblewrap, and the wall hides the engine folder from them. `tests/test_wall.py` proves it.

How STEER-IT removes the two variables. The launcher of each hosted window unsets them before it starts the tool. `new-window -e` is not enough. Measured on 2026-12-18 with tmux 3.6 on a throwaway `-S` server: `-e TMUX=` leaves `TMUX` set and empty, and tmux sets `TMUX_PANE` after it applies `-e`. Without `TMUX`, a `tmux capture-pane` run in the window goes to the default socket and does not reach the engine (measured).

Bubblewrap: tested. The wall hides the engine folder, because `wall.other_data` lists the `steer-it` folder of the runtime folder. `tests/test_wall.py` starts a real engine, then lists the engine folder and runs `tmux -S <engine socket> list-windows` inside the wall of Codex and of Copilot. Both fail there, and both work outside the wall.

Proof for slice 1. An automated test starts the engine with a cockpit window that prints a known line. It opens a hosted window that runs a probe. The probe checks that `TMUX` and `TMUX_PANE` are absent, which means not in the environment at all, and that `tmux capture-pane -p` on the default socket does not print the known line. The test fails if any of the three checks fails.

The remaining risk, in plain words. Any program that runs as the person's user can still find the socket on purpose. It can then read every hosted window and type into it. STEER-IT closes the easy path. It does not close every path. `docs/usage.md` must say so.

### How the privacy rule changes

`src/steer_it/privacy.py` hides Codex and Copilot text when its standard output is not a terminal, and inside any multiplexer. Its test is any tmux, screen, zellij or Herdr variable in the environment (`MULTIPLEXER_VARIABLES`), or a `TERM` that starts with `tmux` or `screen`.

There is one exception, built with steerly-ugvocr.42757. The cockpit shows that text when all of these hold:

1. The cockpit runs in STEER-IT's own engine, and in no other multiplexer inside it. It checks that the socket in its `TMUX` value is the engine socket. It also checks each other multiplexer variable that it has: the value must be the one that the engine itself was started with. So an engine that was first started from Herdr shows the text again when the Herdr terminal left.
2. No terminal that shows the engine is inside a multiplexer. STEER-IT checks each terminal before it starts the client there.
3. Every hosted window was started by the launcher, without `TMUX` and `TMUX_PANE`.
4. The bubblewrap test above passes.
5. The standard output of the cockpit is a terminal.

How the check of point 2 is recorded:

- `steer` and `steer beside` start the client with `STEER_IT_OUTSIDE=1` in its environment, only when their own terminal is outside every multiplexer. The cockpit reads the environment of each attached client. A client without the mark hides the text, also a client that STEER-IT did not start, in any session of the engine.
- When the text becomes hidden, the cockpit also drops the names of ended Codex and Copilot sessions from the ended list and the list of changes. They stay `-` there. The result of a start or stop that ends later then gives only its exit code.
- An open look view of a hosted tab stays open. It shows only what the same client sees with F9 or F10.
- A terminal inside a multiplexer must not see the text for a moment while it joins. So such a client first writes its process in the tmux option `@steer_inside`. The cockpit then hides the text and removes its own process from `@steer_shows`. The client attaches only after that. When the text is still shown after 10 seconds, the client does not attach and says why. The same holds when the cockpit ended during the wait, because its last picture can still hold the text.
- Both options hold the process id with its start time, so a process that died, or a new process with the same id, holds nobody up.
- A client of an older version does not write the option. The cockpit then hides the text at its next reading, up to about one second after that client joined.

A hosted window still counts as inside a multiplexer, because its `TERM` is `tmux-256color`. A `steer needs` run there keeps hiding that text.

### How the cockpit finds a question without Herdr

Codex writes no event when it asks for a permission. So the cockpit reads the title and the screen of each hosted Codex and Copilot window at each reading (`src/steer_it/dialog.py`). It saves none of it. A window waits for the person in two cases:

- The title starts with the words that Codex sets when it needs an action, `[ ! ] Action Required`.
- The last line on the screen names the Enter key to confirm, continue, submit, select or skip, and a numbered choice is selected above it.

The second case also finds the questions that Codex and Copilot ask before the first message, such as trust in the folder or the review of hooks. The cockpit then links the window to its session by the window id, by the name that STEER-IT gave it, or by the process that runs in it. When no session or more than one fits, the window gets a row of its own. The row stands under the project of the folder where the program of the window runs. The front page shows the words of the question and its options, read from the screen of the window at each reading of the list. They stay in memory and go into no file. When a screen of an agent can show the row, or an agent asks with `steer needs`, the row says only that the session asks something.

A window narrower than about 50 columns breaks the last line in two, and the second case then finds nothing.

## Crash and restart

- A SIGKILL of the server ended every hosted process (measured).
- `attach` returns 1 after `kill-server` and after a SIGKILL of the server (measured on tmux 3.6). So the exit code cannot tell a crash from a stop.
- `attach` returns 0 after a detach. It also returns 0, after `[exited]`, when the last window ends and the server ends with it (measured). The cockpit's `remain-on-exit on` prevents that case. Even so, STEER-IT reads 0 as a detach only after `has-session` shows that the engine still runs.
- While the cockpit runs, it keeps the list of tabs in `tabs.json` in the state folder (`src/steer_it/kept_tabs.py`), because the engine folder is temporary. An entry has the tool, the name, the folder, the id of the conversation, and whether the tab had full access. It has no text of a conversation. Only the user can read the file, and the wall hides the state folder from Codex and Copilot.
- The list survives a hard stop of the computer. STEER-IT writes a new file, flushes it to the disk, keeps the version before as `tabs-before.json` through a second link (or a flushed copy, where the file system has no links), gives the new file its name and flushes the folder. So at each moment `tabs.json` is one complete version. A list that is there but cannot be read, in full or in one entry, is never treated as empty: STEER-IT keeps it as `tabs-unreadable-N.json`, the readable tabs or the version before open, and the cockpit says which of these happened. A damaged file stays in its place until a sound list replaces it, and it never becomes the version before, so a second stop at any moment loses no tab that could be read. When a file with readable tabs cannot be kept, STEER-IT does not save and says that too. The sentence that names the tabs of the older list comes after those about kept files, because the note in a low window shows only its last lines. Each start names the newest two kept files with the command that deletes them, so a stop before the person read the message hides nothing. STEER-IT deletes none of them.
- `src/steer_it/entries.py` keeps a second list: one file per session that STEER-IT took over with `steer move NAME --role worker`, `network/sessions/NAME.json` in the state folder. It proves which sessions are workers that STEER-IT took over. `steer start` makes no entry and does not read this list. It gives and frees no lead role: `orchestrator.json`, `overseers.json` and the seat of the Overseer prove those, as before (`role_holder.leads`). `steer decide` and the forms of `steer goal` for the Orchestrator ask the same proof through `role_holder.lead`, which also refuses when the file cannot be read or when STEER-IT cannot tell if the kept process runs. STEER-IT writes the entry with a new number and a one-time key before it starts anything. The started process enters its process number, its start time and the boot of the computer, and only then becomes the tool. A second process, an older start and a wrong key are refused. `role_holder.who` answers which session and role a process has, from these three values alone; a name, a variable or a hook event proves nothing. The first line of each file is a seal: the SHA-256 of all bytes after it. STEER-IT compares the seal first and reads the content only when it fits. A file with a changed byte, without a seal or with content that cannot be used is damaged: its session counts as running, so no takeover and no restart opens anything under that name, the message names the file, and STEER-IT never repairs or replaces it by itself. All other sessions go on. A folder that cannot be read is an error too, never an empty list. STEER-IT writes a new file, flushes it to the disk and then gives it its name, so a stop at any moment leaves the old or the new entry whole. The question if a process runs has three answers: it runs, it ended, or STEER-IT cannot tell. When it cannot tell, a takeover, a restart and a close do nothing and say so, and no process gets a role. An entry is closed only after the process is proved gone, and a new takeover under a name looks at the process also when the entry is closed. STEER-IT sees only the processes of its own process namespace: from another one, for example another container on the same computer that uses the same state folder, a running session looks ended. The seal finds damage and a change by hand. It does not find an older whole file of the same session that somebody puts back. It does not stop a program of the same user account: such a program can write the state folder, compute a fitting seal, end each process of that user and start a coding agent with any options, with or without STEER-IT.
- `steer move NAME --role worker` (`take_over.py`, `restart.py`) writes the entry before it ends the old process. `steer restart NAME` of a listed session writes the higher number after the end. Each other role is refused before anything ends. In both, the one-time key goes through the pipe of `steer-it go-on`, not through an argument or the environment. `ready.py` holds the question to the session. It is one function in `restart.py` that asks, so the message box can later send the question itself.
- The id comes from the running program, not from its session files, so it is also known while STEER-IT may not read them: the lock that Codex holds on its thread, the lock file of Copilot with its process id, and the command line of `claude attach`. The session of the process (`getsid`) names the tab.
- Codex can hold more than one conversation in one process (measured with Codex 0.180.0, no message sent for it). A start with a first message adds a second one 0.3 seconds later that it never saves. After `/new` and `/resume` it keeps the lock of the conversation before; one such lock was gone within 4 minutes. A conversation that Codex never saved does not count beside a saved one.
- Copilot keeps the lock file of each conversation that the person opened in one process until it ends, and a new one after `/new` has no `events.jsonl` before its first message (measured with Copilot CLI 1.0.129). A conversation without that file does not count beside a saved one.
- For Codex and Copilot, STEER-IT does not guess which conversation was the last one. The entry keeps in `seen` each saved conversation that it saw in the tab. With one, the tab opens it. With more than one, the entry has no chosen id, and after a restart the tab opens none and lists all of them. The list stays in the tab, also after another restart, until the person closes the tab. A conversation stays in the entry when the tool lets it go, archives it or deletes it. So neither the order of the openings nor a cockpit that was down can choose a wrong one.
- A new start closes only an ended tab of the same tool and name that holds no conversation and did not come back after a restart. All others stay, and so do their entries: two tabs can have one name, and the live one then owns the window key. When a person opens a session of the same name, an ended tab that holds a conversation stays too.
- An entry keeps its tool. When the terminal of a Copilot tab also holds a Codex conversation, the tab stays a Copilot tab.
- Nothing is left out because of who started it: a person can go on in a conversation that `codex exec` or another conversation started. So a tab in which Codex saved a helper lists two after a restart. The list only marks it.
- The tab prints the list itself with `steer conversations`, a command that `steer --help` does not explain. Its command line has the ids, the name and the folder of the tab. The title of a conversation is read when the list is printed and is on the screen only, because any program on the computer can read a command line. The person's own conversations stand first, the newest on top, then those that the tool cannot find or whose starter is not known, then the helpers. For Copilot, the list has no mark for a helper.
- Without the consent to read session files, the list has no titles. For Codex it says for each line that it is not known who started it.
- One gap stays: a conversation that the tool saves after the last look at the tabs, about a second before the engine ends, is not in the entry. The tab then opens the one before it, or says that it has none.
- An entry from a build before this rule has one id only. As soon as Codex holds another saved conversation in that tab, both are named. When the other one was already released before the new cockpit started, nothing shows that it was there, and the tab opens the one that it has. No released version wrote such an entry.
- The file also names the engine: the boot id, the process id of the tmux server and its start time. When this engine is gone, the next cockpit opens every tab again, in the old order, and no list asks for a choice. There is no clean-stop marker: no command of a person stops only the engine, so an engine that is gone is a crash or a restart of the computer. `steer beside NAME --end` ends the tabs on purpose and removes the file.
- Each entry gets its new handle in the file as soon as its tab is open. A cockpit that stops half way leaves the rest to the next one, and no tab opens twice.
- Claude Code opens with `claude attach ID`, which also starts a background session again whose process is gone (measured with Claude Code 2.1.358). Codex and Copilot open with `steer attach ID --tool TOOL` in the folder of the tab, so the wall and the limits hold. Full access does not come back by itself; the cockpit names the tab.
- A Codex tab opens read-only and asks the person before each edit (`approvals_reviewer="user"`). Codex keeps its own access when it resumes only if no option names one, and STEER-IT must name one for its permission profile. So a `workspace-write` default gave more access than a person had left the conversation with (measured with Codex 0.180.0). The top line of the tab and the cockpit say that it is read-only. Claude Code and Copilot keep a stricter mode that the person set in them (measured with Claude Code 2.1.358 and Copilot 1.0.129: plan, manual and interactive mode).
- When an old process still holds a conversation, its tab waits up to 10 seconds, so that two processes do not write to it.
- `steer restart NAME` of a Claude Code background session uses the tab that shows it (`src/steer_it/host_tab.py`). It finds the tab by the process `claude attach ID` in a pane or below the first process of a pane, not by the name of the tab. `claude attach` also takes a part of a name, and `claude agents` opens a session without a new process, so the words of a process do not always name the session (measured with Claude Code 2.1.358). So STEER-IT also reads the screen of each other pane in which a claude program runs, and takes the pane whose input line has the name of the session in its frame. A pane with `claude agents`, or with `claude attach` and a part of this name, and without such a frame counts as a tab whose input line cannot be read, when no other tab shows the session. The reason names that tab by its title. No tab is an answer; more than one tab, or an engine that does not answer, is a refusal. The refusal for more than one tab names unsent text or a stashed draft in one of them first, because the advice to close a tab could lose it. It reads the input line from the screen of this pane only, and the mode line only when the input line is proven empty.
- Before the end it turns the keys of each other pane that can show the session off, reads them again, and ends nothing when text or a draft came into one since the last look. Older text there does not count beside a tab that surely shows its empty line. `steer move` without a role does the same with the pane in which the session runs. STEER-IT cannot turn off the keys of a Herdr tab or of another window. Then it turns the keys of the pane that surely shows the session off, checks twice that the input line is empty, and goes on only when both checks prove it. A timer in tmux turns the keys on again after 10 seconds, so a restart that is killed there leaves no dead tab. The timer carries a random word and opens only its own lock.
- The proof does not look for programs that could hide unsent text. It names the one state that is safe and takes everything else as not proven, because three single checks (a hidden session, a suspended one, an inner terminal) each left the next way open. Safe means: one program draws in the terminal of the pane, the session or its `claude attach`; each other process that has this terminal open is a waiting shell above it; the program is the foreground process and not stopped; and its frame is empty with the cursor in it (`capture-pane` and the cursor in one tmux command). For a background session, the terminal of the session is checked in the same way, because an editor that it opens draws there. The direct parent of the session does not count when it holds the other end of that same terminal (`/dev/ptmx` with this number in `/proc/PID/fdinfo`): Claude Code 2.1.358 runs such a host above each background session. The open files in `/proc/PID/fd` give the processes, and one that cannot be read and belongs to this terminal counts as in the way.
- There are three results. An empty line goes on. Text in the frame, also when another program has the terminal open, or `draft stashed` in the three lines above it (Ctrl+S in Claude Code 2.1.358 leaves an empty line with the cursor in it; other words can stand before it, such as `ctrl+y to paste deleted text · draft stashed`), ends nothing for anybody. The draft counts in each frame in which text counts. The same judgement holds for a Herdr tab. The empty line and the proof that the tab shows the session must come from one and the same Herdr tab, because Herdr can name another tab for a background session than the one with its `claude attach` (`look` in `src/steer_it/restart.py`). Herdr gives the screen with its colors but no cursor position, so STEER-IT takes the cursor as standing at the start of the line there. The known empty forms differ from text by their color alone. Text also means a frame that Claude Code 2.1.358 marks with `↑ N more`, `↓ N more` or `History N/N`, because the first line of such a frame can have no prompt sign. The text is judged before the name in the frame, so text in a frame with another name or without one ends nothing either. For a background session that no tab surely shows, or whose tab has no input line that is proven empty, STEER-IT reads each pane with `claude agents`, or with `claude attach` and a part of its name, and text in one of them ends nothing. It cannot tell whose text that is. A session that got a new name while `claude attach OLDNAME` shows it has the new name in its frame, but a frame with `History N/N` or `↑ N more` has no name. So each character in an input frame without a name counts as text of the session, in each pane with a Claude Code program, whatever its words are. The only exceptions are the known empty forms and a pane in which another listed session runs itself as the only Claude Code program, proven by its process. A second program there can be the one that draws, for example beside a session that was stopped with Ctrl+Z. When a person opens another session from the window of a normal one (the left arrow key), Claude Code 2.1.358 moves the first one to the background and no longer lists the old process as a session, so that pane counts. A frame with the full name of another listed session at its right end belongs to that session, except in `claude agents` and in `claude attach` with a part of the name. A name that is cut with `…` and fits counts as the name of the session. A needless refusal costs a person one step, and a wrong question can cost the text. The line above an old prompt in the conversation (`── you · 1 · 22:08 ──…`, name at the left) is not such a frame. Only this form with a number between two dots is taken out. So a permission question below it stays a state that is not proven. The empty line of `claude agents` shows a placeholder in the color of its prompt sign with the cursor before it. In a narrow window it goes on in the same color on the next line. That color is a gray, or code 37 or 90 in the themes with ANSI colors only. Only that form, in a frame without a name and in a tab whose program is not the session itself, is no text. An empty line in `claude agents`, or in `claude attach` with a part of the name, whose frame has another name or none gives no doubt. The session then counts as one that no tab shows, and an agent still needs its `steer ready`. A line with numbered answers right above an empty frame (the rating question of Claude Code 2.1.358 leaves the input line empty and usable) is a state that is not proven. A state that is not proven refuses an agent and asks a person, with the reason and the next step. Two states refuse a person too: a session that is stopped, because the signal would wait and end it at the later `fg`, with its unsent text; and a session with a role whose tab has no free shell, because its role can only go on in that tab.
- Then one tmux call marks the pane, saves the key of the conversation on its home window and replaces `claude attach` with a notice. `claude attach` starts a session again whose process is gone, so no such process may run between the end and the new start. STEER-IT looks for one before it starts anything, waits up to 5 seconds and else opens nothing. Only a process that is the attach counts: `claude attach` itself, or an interpreter that runs it, with a word that can open this session: the start of its id, its name or a part of it, in any case. The full name of another listed session does not count. A tmux or screen server keeps the words of its first command for as long as it lives, and it does not count.
- When `claude attach ID` runs below the shell of a terminal tab, or the pane was found by its frame, the restart does not replace anything in the pane, because that would end the shell of the person. The input line and the lock work in the same way, and the keys go on again when the restart is over. When the shell of the pane is free after the end, STEER-IT types `claude attach ID` there. It types nothing in a pane with `claude agents`.
- A session that runs in a terminal tab itself, for `steer restart` and `steer move`, is found by its process below the first process of the pane (`src/steer_it/host_tab.py`). The way back is the one of a Herdr tab (`src/steer_it/own_tab.py`): the first process must be a shell at its prompt with nothing else below it, and STEER-IT types `steer-it go-on`, which gets the options through a private pipe. The proof above holds for it too. Its frame needs no name there, because the process itself is known; an empty frame with another name is not proven. A takeover and a restart of a session with a role also need the tab free after the end. So STEER-IT looks before the end for each program that has the same controlling terminal and does not belong to the session or its job in the shell. It names that program and ends nothing. A program in a session of its own that opened `/dev/tty` before has no controlling terminal any more and shows that file instead of the terminal, so it is not seen. The keys are locked from the last look at the input line until just before the typing, because tmux also drops typed text of STEER-IT in a locked pane. The list keeps the pane, the shell and its start time, so a later restart finds the same tab only while that shell lives.
- After Claude Code lists the session, the pane gets `claude attach ID` back, only when it still carries the mark of this restart. When nothing was told to end, the pane gets it back at once.
- `kept_tabs.py` opens no conversation that the note of a half-way restart names. The tab says so and names `steer restart NAME`.
- A tab that cannot go on stays and says why: no message was sent in it, or its folder is gone. A tab of Codex or Copilot also stays closed when the path of its folder goes through a link that the tool could replace, because the same path could then lead to another place.
- A terminal tab opens with the login shell of the person in the folder that it was opened in: `$SHELL`, else the shell of the account, else `/bin/sh`. It gets no mark of a hosted session, so an agent that a person starts in it is not taken for one that the cockpit started. `steer` in it shows the cockpit and does not attach the engine inside itself. The same holds inside a tmux that the tab shows, wherever that tmux was started: `steer` asks tmux which terminals show it, and follows them and their parent processes outward, also past a shell that cleared `TMUX`. When such a tmux is also open in another terminal and no terminal shows the engine, `steer` says so and opens nothing. For another multiplexer that was started in the tab, such as screen, `TMUX` still names the engine, and that decides while a terminal shows the engine. `steer` does not recognize these cases, and then the engine attaches inside itself and the tab shrinks: a popup of tmux, a tmux with a relative socket path, a pane whose first program cleared `TMUX`, a screen that was started outside the tab, and a tab that is reached over ssh. No tab is lost. `F12` and then `q` end it. A shell that opens again after a restart says so in one sentence. When its folder is gone, it opens in the home folder and says so, and the list keeps the old folder. Its window has `remain-on-exit off`, so it closes when the shell ends, with every exit code.
- A tab leaves the list 5 seconds after its window is gone. A computer that shuts down can end the tools before the engine, and those tabs come back.
- A crash of the cockpit while no terminal showed it stays on its dead pane. The next start prints its last lines and asks before it starts the cockpit again, because the start clears the pane. The engine itself refuses to clear a crash that no terminal showed, and it looks right before it clears. So a cockpit that crashes while a question waits for its answer is shown too, one crash after the other. The process id of the dead pane and its time of death name the crash, so a cockpit of an older version, or one whose start stopped halfway, is shown too. tmux 3.2 keeps no time of death. There the process id alone is the name, and a crash is cleared unseen when its process has the id of the last crash that a person answered. A cockpit that STEER-IT ended is no crash: `@steer_ends` holds its process id until the next cockpit runs. When the cockpit was gone before the signal to end, STEER-IT removes the mark and tells the crash. A cockpit that stops with an error code after that signal is a crash too. A cockpit that was killed leaves its last picture on the pane, and that can hold text of Codex or Copilot. A command inside another multiplexer prints a note in place of these lines when `@steer_shows` is set, when the pane still shows the full screen of the cockpit, or when tmux does not say which of the two is true. The note comes also when the pane is empty. The crash stays until a terminal outside shows it or the person starts the cockpit again. A start clears the pane and removes the mark in one call to tmux, so no stop between the two leaves the picture without its mark.

## Minimum tmux version

tmux 3.2 runs the design. tmux 3.3 is needed to turn `allow-passthrough` off. STEER-IT checks `tmux -V` at start. Below 3.2, it refuses and names the version to install. On 3.2, it warns that passthrough stays on.

## Engine interface

STEER-IT calls only these operations. An engine is one class that implements them. Agents, resume ids and the waiting count belong to STEER-IT, not to the engine.

```python
Handle = NewType("Handle", str)

@dataclass(frozen=True)
class Window:
    handle: Handle
    name: str
    ended: bool
    exit_code: int | None
    signal: int | None

@dataclass(frozen=True)
class Shown:
    handle: Handle | None

@dataclass(frozen=True)
class Ended:
    handle: Handle
    exit_code: int | None
    signal: int | None

class Engine(Protocol):
    def start(self, cockpit: list[str]) -> None: ...
    def attach(self, outside: bool = False) -> int: ...
    def detach(self) -> None: ...
    def stop(self) -> None: ...
    def open(self, name: str, argv: list[str], env: dict[str, str]) -> Handle: ...
    def close(self, handle: Handle) -> None: ...
    def show(self, handle: Handle) -> None: ...
    def show_cockpit(self) -> None: ...
    def shown(self) -> Handle | None: ...
    def windows(self) -> list[Window]: ...
    def set_bar(self, text: str) -> None: ...
    def mark_waiting(self, handle: Handle, waiting: bool) -> None: ...
    def events(self) -> Iterator[Shown | Ended]: ...
    def look(self, handle: Handle) -> tuple[str, list[str]]: ...
    def shows_text(self) -> bool: ...
    def text_gone(self) -> None: ...
```

A handle is the tmux window id, such as `@3`. It stays the same when the window gets a new name. `shown()` returns `None` for the cockpit.

| Operation | tmux command |
| --- | --- |
| `start` | `new-session -d -s steer-it -n cockpit` with `-S` and `-f` and the cockpit command, `set -g @cockpit` with its window id, `set -w -t ID remain-on-exit on`, then binds F12 with that id |
| `attach` | `attach-session -t steer-it` in the person's terminal; returns its exit code: 1 after a stop or a crash, 0 after a detach or an `[exited]`, which `has-session` tells apart. With `outside`, the client carries the mark of a terminal outside every multiplexer; without it, the client waits until the text of Codex and Copilot is hidden |
| `look` | `display-message -p` for the title and `capture-pane -p` for the screen of the window, also when it is docked below the list |
| `shows_text` | tells the cockpit if it may show the text of Codex and Copilot, from `list-clients` and the environment of each client, and records it in `@steer_shows` |
| `text_gone` | removes the process of the cockpit from `@steer_shows`, after the cockpit drew itself without the text |
| `detach` | `detach-client -s steer-it`, run by `q` in the cockpit in host mode |
| `stop` | `kill-server` |
| `open` | `new-window -d -P -F '#{window_id}' -n NAME -e VAR=val` with the launcher and `argv` |
| `close` | `kill-window -t HANDLE` |
| `show` | `select-window -t HANDLE` |
| `show_cockpit` | `select-window -t` with the id in `@cockpit` |
| `shown` | `list-clients -F` with the window id of the client |
| `windows` | `list-windows -F` with `window_id`, `window_name`, `pane_dead`, `pane_dead_status`, `pane_dead_signal` |
| `set_bar` | `set -g @steer TEXT` |
| `mark_waiting` | `set -w -t HANDLE window-status-style bg=red`, or `set -u` |
| `events` | the `session-window-changed`, `pane-exited` and `pane-died` hooks; delivery is open |

When `pane-died` names the cockpit pane, the engine detaches the client and sends no `Ended` event for it. The next `start` runs `respawn-pane -k -t` with the cockpit id. On tmux 3.2, `signal` is always `None`, because `pane_dead_signal` came in 3.3.

## tmux features and versions

The version is the first tmux release that has the feature, from `CHANGES` at tag 3.6a. Where `CHANGES` does not name a feature, the row says "3.2 or older (`tmux.1` at tag 3.2)": the manual page `tmux.1` at tag 3.2 documents it, and 3.2 is the minimum version.

| Feature | Used for | Source | Version |
| --- | --- | --- | --- |
| `-S` socket path, `-f` config | private server and config | `man tmux`; `tmux.c:399-408` | 3.2 or older (`tmux.1` at tag 3.2) |
| `new-session`, `attach-session`, `kill-server`, `has-session` | start, show, check and stop the engine | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `respawn-pane -k` | restart a dead cockpit with the same id | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `select-pane -d`, `-e`, `pane_input_off` | no keys for a tab in the moment before a restart ends its session | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `run-shell -b -d -C` | the timer that turns the keys on again | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `capture-pane -e -p` | the input line and the mode line of a tab, with colors | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| pane options `set -p` | the mark of a restart and the word of its lock | `man tmux` OPTIONS | 3.2 or older (`tmux.1` at tag 3.2) |
| user options `@name` | the bar text and the cockpit id | `man tmux` OPTIONS | 1.8 |
| `set -w`, `set -u` | the red waiting mark and its removal | `man tmux` `set-option` | 3.2 or older (`tmux.1` at tag 3.2) |
| `prefix None`, `prefix2` | no prefix key | `man tmux` `prefix2` | 1.6 (`prefix2`) |
| `unbind -a` | clear bindings | `cmd-unbind-key.c:57-72` | 1.4 |
| key tables, `bind -n` | the root F12 binding | `server-client.c:2534-2535` | 2.1; copy-mode tables 2.4 |
| `switch-client -c -T`, `client_key_table` | drop keys after a session opened | `CHANGES`; `man tmux` | 2.1; 3.2 or older (`tmux.1` at tag 3.2) |
| `send-keys` without a key | pass the key that ends the hold | `CHANGES` | 3.3 |
| `assume-paste-time` | run the bindings also for fast keys | `CHANGES` | 1.8 |
| `if -F` | the F12 test | `man tmux` `if-shell` | 2.0 |
| `{}` command blocks | the F12 binding | `CHANGES` | 3.0 |
| `#{W:}` loop, `window_last_flag`, `window_index` | the F12 test | `man tmux` FORMATS | 3.2 or older (`tmux.1` at tag 3.2) |
| `select-window`, `last-window` | F12, `show`, `show_cockpit` | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `detach-client -s` | `q` in the cockpit | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `status-right` | the bar | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `status-interval` | no timed redraw | `CHANGES` | 0.9 |
| `status-format` | the bar lines | `CHANGES` | 2.9 |
| `window-status-style`, `window-status-bell-style` | orange waiting mark, underline for a bell | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `new-window -e` | per-session values | `CHANGES` | 3.0 |
| `new-window -P -F`, `kill-window`, `list-windows -F`, `window_id` | open, close, list | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `session-window-changed` hook | shown window | `CHANGES` | 2.5 |
| `list-clients -F` | shown window | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `pane-exited` hook, `#{hook_pane}` | session ended | `man tmux` HOOKS | hook 2.2; `hook_pane` 3.2 or older (`tmux.1` at tag 3.2) |
| `pane-died` hook | a failed session that stays | `man tmux` HOOKS | 3.2 or older (`tmux.1` at tag 3.2) |
| pane hooks as pane options | `set -g` for hooks | `CHANGES` | 3.2 |
| `remain-on-exit failed` | keep a failed pane | `CHANGES` | 3.2 |
| `pane_dead`, `pane_dead_status` | exit code in `windows` | `man tmux` FORMATS | 3.2 or older (`tmux.1` at tag 3.2) |
| `pane_dead_signal` | signal in `windows` and `Ended` | `man tmux` FORMATS | 3.3 (`tmux.1` at tag 3.3, not in 3.2) |
| `pane_dead_time` | the name of a crash | `man tmux` FORMATS | 3.3 (`tmux.1` at tag 3.3, not in 3.2) |
| `remain-on-exit on` for one window | the cockpit never closes | `CHANGES`; `server-fn.c:338-341` | 0.9 |
| `mouse` | mouse passthrough | `CHANGES` | 2.1 |
| `focus-events` | focus passthrough | `man tmux` | 3.2 or older (`tmux.1` at tag 3.2) |
| `extended-keys` | modified keys | `CHANGES` | 3.2; `always` 3.2a |
| `terminal-features` | RGB, clipboard | `CHANGES` | 3.2 |
| `allow-passthrough` | off | `CHANGES` | 3.3 |
| `history-limit` | scrollback | `CHANGES` | 0.9 |
| `escape-time` | Esc at once | `CHANGES` | 1.2; default 10 ms since 3.5 |
| `window-size latest` | resize | `CHANGES` | 3.1 (option 2.9) |
| `display-time` | short messages | `CHANGES` | 0.9; 0 waits for a key since 2.2 |

## Open questions

- How a hook gets an event to STEER-IT without control mode. Candidates: `run-shell` from the hook into a STEER-IT command, or a poll of `list-windows`.
- What `start` does when the engine already runs, after the person closes the terminal. The likely answer is attach to the running server, and it is not tested.
- Whether the person's terminal takes F12.

## Slices

1. The engine and the F12 toggle with the cockpit. Proof: the test in "Security", the engine tests on tmux 3.2, a test that a crashed cockpit comes back with the same id after `respawn-pane -k`, a test that a cockpit that exits with 0 as the only window leaves the engine running, and a test that a failed session, a session that exits with 0 and a session killed by a signal each give one `Ended` event.
2. Enter hosts the selected session.
3. The bar and the red waiting mark.
4. `s` starts a session inside STEER-IT.
5. Resume after a crash.
6. The privacy rule: the wall hides the engine folder, the bubblewrap test, and the change to `privacy.py`.
7. The docs and the GIF.
