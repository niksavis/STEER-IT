# The delivery route of steer-it send

Record: steerly-c1hoj. Status: proposal, no code.

`steer-it send --order` checks an order with the ten controls of `orch send --order` and prints it (PR 73). It delivers nothing: the sending Claude session copies the text into its message tool. Part 2 of [the meta-harness design](metaharness.md) names the gap: STEER-IT has no route into a running session. This note gives three options and recommends one. Option A is built for Claude panes as `steer-it send --deliver` (steerly-ypesc): `src/steer_it/delivery.py`, with the tests in `tests/test_delivery.py`. It finds the pane by the session id of the one running Claude session with the name `--to`, not by the terminal title. Herdr reports no session id for a pane that runs `claude attach`, so there it compares the id in that command with the session id (steerly-99kpt8).

Since steerly-eoe8x3, STEER-IT types into the tabs of its own engine first, for Claude Code, Codex and Copilot: `src/steer_it/own_delivery.py`, with the tests in `tests/test_own_delivery.py`. Herdr stays as the fallback for Claude panes. The section "The own engine" below names the checks.

## Facts it rests on

Each fact was measured on 2026-12-11 with the command in the right column. Nothing here is from memory.

| Fact | Measured with |
| --- | --- |
| Herdr 0.9.5 runs the workspace sessions. Each pane of a known tool reports the tool, the session id, a status and a name, for example `"agent":"claude"`, `"agent_session":{"value":"<session id>"}`, `"agent_status":"working"`, `"name":"steer-it"`. | `herdr --version`, `herdr agent get PANE`, `herdr agent list` |
| The statuses are `idle`, `working`, `blocked`, `done` and `unknown`. | `herdr agent prompt --help` |
| `herdr agent prompt TARGET TEXT` submits a prompt. "If the agent is already blocked, submission is rejected with agent_blocked before any input is sent." With `--wait` it waits for the next state, and it returns `agent_prompt_stalled` when no working or blocked state follows within 5000 ms. It does not track turns. | `herdr agent prompt --help` |
| Herdr knows `claude`, `codex` and `copilot` among its agent kinds. | `herdr agent start --help` |
| `herdr pane run PANE TEXT` types the text and Enter, with no status check. orch uses it for the Overseer wake. | `herdr pane run --help`, orch_state/overseer.py `_herdr_send` |
| STEER-IT already maps a session to its Herdr tab and its agent session id. | `src/steer_it/herdr.py` (`find`, `_session_id`) |
| `claude --bg --resume ID` continues a session that is not running. For a running session it "starts a copy and says so". | `claude --help` |
| `codex exec resume SESSION PROMPT` adds one turn to a saved session (codex-cli 0.177.1). | `codex exec resume --help` |
| `copilot -p PROMPT --resume SESSION` runs one turn on a saved session and exits (Copilot CLI 1.0.124). | `copilot --help` |
| Claude sessions talk through sockets in `$XDG_RUNTIME_DIR/cc-socks/`, found through `CLAUDE_CODE_MESSAGING_SOCKET` and `CLAUDE_CODE_MESSAGING_TOKEN` in the session environment. The Claude Code help names no command or format for this channel. | `ls $XDG_RUNTIME_DIR/cc-socks/`, `env`, `claude --help` |

Not measured, because measuring means typing into a live session of another person or tool:

- How Codex and Copilot panes report `agent_status`. Every pane open today is a Claude session.
- How each tool takes a multi-line prompt through `herdr agent prompt`.

The first build step measures both in a scratch pane that STEER-IT starts itself.

## Option A: the Herdr agent prompt (recommended)

How it delivers. `steer-it send --order ... --deliver` runs every check that it runs today. Then it finds the pane of the target session with `herdr agent list`, by the session id or the session name. It delivers only when the status is `idle` or `done`, with `herdr agent prompt PANE TEXT --wait --timeout 30000`. It refuses `working`, `blocked` and `unknown` and says why, and it then prints the text as it does today. It writes the delivery, or the refusal, in the orders register.

What it needs. Herdr, which the workspace runs already. No settings change, no hook, no new tool. It works the same way for Claude, Codex and Copilot, because Herdr types into the window of each one.

Failure modes:

