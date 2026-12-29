# STEER-IT as the meta-harness

Record: steerly-cfoj4. Status: design, no code. Date: 2026-12-10.

The goal: STEER-IT becomes the orchestrator and overseer that steers many sessions of Claude Code, Codex and Copilot, and it gives them a persistent memory that every agent can share and use. This note says what moves into STEER-IT, how STEER-IT steers each vendor, how the shared memory works, how private content stays away from Codex and Copilot sessions, and how STEER-IT uses the work tracker.

An example of the goal, in development: “Two clicks on Pay must produce one charge.”

1. You pick a tool to act as Orchestrator. It assigns the button fix to one worker and the payment retry to another.
2. If a worker reaches its limit, a replacement gets the failing test, the changes and the next step from the shared tracker.
3. An independent Overseer checks both fixes and tries the original double click. You see the evidence and decide whether to ship.

Terms used in this note:

- Private content is the workspace folders `.basicly-local` and `.orchestrator`, the private facts of STEER-IT, and the private memory store of part 3.
- The wall is the bubblewrap command that STEER-IT puts around a Codex or Copilot session (`wall.around`).
- State "built" means the code is on main. State "design" means this note proposes it.

Each part has a "Builds on" line with the existing code, and a "Privacy" line with the control that keeps private content away from a Codex or Copilot session.

## Sources

- STEER-IT code on main at c4a9b6c: `src/steer_it/` and `docs/design.md`.
- The workspace `orch` command (`.scripts/orch`), read only, through `orch --help` and the help of each command group.
- The tools on this computer, 2026-12-10: Claude Code 2.1.341, codex-cli 0.175.0, GitHub Copilot CLI 1.0.124, basicly tracker with contract v1 (`basicly tracker --help`).
- The privacy probe of 2026-12-10 and its fix steerly-d05ai.

## Part 1: what moves from orch into STEER-IT

Builds on: `src/steer_it/control.py` (start, attach, stop and the event log), `src/steer_it/needs.py` (the state of every session), `src/steer_it/lifecycle.py` (session records and their undo), and the `orch` groups named below.

Rule: a command moves into STEER-IT when it steers a session or reads its state, and it works the same way for every vendor. A command stays in the workspace when it changes the settings of a person or a tool, deletes data, hands a step to the person, or needs the private workspace folders to work.

The state of a moved command lives in the STEER-IT state folder (`$XDG_STATE_HOME/steer-it`). The wall already hides that folder from Codex and Copilot sessions.

