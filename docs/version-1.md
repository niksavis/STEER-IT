# STEER-IT version 1

Record: steerly-y5ui5. Goal record: dev-texcu5. Epic: steerly-u1elm. Date: 2026-12-12.

This note holds the approved scope of STEER-IT version 1 and its 5 success tests. The scope text, the success tests and the fixed rules come word for word from the goal record dev-texcu5, section "steer-it version 1", approved 2026-12-05T13:01Z. Each success test then gets the command that checks it and its pass condition. The section "Gaps against docs/design.md" names where the design notes of this repository say something else. The approved text holds. The design notes are not changed here.

Terms used in this note:

- The cockpit is the interface in which the principal starts and sees the sessions and answers their prompts. Version 1 builds it as a terminal UI first.
- The server is the local STEER-IT server for this user.
- A role is orchestrator, worker or overseer.

## In

- local STEER-IT server for this user
- Claude Code driver
- roles orchestrator, worker, overseer
- terminal UI first
- the tracker as permanent memory and work tracker
- board view of goals and tasks
- permission prompts shown and answered in the cockpit
- sessions continue after UI close and reboot

Word for word: "local steer-it server for this user; Claude Code driver; roles orchestrator, worker, overseer; terminal UI first; the tracker as permanent memory and work tracker; board view of goals and tasks; permission prompts shown and answered in the cockpit; sessions continue after UI close and reboot."

## Out

Word for word: "full Codex and Copilot control (versions 2 and 3), browser UI, remote access."

## Fixed

Word for word: "an answer to a permission prompt needs a step an agent of the same user cannot fake; rules, hooks and gates stay on; no machine path, user name or private rule in the product."

## The 5 success tests

Approved text: "Success tests, each measured:" Each test below starts with its approved text, word for word. A command that does not exist yet is the planned command. Its child record under steerly-u1elm builds it.

### Success test 1

Approved text: "The principal starts one orchestrator, two workers and one overseer from the cockpit and sees for each agent, role, goal, task, state and whether it waits for him."

Check: `steer-it needs --json | jq -e '[.sessions[] | select(.role != null and .goal != null and .task != null and .state != null and .waits != null)] | length >= 4'`

Pass: after the principal started the four sessions from the cockpit, the command exits 0 and the cockpit shows the same five values for each of the four sessions.

State on 2026-12-16: passes (records steerly-0q8gb0 and steerly-ueevhv). The principal started the Orchestrator, the Overseer and one worker in each of two projects from `steer-it watch`, once, on main 3253676. The same four sessions were read again after the update to main 5954668: 15 reads from 18:56:02 to 19:00:46 UTC showed role, goal, task, state and waits for all four, and the Check line exited 0 each time. At 19:04:17 UTC `steer-it watch` showed the same five values as the JSON output for the four: one worker under WAITS FOR YOU, one under WORKS, and the Orchestrator and the Overseer under IDLE. Before the update, the four were complete in three reads, and then one worker moved into a git worktree and lost its goal (fixed by steerly-ueevhv).

Limits of test 1:

- STEER-IT allows one live worker in each project, so two workers need two projects.
- Claude Code starts no background session in a folder that a person has not trusted yet, so each project folder needs that trust once.
- The principal used a card that named each key. The main screen names only `q`, and the principal calls its use hard (record steerly-jfdyp7).

