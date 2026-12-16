# steerly version 1

Record: steerly-y5ui5. Goal record: dev-texcu5. Epic: steerly-u1elm. Date: 2026-12-12.

This note holds the approved scope of steerly version 1 and its 5 success tests. The scope text, the success tests and the fixed rules come word for word from the goal record dev-texcu5, section "steerly version 1", approved 2026-12-05T13:01Z. Each success test then gets the command that checks it and its pass condition. The section "Gaps against docs/design.md" names where the design notes of this repository say something else. The approved text holds. The design notes are not changed here.

Terms used in this note:

- The cockpit is the interface in which the principal starts and sees the sessions and answers their prompts. Version 1 builds it as a terminal UI first.
- The server is the local steerly server for this user.
- A role is orchestrator, worker or overseer.

## In

- local steerly server for this user
- Claude Code driver
- roles orchestrator, worker, overseer
- terminal UI first
- the tracker as permanent memory and work tracker
- board view of goals and tasks
- permission prompts shown and answered in the cockpit
- sessions continue after UI close and reboot

Word for word: "local steerly server for this user; Claude Code driver; roles orchestrator, worker, overseer; terminal UI first; the tracker as permanent memory and work tracker; board view of goals and tasks; permission prompts shown and answered in the cockpit; sessions continue after UI close and reboot."

## Out

Word for word: "full Codex and Copilot control (versions 2 and 3), browser UI, remote access."

## Fixed

Word for word: "an answer to a permission prompt needs a step an agent of the same user cannot fake; rules, hooks and gates stay on; no machine path, user name or private rule in the product."

## The 5 success tests

Approved text: "Success tests, each measured:" Each test below starts with its approved text, word for word. A command that does not exist yet is the planned command. Its child record under steerly-u1elm builds it.

### Success test 1

Approved text: "The principal starts one orchestrator, two workers and one overseer from the cockpit and sees for each agent, role, goal, task, state and whether it waits for him."

Check: `steerly needs --json | jq -e '[.sessions[] | select(.role != null and .goal != null and .task != null and .state != null and .waits != null)] | length >= 4'`

Pass: after the principal started the four sessions from the cockpit, the command exits 0 and the cockpit shows the same five values for each of the four sessions.

State on 2026-12-16: does not pass yet. The run of the principal is open (record steerly-0q8gb0). The Check line passes: on 6 live sessions the jq printed true and exited 0. The cockpit started a real worker that claimed its record, reported it as its task and ran on after the cockpit closed. The cockpit could start no worker before steerly-ovbegd. steerly refused a second worker in the same project (record steerly-0q8gb0). `steerly watch` shows every live session, working ones too: in 4 reads against `claude agents --json`, none was missing (record steerly-uq8b7x). Not run: the start of the Orchestrator and of the Overseer from the cockpit, and two workers in two projects at the same time. Claude Code starts no background session in a folder that a person has not trusted yet, so each project folder needs that trust once.

How the cockpit starts sessions: in `steerly watch`, `s`, then `o` starts the Orchestrator, `w` a worker and `v` the Overseer. For a worker and the Overseer it asks for the record id the session works on. A worker is told to claim that record and report it with `steerly state set --item`, and the Overseer only to report it; a refused claim is reported as needs-you, with no other record taken. Without a record id, a new worker or Overseer has task null until it claims or reports one. An orchestrator session that reports no task and holds no claim gets the one active orchestration record as its task.

Goal metric it moves: 6, human time per accepted task (dev-texcu5, Requirements of the measure).

### Success test 2

Approved text: "The principal closes and reopens the UI; every session still runs."

Check: `steerly needs --json | jq -S '[.sessions[] | {id, state}] | sort_by(.id)'`

Pass: the output before the principal closes the UI and the output after the principal reopens it have the same session ids, and no state is `stopped`.

State on 2026-12-16: passes in a scripted run (record steerly-0q8gb0). A script opened the real `steerly watch` in a terminal and closed it, once with `q` and once by closing the terminal. Before and after, the Check line gave the same 6 session ids, and no state was `stopped`. Not run: the same steps by the principal.

Goal metric it moves: 5, completion rate (dev-texcu5, Requirements of the measure).

### Success test 3

Approved text: "After the server stops and starts, each session continues or shows "needs resume" with its task, with no manual tmux or herdr step."