| orch command | Decision | STEER-IT command or reason | State |
| --- | --- | --- | --- |
| `brief` | moves | `steer-it brief RECORD`: the last handover, the owner items and the sessions, cut to a size limit. The record id is an argument. | built: `brief.py` (PR 57) |
| `send --order`, `relay send` | moves | `steer-it send --order` checks the order with the ten controls of `orch send --order` and prints it (built, steerly-vseug.97606). With `--deliver` it types the order into an idle Claude pane through Herdr, after the checks of [send-delivery.md](send-delivery.md) (steerly-ypesc). Delivery to Codex and Copilot is still a design. | built: `send.py`, `order.py`, `register.py`, `relay.py`, `stop.py` and `delivery.py` (PRs 60, 61, 64, 68, 73; delivery steerly-ypesc); Codex and Copilot delivery is design |
| `report` | moves | `steer-it report`: writes the report on the record through the tracker contract of part 5. | built: `report.py` (PR 55), through `basicly tracker write` |
| `status`, `state set`, `keepalive` | moves | `steer-it status`: the state that a session writes about itself, next to the state that STEER-IT reads from the vendor. The vendor state wins when they differ. | built: `status.py` (PR 52) and `steer-it state set` in `state.py` (PR 51); `keepalive` is design |
| `pace` (with `note` and `import`), `orch-statusline-tap` | moves | `steer-it pace`: usage windows, burn and advice from the usage snapshots that the status line writes. | built: `pace.py` (PR 47) with `steer-it pace stop`, from the snapshots that `orch-statusline-tap` writes; `note`, `import` and the tap are design |
| `orch-state-hook` | moves | the hook that labels a pane as blocked or idle becomes part of `steer-it hook`. | design; planned on steerly-q44jv, which waits for the settings change |
| `overseer` (`check`, `stop`, `sleep`, `wake`, `release`) and its hook | moves | the overseer becomes a role that STEER-IT starts and wakes. Its rules stay a private file that only a Claude session reads. | built: `check` (`overseer.py`, PR 59) and the seat with `release` and `stop --request` (`seat.py`, PRs 58 and 74); `sleep` and `wake` (steerly-ilr6m) and the hook (steerly-x44hj) are design |
| `lesson`, `lessons`, `retro` | moves | lessons become entries of kind `lesson` in the private memory store of part 3. A lesson goes to the open store only when a person moves it. | built: `steer-it lessons`, `add` and `search` in the orch lessons format (`lessons.py`, PR 56); the private memory store of part 3 and `retro` are design |
| `goal` | moves | the goal of the day is a check that `steer-it send` runs before it delivers an order. | built: the goal check in `goal.py` (PR 62), which `steer-it send` runs; a command that sets the goal is design |
| `start` | moves | `steer-it start` starts all three vendors. Roles come from role files. | built: `start`, and `--role` (`role.py`, PRs 75 and 76); overseer and worker roles stay in orch |
| `decide`, `accept`, `void` | moves, as records only | `steer-it decide` writes a decision with its exact action, and `steer-it accept` compares the action. `steer-it decide` refuses what `orch decide` refuses: a push that names `basicly worktree merge`, an action line that is not a command that runs in the checkout of the target repository (the housed project under the git root of the folder where `steer-it decide` runs, as `orch decide` finds it) (it probes `basicly`, `orch` and `gh` leads with `--help`, 10 s each), and a `git revert -m N` that does not name the full id of parent N. It also checks the premises: a `gh pr merge` must name an open, ready pull request by its full head SHA with no failed check, and a branch delete must name a branch that exists on the remote, is not its default branch and is merged. It runs the commit-msg checks of the checkout on each `git commit -m` message. `--git-diff FILE --git-diff-in LANE` writes the sha256 of `git diff -- FILE` into the decision. They record authority. They do not lock anything, because every program of this user can run them. They never answer a permission prompt (see the guard section of `docs/design.md`). | built: `decision.py` (PRs 66 and 67), `decide_repo.py` (PR 70) and `decide_premise.py` (PR 71) |
| `record` | stays | the orchestration record is workspace policy. STEER-IT takes the record id as an argument. | |
| `approve`, `ask` | stays | they carry the words of the person or hand a command to the person. | |
| `delegate`, `approval` | stays for now | one-turn runs of another vendor. Their adapters become STEER-IT drivers later. | |
| `install`, `doctor`, `automode` | stays | they change the user settings of Claude Code and install the workspace kit. | |
| `cleanup-check`, `owner-delete` | stays | deletion stays a step of the person. | |
| the guard hooks of `orch_guard` | stays | they guard the Orchestrator session of the workspace. | |

How it can fail: two tools can write the same state while both run. The move is one command group at a time. orch keeps a moved group until STEER-IT passes the same tests. Then the orch group prints the STEER-IT command and exits 1.

Privacy: a moved command reads private files only when a Claude session or the person runs it. A Codex or Copilot session cannot read them, because the wall of part 4 hides the folders. A check of an environment variable is not the control, because an agent can unset the variable.

## Part 2: steering sessions of each vendor

Builds on: the drivers `src/steer_it/claude.py`, `src/steer_it/codex.py` and `src/steer_it/copilot.py` (`read`, `start`, `attach`, `stop`), `src/steer_it/hook.py` and `src/steer_it/asked.py` (open permission prompts), and the one-turn adapters of `orch delegate`.