How the cockpit starts sessions: in `steer-it watch`, `s` opens the New session panel. Enter starts Claude Code as a worker in the project that the person used last: the one of the last Enter in the panel. The selected row does not change that, because the cockpit also selects a row by itself. `last_project.py` keeps the project for each workspace in `last-projects.json` in the state folder. A start as Orchestrator or Overseer, and a session that an agent starts, change nothing. Before the first use it is the project around the folder in which STEER-IT started, then the project of the selected row, and then the first of the list. The session gets the folder name, or that name with `-2`, `-3` when a live session holds it. Tab moves between the fields Folder, Tool, Name and First message, and a line under them says what will run or why it cannot. Ctrl+R shows Role and Record: worker, overseer or orchestrator, and the record id the session works on. The panel runs the role check of `steer start` before the start. Enter does not wait for the check: the line says that the session starts when the check ends, and Esc cancels that start. While the start is refused, the keys offer no Enter. When the folder already has a live worker, the line names it and Enter opens that session. Pasted text goes into the field that has focus as one line, and the cockpit takes no key from it. Keys that arrive in the same read as a start are dropped. `x` or Delete asks before `steer stop` ends the selected session, and the question names the job of the Overseer and the Orchestrator. A `y` counts only after the question was on screen for 0.4 seconds, only for the same session, and only within 30 seconds. An earlier `y` asks for a second one. For 2 seconds after the question expires or is cancelled, `y` and `n` change nothing. The question whether STEER-IT may read the session files is not shown while another question or the New session panel is open. Only `a` turns the reading on, and `n` saves the no; `y`, Enter and pasted text never change the setting. The Overseer and the Orchestrator start at the workspace root with their fixed names. A worker is told to claim that record and report it with `steer-it state set --item`, and the Overseer only to report it; a refused claim is reported as needs-you, with no other record taken. Without a record id, a new worker or Overseer has task null until it claims or reports one. An orchestrator session that reports no task and holds no claim gets the one active orchestration record as its task.

Goal metric it moves: 6, human time per accepted task (dev-texcu5, Requirements of the measure).

### Success test 2

Approved text: "The principal closes and reopens the UI; every session still runs."

Check: `steer-it needs --json | jq -S '[.sessions[] | {id, state}] | sort_by(.id)'`

Pass: the output before the principal closes the UI and the output after the principal reopens it have the same session ids, and no state is `stopped`.

State on 2026-12-16: passes (record steerly-0q8gb0). The principal closed `steer-it watch` with `q` and opened it again at 18:17:56 UTC. The reads from 18:17:04 to 18:19:02 UTC had the same 7 session ids, and no state was `stopped`. Before that, a script closed the real `steer-it watch` once with `q` and once by closing the terminal, with the same result on 6 sessions.

Goal metric it moves: 5, completion rate (dev-texcu5, Requirements of the measure).

### Success test 3

Approved text: "After the server stops and starts, each session continues or shows "needs resume" with its task, with no manual tmux or herdr step."

Check: `steer-it needs --json > before.json && steer-it server stop`, then the event that stops sessions, then `steer-it server start && sleep 15 && steer-it needs --json > after.json && python3 scripts/restart_check.py before.json after.json`

Pass: `scripts/restart_check.py` exits 0, and the person typed no tmux or herdr command between the stop and the check. The script compares the two reads by session id. A session whose pid changed counts as continuing when it has the same session id and the same task, and the task is not empty. A session in the state `stopped` counts when it shows "needs resume" with its task. A session that had a task and is gone, or a task that is lost or changed, fails the check with exit 1. When a session that had no task is gone, the script exits 3 with "NOT TESTED", which is not a pass. When no session stopped between the two reads, it also exits 3 with "NOT TESTED".

State on 2026-12-16: passes on probe runs with a stopped process (records steerly-0q8gb0 and steerly-cimxt0). The probes were background Claude Code sessions with a task saved by `steer-it state set`, and a signal ended their process. In the full run on main 3253676 at 16:48 UTC, two probes ended between `steer-it server stop` and `steer-it server start`. One continued with its task and a new pid, and one showed "needs resume" with its task. `scripts/restart_check.py` exited 0 with PASS, and the 6 other live sessions kept their pid.

- A session that waited on a question: Claude Code started it again by itself, with the same session id, a new pid and its task. On 2026-12-13, `scripts/restart_check.py` exited 0 for such a session (record steerly-u1elm.82785). On 2026-12-16, it printed "ok" for the session, but the whole check exited 1, because a one-shot session of another project ended between the two reads.
- An idle session: it stays stopped. `steer-it needs --json` shows it with "needs resume" and its task, and `scripts/restart_check.py` exits 0. The command in `resume_with` opened it again with the same session id and task.
- A session that a person ends with `steer-it stop` leaves the list.