- A session outside Herdr has no pane. STEER-IT prints the text, as it does today.
- The status can be wrong. A wrong `idle` while a permission prompt is open would let typed text answer it. Herdr refuses `blocked` before it types anything, so this needs a wrong status from Herdr, not only a race in STEER-IT.
- A turn can start between the check and the prompt. Herdr does not track turns, so the text arrives as a queued message in a busy session. That is the same as a person typing into it.
- Herdr can rename an argument or a status in a later version. The driver reads Herdr only in `herdr.py`, so one change touches one file.
- The order stays in the scrollback of the pane. Any program of this user in Herdr can read it, as the README already says. For a Codex or Copilot session, the private-text check of `steer-it send` still runs before the delivery.

Size: about 60 lines in `send.py` and `herdr.py`, and about 80 lines of tests with a fake `herdr` program. Small.

## Option B: a one-turn resume for a session that is not open

How it delivers. For a target with no running process, `steer-it send --deliver` resumes it for one turn: `claude --bg --resume ID` with the order as the prompt, `codex exec resume ID -` inside the wall, or `copilot -p - --resume ID` inside the wall. It refuses while the session lock is held (`codex.process`, `copilot._processes`, `claude agents`).

What it needs. Nothing new. The drivers and the wall exist.

Failure modes:

- It cannot reach an open window, and every orchestrated session today is an open window. It fixes the rare case and leaves the common case.
- A resume and a window that opens at the same moment can both write the session. The lock check narrows that window and does not close it.
- A one-turn Codex or Copilot run exits after its turn. A question that it asks gets no answer.

Size: about 100 lines over three drivers, and about 120 lines of tests. Small to medium.

## Option C: the Claude Code message socket

How it delivers. STEER-IT writes to the socket of the target session, as the message tool of Claude Code does.

What it needs. The socket path and the token of the sending session, and the format on the socket.

Failure modes:

- The format is not documented. A Claude Code update can change it without notice.
- It reaches Claude sessions only. Codex and Copilot have no socket.
- It would need the token of another session, and a token is a credential.

Size: unknown, because the format would have to be learned from traffic. Not recommended.

## The own engine

Record: steerly-eoe8x3. Built on 2026-12-25 in `own_delivery.py`, with `screen`, `paste` and `enter` in `engine.py`. It types into the tabs of the cockpit for all three tools and needs no Herdr. Herdr stays for a Claude session that no tab shows. It is asked only when the list of tabs was read completely. When the tab of another background session shows the name now, or its screen cannot be read, the sender reads "not sent".

**The rule:** the target is proven from what runs in the tab now, never from what the tab was called at its start, and it is read again directly before the text is typed. When the proof is missing or fits two sessions, nothing is typed and the sender reads "not sent" with the reason. The same function proves it again directly before Enter. "Sent" comes only after the text was seen in the input line and left it, and after the same function proved once more that the same session runs in the same pane; otherwise the sender reads "typed, not confirmed". When the target changed after the paste, STEER-IT presses no further key, and the sender reads the place and the name of the tab that holds the unsent text.

The proof reads the files and the processes of the tools, not Herdr. The tool of the target is read last, so that a slow other tool does not make the proof old.

| What the tab holds | The proof |
| --- | --- |
| A session of Claude Code, Codex or Copilot | The process of the session belongs to the first process of the tab. |
| A background session of Claude Code | The first process of the tab is `claude attach` with the id of that session. The rule above the input names exactly that session, before the paste and before Enter, because the person can change to another session in that view. No other running session has the same name. |
| A Codex that has no session yet | Codex saves a session only after the first message. The name of the tab counts while the first process of the tab is the Codex that STEER-IT started, with `--no-daemon` in its command line. A shell, a terminal tab or a `steer start` that still runs does not have it. STEER-IT starts only the cockpit again in its own window, never a tool in its tab. |

A Copilot session also has the name from its start, because STEER-IT saves that name with the id of the session. After a tool starts again in the same tab, the sender reads "not sent" until the session is known again. Two sessions in one tab get nothing.

The checks, in order:

1. One running session has the name or the id, and the proof above shows the tab in which it runs.
2. The files of the tool say idle. When they give no state, as with `steer activity` off or with a Copilot in the middle of its log, the session gets nothing: a Codex at work shows the same empty input as an idle one. A Codex without a session file counts as idle, because Codex 0.180.0 writes that file only with the first message (seen on 2026-12-25). It counts as idle only while Codex holds no thread in that tab that STEER-IT cannot place, such as a thread with a helper beside it. A log that is missing for Copilot, that cannot be read, or whose last line is cut gives no state.
3. The tab is not in the scroll mode of tmux.
4. No dialog is on screen. STEER-IT looks for the markers of check 2 below from the input box down, or on the whole screen when no box is there. `dialog.py` looks for the known dialogs of each tool. A menu in the last 6 rows above the box, such as "enter select", counts too: a new Codex showed one above its open input on 2026-12-25.
5. The input box of the tool is on screen, between its two rules, and it is empty. Dim text is a suggestion of the tool and counts as empty.
6. The part below the box, for Codex and Copilot also the last 6 rows above it, and for Codex the title, show no work. This check runs only before the paste: a session that starts work after it still gets the Enter.