Check: `steerly needs --json > before.json && steerly server stop`, then the event that stops sessions, then `steerly server start && sleep 15 && steerly needs --json > after.json && python3 scripts/restart_check.py before.json after.json`

Pass: `scripts/restart_check.py` exits 0, and the person typed no tmux or herdr command between the stop and the check. The script compares the two reads by session id. A session whose pid changed counts as continuing when it has the same session id and the same task, and the task is not empty. A session in the state `stopped` counts when it shows "needs resume" with its task. A session that had a task and is gone, or a task that is lost or changed, fails the check with exit 1. When a session that had no task is gone, the script exits 3 with "NOT TESTED", which is not a pass. When no session stopped between the two reads, it also exits 3 with "NOT TESTED".

State on 2026-12-16: passes on probe runs with a stopped process (records steerly-0q8gb0 and steerly-cimxt0). The probes were background Claude Code sessions with a task saved by `steerly state set`, and a signal ended their process.

- A session that waited on a question: Claude Code started it again by itself, with the same session id, a new pid and its task. On 2026-12-13, `scripts/restart_check.py` exited 0 for such a session (record steerly-u1elm.82785). On 2026-12-16, it printed "ok" for the session, but the whole check exited 1, because a one-shot session of another project ended between the two reads.
- An idle session: it stays stopped. `steerly needs --json` shows it with "needs resume" and its task, and `scripts/restart_check.py` exits 0. The command in `resume_with` opened it again with the same session id and task.
- A session that a person ends with `steerly stop` leaves the list.

Limits of test 3:

- `scripts/restart_check.py` cannot tell a lost session from one that ended normally when the session had no task. It prints "not judged" for it and exits 3, so run the check when no one-shot session runs (record steerly-u66f78).
- Claude Code keeps no list entry for an ended session in a person's own terminal. Such a session cannot show "needs resume".
- An idle session shows "needs resume" only for a task saved with `steerly state set --item`. A tracker claim alone is not enough.
- After `claude stop`, an idle session with a saved task shows "needs resume" until a person removes it.
- The event in these runs was the end of one process. A restart of the computer with live sessions is not run for this test.

Controls on 2026-12-13 (record steerly-u1elm.82785): when the task was cleared, the script exited 1; when the session was replaced by a new one with the same name and task, the script exited 1, because the session id was gone; two reads with no stop gave exit 3, "NOT TESTED".

Goal metric it moves: 5, completion rate (dev-texcu5, Requirements of the measure).

### Success test 4

Approved text: "A Claude Code permission prompt shows in the cockpit within 5 seconds with session, tool and exact command; the principal answers it there; an agent cannot answer it."

Check: `steerly prompts --json --since START | jq -e '.[] | select(.session != "" and .tool != "" and .command != "" and (.shown_at - .asked_at) <= 5)'`

Pass: the jq command exits 0, the principal's answer in the cockpit lets the session go on, and `steerly answer ID --allow`, run from an agent session, exits non-zero and leaves the prompt open.

State on 2026-12-16: does not pass yet. Only the answer with the phone is open (record steerly-0q8gb0). With a real background Claude Code session and `steerly watch` open, the prompt showed 0.04 seconds after it was asked, with session, tool `Bash` and the exact command, and the jq exited 0. When `steerly watch` starts after the prompt, `shown_at` is the time it first drew the prompt, so the check needs `steerly watch` open first. `steerly answer ID --allow` exits 1 for every caller and leaves the prompt open. The gate hook runs from a file given to `claude --settings`: the passkey page showed the call 6 seconds after the session was started, and the call was denied when nobody answered. The Claude Code settings of the user run the gate in shadow mode only: it logs and blocks nothing (records steerly-0q8gb0 and steerly-q2c9pb). The passkey page lists the open calls, registers a passkey and answers a call with it (steerly-74w04p, steerly-ep08v0, steerly-k0j89r). Not run: the registration and the answer with the principal's phone on this page.

Limit of test 4 in version 1 (principal decision of 2026-12-13, option B): "an agent cannot answer it" holds for agents that make mistakes. It does not hold against an agent that attacks the input of the gate hook under the same OS user: such a process can replace the call that the person signs (docs/design.md, precondition 5). Version 1 does not run agents under a second OS user, because that makes the install harder and steerly does not run on Linux only. The hardening is record steerly-tpsxfi, for a later version, and it must work on Windows and macOS too.