Limits of test 3:

- `scripts/restart_check.py` cannot tell a lost session from one that ended normally when the session had no task. It prints "not judged" for it and exits 3, so run the check when no one-shot session runs (record steerly-u66f78).
- Claude Code keeps no list entry for an ended session in a person's own terminal. Such a session cannot show "needs resume".
- An idle session shows "needs resume" only for a task saved with `steer-it state set --item`. A tracker claim alone is not enough.
- After `claude stop`, an idle session with a saved task shows "needs resume" until a person removes it.
- The event in these runs was the end of one process. A restart of the computer with live sessions is not run for this test.

Controls on 2026-12-13 (record steerly-u1elm.82785): when the task was cleared, the script exited 1; when the session was replaced by a new one with the same name and task, the script exited 1, because the session id was gone; two reads with no stop gave exit 3, "NOT TESTED".

Goal metric it moves: 5, completion rate (dev-texcu5, Requirements of the measure).

### Success test 4

Approved text: "A Claude Code permission prompt shows in the cockpit within 5 seconds with session, tool and exact command; the principal answers it there; an agent cannot answer it."

Check: `steer-it prompts --json --since START | jq -e '.[] | select(.session != "" and .tool != "" and .command != "" and (.shown_at - .asked_at) <= 5)'`

Pass: the jq command exits 0, the principal's answer in the cockpit lets the session go on, and `steer-it answer ID --allow`, run from an agent session, exits non-zero and leaves the prompt open.

Principal decision of 2026-12-16 for version 1: test 4 may pass when `steer-it watch` shows the prompt and the principal answers it on the local passkey page with the phone.

State on 2026-12-16: passes (records steerly-0q8gb0 and steerly-doljm4). On main d310b63, with a real Claude Code session, the gate hook held the call `echo steer-it-phone-ok`. `steer-it watch` showed the session, the tool `Bash` and the exact command 1.09 seconds after the call was asked, and the jq exited 0. `steer-it answer ID --allow`, run from an agent session, exited 1 and left the call open. The principal allowed the call on the page with the phone passkey 59 seconds after it was asked, and the command then ran.

How test 4 runs: the gate hook comes from a file given to `claude --settings`. The Claude Code settings of the user run the gate in shadow mode only: it logs and blocks nothing (record steerly-0q8gb0). When `steer-it watch` starts after the prompt, `shown_at` is the time it first drew the prompt, so the check needs `steer-it watch` open first. At the registration, Windows offered its PIN first and made a passkey on the computer, so the principal removed it in Windows and picked the phone. Its stored file in STEER-IT was deleted by hand, because STEER-IT has no command for that (record steerly-wxd2d1).

Limit of test 4 in version 1 (principal decision of 2026-12-13, option B): "an agent cannot answer it" holds for agents that make mistakes. It does not hold against an agent that attacks the input of the gate hook under the same OS user: such a process can replace the call that the person signs (docs/design.md, precondition 5). Version 1 does not run agents under a second OS user, because that makes the install harder and STEER-IT does not run on Linux only. The hardening is record steerly-tpsxfi, for a later version, and it must work on Windows and macOS too.

Second limit of test 4 in version 1: the passkey page is not tested on macOS (Safari, Touch ID, iCloud Keychain) or in a Linux desktop browser, because no such computer is here. Passkeys with the principal's phone ran live only from a browser on Windows (spikes D2 and D3). Firefox on Linux has no hybrid transport, so there it works only with a USB security key (sourced: research on steerly-p565br). These runs have their own record, steerly-0kgg2w, for after version 1.

Goal metric it moves: 3, escaped defects (dev-texcu5, Requirements of the measure).

### Success test 5

Approved text: "Goals, tasks and decisions survive any restart because they are in the tracker."

Check: `for r in GOAL TASK DECISION; do basicly tracker show "$r" | jq -S '{record, status, title: .fields.title, acceptance: .fields.acceptance_criteria}'; done`

Pass: the output before a restart (of the STEER-IT server and of the computer) and the output after it are the same, byte for byte.