Then STEER-IT pastes the text as one bracketed paste, reads the screen until the box shows the text or the line that stands for a folded paste, and presses Enter once. When a dialog is on screen before Enter, it presses no Enter. The sender reads that the text stands unsent in that tab when the box still shows it, and otherwise that it may stand there.

### The time between the last read and Enter

The Herdr route has a gap of about 420 ms. A dialog that opens in that time, or another session that the pane shows then, gets the Enter. Herdr has no command that compares and types in one step. Measured again on 2026-12-25 with a scratch Herdr and Claude Code 2.1.358, 8 short and 3 long texts: 302 to 304 ms from the last read to the end of `herdr agent prompt`, and 309 to 322 ms from the start of the last `herdr agent list`. After it, STEER-IT reads the input until it is empty.

In the own engine the gap is closed inside tmux. Every command names the pane by its fixed tmux id. The command `if-shell -F` compares the scroll mode, the place of the cursor, the id and the process of the pane, the row and the exact text of the name above the box, and the rows of one line below the box and one line in it with the last read. The name is compared sign by sign, so `pear-1` is not `pear-21`. When the box shows no name, no row may have the form in which Claude Code 2.1.358 draws one: at least two line signs, the name, one line sign. A separator in old text, such as "─ Worked for 2m 05s ─────", does not have it. All plain words of that line, in their order, are the pattern, without the hidden address of a link, because tmux compares only what is on screen, and tmux names the first row that matches. A line counts only when no row above it matches too. When the part below the box holds words, one of its lines must count. Otherwise STEER-IT types nothing and presses no Enter, because it could not see that a dialog moved the screen. The same command then pastes or presses Enter. tmux runs both in one step, so nothing that it has drawn can come between them. When one of these changed, tmux does nothing, and STEER-IT proves, reads and checks again. The id of the session is in the files of the tool, and tmux cannot read them. So the proof of the id is the last thing before the last read of the screen, and not in the tmux command.

| Measured on 2026-12-25 with tmux 3.6 | Result |
| --- | --- |
| From the last read to the answer of tmux after Enter, 10 sends to a stand-in tool | 8.5 to 10.8 ms, of which tmux takes 4.2 to 5.2 ms. The proof ends directly before that read |
| The list of sessions of Claude Code 2.1.358 for that proof, 5 times | 110 to 134 ms |
| Whole `steer send` delivery to Claude Code 2.1.358, 3 lines and 20 lines | 246 ms and 219 ms |
| Whole delivery to Copilot 1.0.129, 3 lines and 20 lines | 446 ms and 478 ms |
| A second text while each of the two tools worked | refused, nothing typed |
| Real Codex | not tested, limit until 28 December; a stand-in took each text, and the reader of the input box ran on the recorded Codex screens |

Decision: this is enough. What stays open is the time in which a tool has decided to open a dialog and has not drawn it yet. No program outside the tool can see that. The tests open a dialog and type a letter after the last read, for each tool, and nothing reaches the tool.

### What each tool gets

The north star block of an order is private to Claude Code. A Codex or Copilot session gets the order without it, and the sender sees a note.

## Never answer a permission prompt

Rule of the principal: only the person answers a prompt, in that window. A typed delivery must never answer a permission prompt, a question dialog or a trust dialog in the receiving pane. `herdr agent prompt` types the text and then Enter, and Enter confirms the option that a dialog has selected. So option A must prove that the pane is at an empty input before it types, and it must refuse whenever it is not sure.

Facts, measured on 2026-12-11:

- Herdr decides the status of a pane with rules in a detection file per tool (`herdr agent explain PANE` names the rule and its evidence). For the STEER-IT pane the status `working` came from the terminal title, not from the screen.
- The Claude rules for `blocked` match screen text: "do you want to proceed?" with "1. Yes", "enter to confirm" or "enter to select" with "esc to cancel", and "requests your input" for MCP dialogs. The Codex rules match "Action Required" in the title, "Folder access" for the trust dialog, and "allow command?". The Copilot rules match a footer with "enter to select" or "enter to confirm". These are heuristics. A dialog that no rule knows reads as not blocked.
- `herdr pane read PANE --source visible` prints the visible screen as text. On the STEER-IT pane, the empty Claude input is one line that holds only `❯`, between two lines of `─`.