STEER-IT steers a session with three things: it sends an order, it reads a state, and it reads a report. The tables show what exists today and what is missing. "Nothing today" is a fact, not a plan.

### Claude Code

| Need | Exists today | Missing or design |
| --- | --- | --- |
| Send an order at the start | `steer-it start --prompt FILE` passes the file as the first message of `claude --bg`. | nothing |
| Send an order to a running session | A Claude session can write to another Claude session on this computer with the message tool of Claude Code. The orders of the workspace reach this session that way. | `steer-it send` checks and prints the order, and the sending Claude session delivers it. `steer-it send --deliver` types it into the Herdr pane of an idle Claude session after the checks of [send-delivery.md](send-delivery.md) (steerly-ypesc). The message channel of Claude Code has no documented interface, and STEER-IT does not use it. |
| Read the state | `claude agents --json` (`claude.read`) gives each background session and its state. The PermissionRequest hook records an open prompt (`steer-it hook`). | nothing |
| Read a report | the report on the tracker record (part 5). | nothing |

### Codex

| Need | Exists today | Missing or design |
| --- | --- | --- |
| Send an order at the start | `steer-it start --tool codex --prompt FILE` passes the text with the facts that are not private. | nothing |
| Send an order to a running session | Nothing today for an open session. The workspace mail is in `.orchestrator`, which the wall hides since steerly-d05ai. `codex exec resume SESSION PROMPT` adds one turn to a saved session that is not open (codex-cli 0.175.0 help). | Design: `steer-it send` uses `codex exec resume` inside the wall for a session that is not open. A turn into an open window stays missing. Proposal: [send-delivery.md](send-delivery.md). |
| Read the state | the session file and its lock (`codex._state`, `codex._running`). | nothing |
| Read a report | The session can write only its own store (`facts-codex`, the one folder that the wall binds writable). | Design: the report is a memory entry of kind `report` with a record id in the Codex store. `steer-it report --collect`, run by a Claude session or the person, writes it on the tracker record. |

### Copilot

| Need | Exists today | Missing or design |
| --- | --- | --- |
| Send an order at the start | `steer-it start --tool copilot --prompt FILE` passes the text with the facts that are not private. | nothing |
| Send an order to a running session | Nothing today for an open session. `copilot -p PROMPT --resume SESSION` runs one turn on a saved session (Copilot CLI 1.0.124 help). | Design: the same as Codex, with `copilot -p` inside the wall. Copilot has no background service, so a session that is not open has no process. Proposal: [send-delivery.md](send-delivery.md). |
| Read the state | the event file of the session (`copilot._state`). | nothing |
| Read a report | The session can write only its own store (`facts-copilot`). | Design: the same as Codex. |

A later option for orders to an open Codex or Copilot session: bind the mail folder of that one session writable into its wall. It needs its own privacy check, because the other mail folders and the orch store must stay hidden.

How it can fail: a one-turn resume and an open window of the same session can both write. Design: `steer-it send` refuses a resume while the session lock is held (`codex.process`, `copilot._processes`). A vendor can change its session files. A driver reads them only through its own functions, so one change touches one file.

Privacy: every order to a Codex or Copilot session goes through `steer-it send`, and every resume runs inside the wall. No filter can prove that the text of an order holds no private content. Design: `steer-it send` refuses an order to a Codex or Copilot session that shares a run of 8 or more words with a private memory entry or a file in a private folder, and it logs the refusal. The writer of the order stays responsible for the rest.

## Part 3: shared persistent memory

Builds on: `src/steer_it/facts.py` (four stores, checks when a fact is added and at each start, `remove` and `restore`), the lesson log of `orch lesson` (a lesson is stale after 14 days), and the state folder of `src/steer_it/session.py`.

The memory is the shared facts, with the command `steer-it facts`. Kinds, review dates, `stale`, `keep` and `search` are built (steerly-5ib2j, PR 43 to 45). What `docs/design.md` fixes stays: the class of an entry is its folder, an entry is data and never an instruction, and STEER-IT checks an entry when it is added and again when it is read.