Second limit of test 4 in version 1: the passkey page is not tested on macOS (Safari, Touch ID, iCloud Keychain) or in a Linux desktop browser, because no such computer is here. Passkeys with the principal's phone ran live only from a browser on Windows (spikes D2 and D3). Firefox on Linux has no hybrid transport, so there it works only with a USB security key (sourced: research on steerly-p565br). These runs have their own record, steerly-0kgg2w, for after version 1.

Goal metric it moves: 3, escaped defects (dev-texcu5, Requirements of the measure).

### Success test 5

Approved text: "Goals, tasks and decisions survive any restart because they are in the tracker."

Check: `for r in GOAL TASK DECISION; do basicly tracker show "$r" | jq -S '{record, status, title: .fields.title, acceptance: .fields.acceptance_criteria}'; done`

Pass: the output before a restart (of the steerly server and of the computer) and the output after it are the same, byte for byte.

State on 2026-12-16: passes for a restart of the steerly server, of the tracker server and of the computer. On 2026-12-16, in a scratch workspace with a goal, a decision and a task, the output before and after a restart of the steerly server was the same, byte for byte (12104 bytes), and a control with one change differed (record steerly-0q8gb0). The computer restart passed on 2026-12-13, below.

Test 5 result (2026-12-12, record steerly-u1elm.36660): pass for a restart of the tracker server; the computer restart is not run yet. In a new scratch folder with its own ledger (prefix `probe`, no vault), the kit CLI wrote one task record titled "orchestration-record: probe" with a goal comment "[goal 2026-12-12 probe]" and a decision comment "[decision ...]", the two forms that steerly reads (`src/steerly/brief.py`, `src/steerly/decision.py`), and one task record. The check was wider than the Check line above, because that jq keeps no comments, and goals and decisions are comments. Commands, each output hashed with sha256: `basicly tracker show ID --view full` and `--view history` for both records, `steerly brief ID --ledger .` up to its sessions list, `curl /api/v1/records/ID` through `basicly-tracker serve .basicly/ledger --port 18765`, and the ledger files. Restart: `kill` of the server processes; after it no server process ran and HTTP gave no answer; then a new server started. Output: all 8 hashes after the restart were equal to the 8 before. Controls: two reads before the restart were equal; one more comment changed 4 of the hashes, so the compare sees a lost comment; the live steerly ledger was unchanged. Not covered: a computer restart, which needs the principal and a folder that a reboot does not clear, and a restart of the Claude Code session that ran the test. The scratch folder was deleted.

Test 5 computer restart result (2026-12-13, record steerly-u1elm.36660): pass. Before the restart, a scratch folder outside the repository held its own ledger (prefix `probe`, no vault) with the orchestration record probe-0nbp and the task record probe-5748, written the same way as in the run above. Its read script wrote 6 sha256 hashes: `basicly tracker show ID --view full` and `--view history` for both records, `steerly brief probe-0nbp` up to its sessions list, and the ledger files. It also saved the boot id from `/proc/sys/kernel/random/boot_id`. A new boot id proves that the Linux kernel started again. On this computer steerly runs in WSL 2. The principal restarted the computer and ran the check script on 2026-12-13 at about 09:46 UTC. Output: exit 0, PASS, boot id 27aca017-2b7a-4c57-b9ae-6bf27dc49a72 before and 2e91c172-21c9-437a-b325-6ecdc3ebfeba after, 6 of 6 hashes equal. The check script exits 3 with "NOT RUN" when the boot id is the same, so a pass without a restart is not possible. The scratch folder was deleted after this result was written.

Goal metric it moves: 1, accepted task (dev-texcu5, Requirements of the measure).

### The 5 tests in one line each

The epic steerly-u1elm holds these lines as its acceptance criteria, word for word.