State on 2026-12-16: passes for a restart of the STEER-IT server, of the tracker server and of the computer. On 2026-12-16, in a scratch workspace with a goal, a decision and a task, the output before and after a restart of the STEER-IT server was the same, byte for byte (12104 bytes), and a control with one change differed (record steerly-0q8gb0). The computer restart passed on 2026-12-13, below.

Test 5 result (2026-12-12, record steerly-u1elm.36660): pass for a restart of the tracker server; the computer restart is not run yet. In a new scratch folder with its own ledger (prefix `probe`, no vault), the kit CLI wrote one task record titled "orchestration-record: probe" with a goal comment "[goal 2026-12-12 probe]" and a decision comment "[decision ...]", the two forms that STEER-IT reads (`src/steer_it/brief.py`, `src/steer_it/decision.py`), and one task record. The check was wider than the Check line above, because that jq keeps no comments, and goals and decisions are comments. Commands, each output hashed with sha256: `basicly tracker show ID --view full` and `--view history` for both records, `steer-it brief ID --ledger .` up to its sessions list, `curl /api/v1/records/ID` through `basicly-tracker serve .basicly/ledger --port 18765`, and the ledger files. Restart: `kill` of the server processes; after it no server process ran and HTTP gave no answer; then a new server started. Output: all 8 hashes after the restart were equal to the 8 before. Controls: two reads before the restart were equal; one more comment changed 4 of the hashes, so the compare sees a lost comment; the live STEER-IT ledger was unchanged. Not covered: a computer restart, which needs the principal and a folder that a reboot does not clear, and a restart of the Claude Code session that ran the test. The scratch folder was deleted.

Test 5 computer restart result (2026-12-13, record steerly-u1elm.36660): pass. Before the restart, a scratch folder outside the repository held its own ledger (prefix `probe`, no vault) with the orchestration record probe-0nbp and the task record probe-5748, written the same way as in the run above. Its read script wrote 6 sha256 hashes: `basicly tracker show ID --view full` and `--view history` for both records, `steer-it brief probe-0nbp` up to its sessions list, and the ledger files. It also saved the boot id from `/proc/sys/kernel/random/boot_id`. A new boot id proves that the Linux kernel started again. On this computer STEER-IT runs in WSL 2. The principal restarted the computer and ran the check script on 2026-12-13 at about 09:46 UTC. Output: exit 0, PASS, boot id 27aca017-2b7a-4c57-b9ae-6bf27dc49a72 before and 2e91c172-21c9-437a-b325-6ecdc3ebfeba after, 6 of 6 hashes equal. The check script exits 3 with "NOT RUN" when the boot id is the same, so a pass without a restart is not possible. The scratch folder was deleted after this result was written.

Goal metric it moves: 1, accepted task (dev-texcu5, Requirements of the measure).

### The 5 tests in one line each

The epic steerly-u1elm holds these lines as its acceptance criteria, word for word.