| Question | Answer |
| --- | --- |
| Format | One JSON Lines file per store. Each line is an event: `add`, `remove`, `restore` or `keep`. An entry has an id, the day, the source (vendor and session name), the kind (`fact`, `lesson`, `decision` or `report`), the text and, when somebody set one, a review date. |
| Size | The text of an entry is at most 300 characters. A store holds at most 2000 live entries and refuses more. The first message of a session holds the newest 20 entries of the private store and the newest 10 of each other store that it may read. It counts the older ones and names `steer facts search`. |
| Where | the STEER-IT state folder of the user, one folder per store: private, open, from Codex, from Copilot. Not in the tracker. They stay on this computer. |
| Who writes | the person and a Claude session write the private and the open store. Codex writes only its own store, and Copilot only its own. The wall gives each Codex or Copilot session write access to its own folder only. |
| How an agent reads it | at the start, in the first message, marked as data. At any time with `steer-it facts`, which prints the stores that the caller may read, and `steer-it facts search WORDS`. `steer-it memory ask WORDS` searches notes, lessons, goals and records together and prints one JSON document. A Codex or Copilot session sees the open store and the Codex and Copilot stores. The private folder is empty inside its wall. |
| How a stale entry is retired | an entry does not expire. A person or an agent gives it a review date with `steer-it facts keep ID --until DAY`. After that date `steer-it facts stale` lists it, and sessions still get it until somebody removes it. A removed entry keeps its text, and `restore` brings it back. Only a person can restore what a person removed. The overseer runs `steer-it facts stale` at each check and reports the count. |

The memory is not the tracker. Work items, their state and their history stay in the tracker (part 5). A memory entry can name a record id. Each vendor keeps its own memory too, and STEER-IT copies nothing from it.

How it can fail: an agent writes a wrong entry with confidence. The entry carries its source, its day and the writer that STEER-IT saw, the first message says that entries can be wrong, and `steer facts remove` takes it out for every session.

Privacy: the class is the folder, so the wall decides what a Codex or Copilot session can read. `facts.before` passes only the stores that are not private to Codex and Copilot (built, `codex.py` and `copilot.py`). A Codex or Copilot session cannot write the open or the private store.

## Part 4: privacy

Builds on: `src/steer_it/wall.py` (`around`, `private_folders`), `codex._limits` (the Codex permission profile), `src/steer_it/tracker.py` (`allow`, `rules`), `src/steer_it/privacy.py` (what a view shows of a Codex or Copilot session) and `facts.before`.

The wall keeps private folders from Codex and Copilot sessions. Each channel has its own control.

| Channel | Control | State |
| --- | --- | --- |
| A Codex or Copilot session reads a file, wall route (Copilot, and Codex without `--sandbox`) | bubblewrap puts an empty folder over each `.basicly-local` and `.orchestrator` folder in the start folder and above it. | built and measured (steerly-d05ai). Before it, the private memory files were readable inside the wall. |
| A Codex or Copilot session reads a file, Codex `--sandbox` route | the Codex permission profile denies the same folders. STEER-IT passes it with `-c`, which codex-cli 0.175.0 marks as deprecated. | written, not measured on 0.175.0. Held until steerly-4qw5l measures it. |
| A private folder with another name, or outside the folders above the start folder | Design: a list of private roots in the STEER-IT state folder. Only a person in a terminal adds one (`steer-it private add PATH`), as with `steer-it tracker allow`. The wall hides each root at every start of Codex or Copilot. STEER-IT refuses such a start while the list is empty, until the person adds a root or runs `steer-it private none`. | design |
| The first message | `facts.before` passes only the stores that are not private to Codex and Copilot. | built |
| An order sent later | `steer-it send` refuses shared word runs with private content (part 2). | design |
| A STEER-IT command run by a Codex or Copilot session | the wall, because the command reads the same files. An environment variable is not the control. | built with the wall |
| The tracker vault | `steer-it tracker allow` opens a vault only when a person runs it in a terminal. An open vault gives every project of that vault to Codex and Copilot. The STEER-IT records carry relayed decisions, so the vault stays closed. | built |
| What a view shows | `privacy.hide` hides the folder and text of a Codex or Copilot session inside tmux, screen, zellij and Herdr. The cockpit in STEER-IT's own tabs shows them when each terminal that shows it is outside those programs. | built |
| Starts that do not use STEER-IT | `orch delegate` and the session script of the workspace start Codex and Copilot. They get the same folder rule in their own record. They move into STEER-IT later (part 1). | outside STEER-IT |