- Success test 1: The principal starts one orchestrator, two workers and one overseer from the cockpit and sees for each agent, role, goal, task, state and whether it waits for him. Check: `steerly needs --json | jq -e '[.sessions[] | select(.role != null and .goal != null and .task != null and .state != null and .waits != null)] | length >= 4'`. Pass: after the principal started the four sessions from the cockpit, the command exits 0 and the cockpit shows the same five values for each of the four sessions.
- Success test 2: The principal closes and reopens the UI; every session still runs. Check: `steerly needs --json | jq -S '[.sessions[] | {id, state}] | sort_by(.id)'`. Pass: the output before the principal closes the UI and the output after the principal reopens it have the same session ids, and no state is `stopped`.
- Success test 3: After the server stops and starts, each session continues or shows "needs resume" with its task, with no manual tmux or herdr step. Check: `steerly needs --json > before.json && steerly server stop`, then the event that stops sessions, then `steerly server start && sleep 15 && steerly needs --json > after.json && python3 scripts/restart_check.py before.json after.json`. Pass: `scripts/restart_check.py` exits 0, and the person typed no tmux or herdr command between the stop and the check. The script compares the two reads by session id. A session whose pid changed counts as continuing when it has the same session id and the same task, and the task is not empty. A session in the state `stopped` counts when it shows "needs resume" with its task. A session that had a task and is gone, or a task that is lost or changed, fails the check with exit 1. When a session that had no task is gone, the script exits 3 with "NOT TESTED", which is not a pass. When no session stopped between the two reads, it also exits 3 with "NOT TESTED".
- Success test 4: A Claude Code permission prompt shows in the cockpit within 5 seconds with session, tool and exact command; the principal answers it there; an agent cannot answer it. Check: `steerly prompts --json --since START | jq -e '.[] | select(.session != "" and .tool != "" and .command != "" and (.shown_at - .asked_at) <= 5)'`. Pass: the jq command exits 0, the principal's answer in the cockpit lets the session go on, and `steerly answer ID --allow`, run from an agent session, exits non-zero and leaves the prompt open.
- Success test 5: Goals, tasks and decisions survive any restart because they are in the tracker. Check: `for r in GOAL TASK DECISION; do basicly tracker show "$r" | jq -S '{record, status, title: .fields.title, acceptance: .fields.acceptance_criteria}'; done`. Pass: the output before a restart (of the steerly server and of the computer) and the output after it are the same, byte for byte.

## Gaps against docs/design.md

The approved scope holds. Each gap below is a place where `docs/design.md` or `docs/design/metaharness.md` (2026-12-10) says something else. A gap is closed by a child record of steerly-u1elm, or by a decision of the principal. This note does not change the design notes.

1. **Server.** In: "local steerly server for this user". Success test 3 stops and starts it. `docs/design.md` says: "steerly itself has no server and no socket in this version", and "A server of steerly comes only when a tool needs one. Then it takes a lock before it starts, and its socket is for this user only." The approved scope is that need. The lock and the socket for this user only stay as conditions.
2. **Answering permission prompts.** In: "permission prompts shown and answered in the cockpit". Success test 4 answers one there. `docs/design.md`, section "A guard for answering prompts from outside", says: "steerly shows permission requests. It does not answer them", and an answer needs a step that only a person can do, with none built or tested. Fixed says the same: "an answer to a permission prompt needs a step an agent of the same user cannot fake". So success test 4 needs that step first. It is its own child record of steerly-u1elm. The design note recommends a passkey on a phone.
3. **Permanent memory.** In: "the tracker as permanent memory and work tracker". `docs/design/metaharness.md` part 3 makes `steerly facts` the shared memory and says "The memory is not the tracker". Part 5 keeps the tracker outside steerly, used as a consumer. Success test 5 holds either way, because it reads the tracker through `basicly tracker show`. Which store is "the memory" of version 1 is a wording gap.
4. **Roles.** In: "roles orchestrator, worker, overseer". Success test 1 starts two workers and one overseer from the cockpit. The README and `docs/design/metaharness.md` part 1 say that `--role overseer` and `--role worker` start only with `orch start`, and steerly refuses them.
5. **Cockpit and board view.** In: "terminal UI first" and "board view of goals and tasks". `docs/design.md` has a view plugin contract with three views: text, JSON and the watch list. None of them starts a session, shows a goal or a task, or shows a board.
6. **Codex and Copilot.** Out: "full Codex and Copilot control (versions 2 and 3)". steerly already starts, shows and stops Codex and Copilot sessions inside bubblewrap (`docs/design.md`). This is less than full control, so it is no conflict. It is listed so that version 1 work does not grow it.

## How this can fail

- Success tests 1, 2 and 4 need the principal. Test 1 needs the start of four sessions from the cockpit, test 2 needs the principal to close and reopen it, and test 4 needs an answer with the phone. The runs so far used scripts up to that point.
- Success test 4 depends on gap 2. If no step that only a person can do can be built, the test cannot pass, and the principal decides.
- Success test 5 needs a restart of the computer. A run in CI cannot do that, so a person runs it.