How A proves an empty input. STEER-IT delivers only when every check below passes. Any failure, any error and any screen that STEER-IT cannot read is a refusal. After a refusal, STEER-IT prints the order as it does today and writes the reason in the orders register.

1. Herdr reports `idle` or `done`.
2. STEER-IT reads the visible screen with `herdr pane read PANE --source visible`. The screen holds none of these markers, in any case: "esc to cancel", "enter to confirm", "enter to select", "enter to submit", "do you want to", "would you like to", "[y/n]", "allow command?", "action required", "folder access", "trust", "requests your input". The list comes from the Herdr rules above, and it is wider than they are.
3. The screen ends in the empty-input shape of that tool. For Claude: the last line that starts with `❯` holds nothing else, or only a suggestion drawn dim, and a line of `─` comes directly before it and after it. In a session with a name, the line before it holds that name, as in `──── pear ─`, and STEER-IT accepts only the name given in `--to` there. A new Claude session shows a suggestion such as `Try "how does cli.py work?"` after `❯`. As plain text it looks like typed text, so this check reads the screen with `--format ansi`: the suggestion is one run in dim (`ESC[2m`), and typed text is plain (measured by steerly-y1mtx, fixtures in `tests/fixtures/herdr/`). For Codex and Copilot the shape is not measured yet. Until build step 1 measures it in a scratch pane, STEER-IT refuses every delivery to Codex and Copilot.
4. STEER-IT reads the screen a second time, directly before it types. That read must show no marker of check 2, and both reads must be the same from the top down to the rule below the input. The lines below that rule are the status line, which changes on its own (cost, context), so STEER-IT does not compare them.
5. STEER-IT types only through `herdr agent prompt`, which refuses a blocked agent before it types. STEER-IT never sends keys: no Enter alone, no Esc, no arrow.

A dialog can still open between check 4 and the typed Enter. The time between them is one call: `herdr agent prompt` took about 420 ms from the call to its return in a scratch pane (steerly-y1mtx). The README names this risk.

A half-typed line. If the person has typed text after `❯`, check 3 fails, and STEER-IT refuses with "the input of PANE holds text; deliver it after the person sends or clears it". STEER-IT never clears, overwrites or adds to the input of the person, because the order and the person's words would become one message.

Tests, all with a fake `herdr` program that records every call:

| Case | Test |
| --- | --- |
| Empty Claude input, status idle | `test_delivers_only_at_an_empty_claude_input`: one `agent prompt` call |
| A permission prompt on screen while Herdr says idle | `test_refuses_a_permission_prompt_that_herdr_missed`: no `agent prompt` call, a register line |
| A question dialog, an MCP input dialog, a trust dialog | `test_refuses_each_dialog_marker`, one case for each marker in check 2 |
| Text after `❯` | `test_refuses_a_half_typed_line`: no call, and the input is unchanged |
| The two reads differ | `test_refuses_a_screen_that_changed` |
| `herdr pane read` fails or returns no input line | `test_refuses_an_unreadable_screen` |
| A Codex or Copilot pane | `test_refuses_codex_and_copilot_until_measured` |
| `agent_blocked` from Herdr | `test_an_agent_blocked_reply_is_a_refusal` |
| Any delivery | `test_never_sends_keys`: no `send-keys` and no `send-text` call |

The screens in these tests come from real screens. Build step 1 records them from a scratch pane that STEER-IT starts and closes. It also records a real permission prompt there, from a command that the scratch session asks to run.

## Recommendation

Option A, with today's printed text as the fallback. It reaches the open windows, it works for all three tools, and Herdr refuses a blocked agent before it types. Option B can follow as a second record if a closed session ever needs an order. Option C stays out.

How the recommendation can fail: the whole route rests on the status that Herdr reports. If the Codex or Copilot status proves wrong in the scratch pane test, A stays Claude-only until Herdr fixes it, and the build record must say so.

## Build order, after a decision

1. Measure the two open facts in a scratch pane that STEER-IT starts and closes. Record the screens of an empty input, a half-typed line and a permission prompt for each tool.
2. `herdr.py`: `agent(session)` returns the pane and the status, and `prompt(pane, text)` returns the Herdr result.
3. `send.py`: `--deliver`, the status rule, the fallback and the register line.
4. Tests with a fake `herdr` program for each status and each Herdr error.
5. The README and the part 2 rows of the meta-harness design.