The acceptance test is the probe: for each private file, `test -r` passes outside the wall and fails inside it. `tests/test_wall.py` runs it on invented folders.

How it can fail: a program outside bubblewrap, such as tmux, is not hidden. Text that a person pastes into a Codex or Copilot session is not checked. A new vendor version can add a channel that bypasses the wall, so each new version needs the probe again.

Privacy: this part is the control. STEER-IT refuses a Codex or Copilot start inside a hidden folder (built).

## Part 5: the work tracker stays out of STEER-IT

Builds on: `src/steer_it/tracker.py` (`basicly tracker describe --json`) and the tracker contract v1 (`basicly tracker items`, `describe`, `write`).

The work tracker stays outside STEER-IT. Orchestrator decision of 2026-12-10: it moves to its own repository only after a versioned ledger contract has a test and its code changes less often. Until then it stays a separate package in basicly. STEER-IT holds no tracker code. It uses the tracker as a consumer:

- Read: `basicly tracker items` and `describe` (contract v1). STEER-IT refuses a contract version that it does not know, and names the version.
- Write: `basicly tracker write` for reports and decisions. STEER-IT never writes a ledger file.
- Restart: STEER-IT keeps only the role and the record id of a session. After a restart it reads the goal and the task again from the record.

How it can fail: a tracker call takes seconds. STEER-IT reads once per command and keeps no cache between commands.

Privacy: the vault is closed to Codex and Copilot sessions unless a person opens it (`steer-it tracker allow`). The wall hides every vault folder that is not open.

## Verification after the code

| Idea | Proof |
| --- | --- |
| Private folders are hidden | `tests/test_wall.py` and the probe on the real workspace (steerly-d05ai). |
| The Codex profile denies the private folders | a measured Codex run on 0.175.0 (steerly-4qw5l). |
| Private roots | a test with a root outside the start folder chain, and a test that an empty list refuses a Codex or Copilot start. |
| A moved command works for each vendor | a test per command with a fake driver of each vendor. |
| Memory classes hold | a test that starts the Codex driver and the Copilot driver and checks that the private store is empty inside the wall and that its own store can be written. |
| `steer-it send` refuses private text | a test with a private entry and an order that quotes 8 of its words. |
| Retirement | a test that ages an entry past its review date and checks that it stays in the first message and that `steer-it facts stale` lists it (built, `tests/test_facts.py`). |

## How this can fail

- Two orchestrators run, orch and STEER-IT, and write different state. The move goes one group at a time, with a refusal in orch after each move.
- The memory grows into a second tracker. The size limits and the short first message keep it small.
- A Codex or Copilot session needs an order while its window is open, and no channel exists. The person types it, or the session is closed and resumed.

## Open decisions

1. Should a Claude session send orders through the message tool of Claude Code, or should STEER-IT own a send channel? Recommendation: the message tool, because it exists and works. It fails if Claude Code changes the tool.
2. Should STEER-IT refuse a Codex or Copilot start while the list of private roots is empty? Recommendation: yes, because a start outside the workspace finds no private folder today. It costs one step for a new user.
3. Should an open Codex or Copilot session get its own mail folder in its wall? Recommendation: not in version 1. It fails when the order must reach an open window.