- Success test 1: The principal starts one orchestrator, two workers and one overseer from the cockpit and sees for each agent, role, goal, task, state and whether it waits for him. Check: `steer-it needs --json | jq -e '[.sessions[] | select(.role != null and .goal != null and .task != null and .state != null and .waits != null)] | length >= 4'`. Pass: after the principal started the four sessions from the cockpit, the command exits 0 and the cockpit shows the same five values for each of the four sessions.
- Success test 2: The principal closes and reopens the UI; every session still runs. Check: `steer-it needs --json | jq -S '[.sessions[] | {id, state}] | sort_by(.id)'`. Pass: the output before the principal closes the UI and the output after the principal reopens it have the same session ids, and no state is `stopped`.
- Success test 3: After the server stops and starts, each session continues or shows "needs resume" with its task, with no manual tmux or herdr step. Check: `steer-it needs --json > before.json && steer-it server stop`, then the event that stops sessions, then `steer-it server start && sleep 15 && steer-it needs --json > after.json && python3 scripts/restart_check.py before.json after.json`. Pass: `scripts/restart_check.py` exits 0, and the person typed no tmux or herdr command between the stop and the check. The script compares the two reads by session id. A session whose pid changed counts as continuing when it has the same session id and the same task, and the task is not empty. A session in the state `stopped` counts when it shows "needs resume" with its task. A session that had a task and is gone, or a task that is lost or changed, fails the check with exit 1. When a session that had no task is gone, the script exits 3 with "NOT TESTED", which is not a pass. When no session stopped between the two reads, it also exits 3 with "NOT TESTED".
- Success test 4: A Claude Code permission prompt shows in the cockpit within 5 seconds with session, tool and exact command; the principal answers it there; an agent cannot answer it. Check: `steer-it prompts --json --since START | jq -e '.[] | select(.session != "" and .tool != "" and .command != "" and (.shown_at - .asked_at) <= 5)'`. Pass: the jq command exits 0, the principal's answer in the cockpit lets the session go on, and `steer-it answer ID --allow`, run from an agent session, exits non-zero and leaves the prompt open.
- Success test 5: Goals, tasks and decisions survive any restart because they are in the tracker. Check: `for r in GOAL TASK DECISION; do basicly tracker show "$r" | jq -S '{record, status, title: .fields.title, acceptance: .fields.acceptance_criteria}'; done`. Pass: the output before a restart (of the STEER-IT server and of the computer) and the output after it are the same, byte for byte.

## Gaps against docs/design.md

The approved scope holds. Each gap below is a place where `docs/design.md` or `docs/design/metaharness.md` (2026-12-10) says something else. A gap is closed by a child record of steerly-u1elm, or by a decision of the principal. This note does not change the design notes.

1. **Server.** In: "local steer-it server for this user". Success test 3 stops and starts it. `docs/design.md` says: "STEER-IT itself has no server and no socket in this version", and "A server of STEER-IT comes only when a tool needs one. Then it takes a lock before it starts, and its socket is for this user only." The approved scope is that need. The lock and the socket for this user only stay as conditions.
2. **Answering permission prompts.** In: "permission prompts shown and answered in the cockpit". Success test 4 answers one there. `docs/design.md`, section "A guard for answering prompts from outside", says: "STEER-IT shows permission requests. It does not answer them", and an answer needs a step that only a person can do, with none built or tested. Fixed says the same: "an answer to a permission prompt needs a step an agent of the same user cannot fake". So success test 4 needs that step first. It is its own child record of steerly-u1elm. The design note recommends a passkey on a phone.
3. **Permanent memory.** In: "the tracker as permanent memory and work tracker". `docs/design/metaharness.md` part 3 makes `steer-it facts` the shared memory and says "The memory is not the tracker". Part 5 keeps the tracker outside STEER-IT, used as a consumer. Success test 5 holds either way, because it reads the tracker through `basicly tracker show`. Which store is "the memory" of version 1 is a wording gap.
4. **Roles.** In: "roles orchestrator, worker, overseer". Success test 1 starts two workers and one overseer from the cockpit. The README and `docs/design/metaharness.md` part 1 say that `--role overseer` and `--role worker` start only with `orch start`, and STEER-IT refuses them.
5. **Cockpit and board view.** In: "terminal UI first" and "board view of goals and tasks". `docs/design.md` has a view plugin contract with three views: text, JSON and the watch list. None of them starts a session, shows a goal or a task, or shows a board.
6. **Codex and Copilot.** Out: "full Codex and Copilot control (versions 2 and 3)". STEER-IT already starts, shows and stops Codex and Copilot sessions inside bubblewrap (`docs/design.md`). This is less than full control, so it is no conflict. It is listed so that version 1 work does not grow it.

## How this can fail

- Success tests 1, 2 and 4 need the principal. Test 1 needs the start of four sessions from the cockpit, test 2 needs the principal to close and reopen it, and test 4 needs an answer with the phone. The principal ran all three on 2026-12-16. A later change needs such a run again.
- Success test 4 depends on gap 2. If no step that only a person can do can be built, the test cannot pass, and the principal decides.
- Success test 5 needs a restart of the computer. A run in CI cannot do that, so a person runs it.
