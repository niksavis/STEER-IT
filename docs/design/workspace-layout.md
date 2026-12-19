# Workspace layout for a STEER-IT customer

Record: steerly-u1elm.22360. Status: design, no code. Date: 2026-12-13. Needs a decision.

A STEER-IT customer runs several agent sessions (Claude Code, Codex, Copilot) across several git repositories at the same time: one Orchestrator, workers and one Overseer. Today STEER-IT reads files of one root repository that houses every project (the workspace of its authors). A customer does not have that repository. This note compares three layouts and recommends one.

Recommendation: layout A, a root repository that houses the projects, with every workspace file created by STEER-IT, and with three preconditions: STEER-IT refuses a coordinator edit of a project file, STEER-IT makes Claude Code read each project's `AGENTS.md`, and STEER-IT finds the workspace through one resolver that refuses a start with no workspace and, under A, a project outside the workspace. Layout B is the better choice under the flip conditions in "Recommendation", for example when customers cannot move their projects under one folder. Details are in "Recommendation".

Terms used in this note:

- A project is one git repository that the customer works on.
- The workspace is the folder from which the Orchestrator and the Overseer start, with the files that STEER-IT needs to steer the sessions.
- A coordinator is the Orchestrator or the Overseer. A worker is a session that changes one project.
- Private content is the folder of private workspace rules and memory (`.basicly-local`), the folder of mail, lessons and state (`.orchestrator`), the private memory store of [metaharness.md](metaharness.md), and the memory and transcripts that each vendor keeps for a coordinator in its home folder. This note names these folders and their role only.
- The wall is the bubblewrap command that STEER-IT puts around a Codex or Copilot session (`wall.around`, see [metaharness.md](metaharness.md), part 4). It does not cover Claude Code sessions.
- Agent hooks are the hooks of the agent tool. Git hooks are the hooks of git (pre-commit, commit-msg, pre-push).
- The start folder is the folder where a session starts.
- A spike is a short measured run that settles one unverified fact before code is built on it.

## Sources

- STEER-IT code at 151d3b3 (no change under `src/` since main at 507b6ac), read by an architect agent and two review agents on 2026-12-13.
- Claude Code 2.1.346 (`claude --help`) and the vendor docs at code.claude.com/docs (pages permissions, memory, settings, hooks, skills, changelog), read on 2026-12-13.
- codex-cli 0.177.4 (`codex --help`, `codex debug prompt-input` probes), the vendor docs at learn.chatgpt.com/docs (hooks, AGENTS.md, sandboxing, config) and the source at tag rust-v0.177.4 of github.com/openai/codex, read on 2026-12-13.
- GitHub Copilot CLI 1.0.125 (`copilot --help`, `copilot help config`, `copilot help hooks`, `copilot help permissions`, `copilot help sandbox`, offline probes with a scratch Copilot home) and docs.github.com/en/copilot (custom instructions, hooks reference, config folder reference), read on 2026-12-13.

Each vendor fact below names its source kind: docs, help text, source or probe. A probe is a run of the installed tool in a scratch folder, with no model call. "Docs only" marks a fact that no run has checked.

## What STEER-IT assumes today

Shared change 1 is built since 2026-12-15 (steerly-u1elm.66264.81616): `resolver.py` finds the workspace by `.steer-it/workspace.toml`. The text and the table below describe STEER-IT before that change.

STEER-IT finds the workspace by a climb from the current folder to the first folder that holds `.scripts/projects.toml`. No setting overrides it. Each project is a folder below that workspace. A customer has none of these files, so each row needs a change in every layout. The last column names the change (see "Shared changes").

| Coupling | Where in STEER-IT | Without the root repository | Change |
| --- | --- | --- | --- |
| Workspace found by `.scripts/projects.toml` | `order.py:12`, `order.py:40-58` | refuses, or finds no projects | 1 |
| Orchestration record in the root ledger | `goal.py:70-75`, `needs.py:219-228` | goals are null, `goal` refuses | 3 |
| A project is a subfolder of the workspace | `goal.py:87-95`, `decide_repo.py:65-70`, `needs.py:84-90`, `watch.py:257` | refuses `--repo`, no records, cockpit off | 1 |
| Overseer starts through the root session script `.orchestrator/bin/session` | `seat.py:21`, `seat.py:96`, `watch.py:43`, `watch.py:219-220`, `watch.py:254`, `seat_hook.py:16` | refuses with a message that names a root file | 4 |
| Lessons in `.orchestrator/lessons` | `lessons.py:11-13`, `lessons.py:42-47` | refuses, unless `ORCH_LESSONS_ROOT` names a folder | 5 |
| Overseer cadence and state in `.basicly-local/overseer` | `wake.py:12`, `wake.py:41-53`, `guard.py:43`, `guard.py:266-273` | refuses | 5 |
| Overseer and worker roles through the `orch` tool | `role.py:15-27`, `watch.py:207`, `watch.py:255`, `watch.py:258` | works only when `orch` is installed | 4 |
| Orchestrator, Overseer and worker role files | none in STEER-IT (`.agents/roles` is absent; `.claude/agents` holds none of them); agent sources exist in the basicly catalog | the role file is missing | 4 |
| Guard: a project has a git repository above it | `guard.py:198-202`, `guard.py:334` | fails open (read from code, not run) | 1 |
| Wall: private folders are at or above the start folder | `wall.py:9`, `wall.py:30-32`, `codex.py:127` | the private folders lose cover for a project outside the workspace (read from code, not run); the state folder and the vaults stay hidden | 1 |

STEER-IT keeps its own state in `$XDG_STATE_HOME/steer-it` (`session.py:61-62`). That does not depend on the layout.

Other tools that a customer needs today, for every layout:

| Tool or setting | Needed for | Required |
| --- | --- | --- |
| `basicly` and a `.basicly-tracker.toml` in each project | the tracker records (`order.py:13`, `order.py:111-120`) | yes |
| Herdr | delivery of orders into a pane (`docs/usage.md:63`) | for `steer-it send --deliver` |
| a systemd user timer | Overseer wake (`docs/usage.md:61`) | for the Overseer |
| `orch-statusline-tap` | usage snapshots for `steer-it pace` (`docs/usage.md:65`) | for `steer-it pace` |
| `ORCH_MEMBER` | the writer name of a lesson (`lessons.py:51-56`) | for `steer-it lessons add` |
| Claude Code for the coordinators | the Overseer seat counts only Claude sessions and refuses Codex and Copilot (`seat.py:161-164`, `seat.py:217-219`) | for the Overseer |

## What each vendor loads, and from where

Every vendor can reach a folder outside the start folder. The question that decides the layout is which instructions, agent hooks and trust apply to that folder.

| Fact | Claude Code 2.1.346 | Codex 0.177.4 | Copilot CLI 1.0.125 |
| --- | --- | --- | --- |
| Agent hooks load from | the start folder; `/cd` moves the session and applies the new folder's settings and hooks, and only a person can run `/cd` (docs) | `.codex` folders from the project root down to the start folder, trusted project only (docs); the project root is the git root by default, `project_root_markers` changes it (docs) | `.github/hooks/*.json`, the `hooks` key of `.github/copilot/settings.json`, and the repository's `.claude/settings.json` and `.claude/settings.local.json` (help), of the git root of the start folder; `/cd` reloads them (changelog 1.0.119) |
| Hook trust | with the folder trust (docs) | each hook that is not managed is trusted by its hash; a new or changed hook is skipped until a person trusts it (docs); `--dangerously-bypass-hook-trust` skips that for one run (help) | with the folder trust (help) |
| Hooks of an added folder | not loaded (docs) | not loaded (docs, not probed) | loaded: a `sessionStart` hook in `.github/hooks` of an untrusted added repository ran when the start folder was trusted (probe). The help text says repository hooks need trust; the probe disagrees. Tool hooks were not probed |
| Hooks of a nested project below the start folder | not loaded (docs) | not loaded (docs) | not loaded (probe) |
| Instruction files above the start folder | loaded, also across a git root (seen in a live session) | not across the project root (probe) | not across a git root (probe) |
| `AGENTS.md` when a `CLAUDE.md` is at or above the start folder | not read by default; a `CLAUDE.md` that imports it, or the "Project instructions" setting `claude-md-and-agents-md`, brings it in (docs only) | read | read |
| Instruction files of a nested project below the start folder | `CLAUDE.md` loads when a file there is read (docs). `.claude/CLAUDE.md` there: not established | not loaded (probe) | not loaded (probe) |
| Instruction files of an added folder | only with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`, and never its `AGENTS.md` (docs) | not loaded (probe) | not loaded; `COPILOT_CUSTOM_INSTRUCTIONS_DIRS` adds its `AGENTS.md` (probe) |
| Write access outside the start folder | `--add-dir`, `/add-dir` or `permissions.additionalDirectories` (help, docs) | `--add-dir` adds a writable workspace root (probe) | `--add-dir`, `/add-dir` (help); the path check on shell commands is heuristic (docs) |
| Folder trust | per git root; does not cover a nested repository (docs); `claude --bg` started from a script stops in an untrusted folder (docs) | exact folder match outside Windows; trusting a parent does not trust a nested repository (source) | per folder, covers subfolders and nested repositories (probe) |
| Trust of an added folder | `--add-dir` asks for trust since 2.1.326; `claude --bg` refuses an untrusted added folder (changelog) | not established | not asked: see "Hooks of an added folder" |

Git hooks belong to git, not to the agent. A commit inside a project runs that project's git hooks unless something sets `core.hooksPath` or passes `--no-verify`. A text search of each vendor's docs and help found no place where the vendor adds either to a commit that the agent runs. The same search found a known term in each source: `pre-commit` for Claude Code, `git commit` for Codex, `hooksPath` for Copilot. For Codex the source was searched too. Codex sets `core.hooksPath` to an empty value for its own internal git commands (source, `git-utils/src/operations.rs` at rust-v0.177.4). Codex in `workspace-write` mode keeps `.git` read-only, so a commit there needs an escalation (docs, probe).

Two results follow, and they hold for every layout:

1. A project's agent hooks run only in a session that starts in that project, or that a person moves there with `/cd` (Claude Code, Copilot). Copilot with `--add-dir` also loads them (`sessionStart` probed). For Codex, each new project hook also needs a person to trust it first. So a worker that changes a project must start in that project. The cockpit already starts workers there, through `orch start --dir` (`watch.py:258`).
2. A coordinator that starts anywhere else meets only the project's git hooks and CI when it changes a project file. Today STEER-IT does not refuse such an edit. A Codex coordinator runs with `danger-full-access` when no sandbox is set (`codex.py:12`, `codex.py:137`), and a Copilot coordinator with `--allow-all` (`copilot.py:130`). The Orchestrator agent of the basicly catalog has its own PreToolUse hook; this note did not read what it refuses.

So for workers the layouts do not differ. They differ in where the coordinators start, where the private content lives, how the workspace rules reach a worker, and what the customer must set up.

## Shared changes, every layout

These changes are needed before any layout works for a customer. Each becomes its own record after the decision.

1. **One workspace resolver.** `steer-it start` finds the workspace once, outside the wall, from the STEER-IT workspace file (`.steer-it/workspace.toml`, a name to decide) that lists the projects by path. It passes the workspace path to the commands it runs and refuses a start when it finds no workspace. Under layout A it also refuses a project whose path is outside the workspace (precondition 3). Under layout B every project is outside the workspace, so B gets no such refusal and needs the private roots list instead. `order`, `guard`, `wall` and `lessons` call this resolver and lose their own climbs. A value that a session can change, such as an environment variable, is never the privacy control: the wall gets its folders from the resolver in `steer-it start`, as [metaharness.md](metaharness.md) part 4 says.
2. **A refusal of coordinator edits.** A STEER-IT agent hook in the workspace refuses an edit or write by a coordinator inside a project folder, for Claude Code. For Codex and Copilot coordinators STEER-IT passes a sandbox or a deny rule that makes the project folders read-only.
3. **A workspace ledger.** `steer-it workspace init` creates the ledger that holds the orchestration record, or STEER-IT reads the goal from a record that the customer names.
4. **Roles and the session start shipped with STEER-IT.** STEER-IT ships the Orchestrator, Overseer and worker role files for each vendor and starts them itself, without `.orchestrator/bin/session` and without `orch`. A Codex role file must be present in the repository of the start folder (`role.py:56`, `role.py:69`); Claude Code and Copilot also look in the user home (`role.py:50-54`).
5. **Lessons and Overseer rules in the workspace file's folders.** The lessons folder and the Overseer cadence file move to paths that the resolver names.
6. **A check command.** `steer-it workspace check` lists each project, says whether its folder exists, whether it is a git repository, whether each vendor trusts it, and whether the wall covers the private folders for it. It is the detection for every failure below.
7. **Wall gaps found in passing.** The Codex wall hides only the Herdr folders and not the Claude Code or Copilot home (`codex.py:137`, `herdr.py:27-29`), while the Copilot wall hides the Claude Code and Codex homes (`copilot.py:124-126`). So a Codex worker can read a Claude coordinator's memory and transcripts today. The Codex `--sandbox` route denies only the private facts store, the briefs folder and the private folders at or above the start folder (`codex.py:120-127`); the rest of the state folder stays readable on that route. These gaps exist in every layout.

## The options

### A: a root repository that houses the projects (today's layout)

The workspace is a git repository. Each project is a cloned repository in a subfolder. A `.gitignore` that ignores everything and admits only the workspace files keeps the projects out of the root history.

- **Setup for a new customer.**
  1. Install steer-it and the tools of the table above.
  2. `steer-it workspace init FOLDER` (design). It runs `git init` and writes the whitelist `.gitignore`, the workspace file, the workspace ledger, the coordinator role files, the instruction file and the agent settings that call `steer-it` (the guard and the Overseer hook).
  3. Clone or move each project into a subfolder, then `steer-it workspace add PATH` (design).
  4. Trust the workspace and each project once in each vendor that the customer uses.
  5. Run `steer-it workspace check`.
- **Private rules and memory.** They live in folders of the workspace (`.basicly-local`, `.orchestrator`) that the whitelist `.gitignore` keeps out of the root history. The projects are separate repositories, so their history holds them only if a session copies them in. The wall hides the private folders from Codex and Copilot workers, because they are above the start folder of every worker. That is measured on the bubblewrap route (steerly-d05ai). The Codex `--sandbox` route is written but not measured (steerly-4qw5l). The wall does not cover Claude Code: a Claude worker can read the private folders and could commit a copy into a project. That path is read from the design, not run. The secret scan and the internal-name scan at commit time are the only checks on it.
- **Reaching another project.** A coordinator starts at the root, so every project is in its start folder. No flags. A worker reads another project by path and changes it only through a worker of that project.
- **Per-project gates and hooks.** A worker starts in its project, so the project's agent hooks and git hooks run. The root agent hooks run for coordinators only. A Copilot coordinator also runs the root `.claude/settings.json` hooks, because Copilot reads them (help).
- **Workspace rules for a worker.** Claude Code loads the root instruction files upward. With a root `CLAUDE.md` it then skips a project's `AGENTS.md` when the project has no `CLAUDE.md` of its own (docs only). Precondition: `steer-it start` sets "Project instructions" to `claude-md-and-agents-md` with `--settings` for Claude sessions. Codex and Copilot do not load the root files, so STEER-IT passes the rules in the first message (built: the start prompt).
- **Security boundary.** A coordinator can write every project until shared change 2 exists. With Copilot, one trust answer for the root covers every nested project, and their agent hooks then run without a prompt. Claude Code and Codex ask for trust per project. A Claude worker reads the root instruction files, so the workspace rules must hold no secret.
- **Cost per session start.** Coordinators: no added-folder flags and no added-folder prompts. Workers: no added-folder flags; a Claude session gets the `--settings` of precondition 2. Claude Code reads the root instruction files in every project session (size not measured). One-time cost: one trust step per project and vendor, and for Codex one hook trust step per new or changed project hook.
- **How it fails, with detection and recovery.**
  - A customer whose projects must stay in place (a monorepo elsewhere, a folder that a company tool fixes) must move them or clone them again. Recovery: layout B.
  - A project placed outside the root is not covered. Detection: `steer-it workspace check` and the resolver refuse it. Recovery: move it under the root, or switch to B.
  - The root `.gitignore` hides the projects from a search tool at the root. Recovery: search with the project folder named.
  - Nested repositories confuse tools that climb to a git root. Detection: `steer-it workspace check` names each project's git root.

### B: a home repository beside the projects

The workspace is its own git repository (the home). The projects stay where they are. The workspace file lists their paths. Coordinators start in the home and get each project with `--add-dir`. Workers start in their project.

- **Setup for a new customer.** As in A, but step 3 is only `steer-it workspace add PATH` for each project, at any place.
- **Private rules and memory.** They live in the home. A project is not below the home, so the climb in `wall.py:30-32` does not find them. `wall.around` already accepts extra folders to hide (`wall.py:35`, `wall.py:41`), so the resolver of shared change 1 can pass the home's private folders. Until that is built, a Codex or Copilot worker can read them (read from code, not run). The Claude Code channel is the same as in A.
- **Reaching another project.** One `--add-dir` per project for each coordinator start, which STEER-IT writes from the workspace file. Claude Code asks for trust for each added folder it has not trusted (changelog 2.1.326), and `claude --bg` refuses one. Whether the trust of a project's workers also covers it as an added folder is not established. A project added during a session needs `/add-dir` from a person.
- **Per-project gates and hooks.** Workers: as in A. Coordinators: as in A, except that Copilot loads the `sessionStart` hook of each added project (probe). Its tool hooks were not probed (spike 3).
- **Workspace rules for a worker.** No vendor loads them by itself. STEER-IT passes them in the first message for every vendor, so all three vendors get the same rules, and no root `CLAUDE.md` hides a project's `AGENTS.md`.
- **Security boundary.** As in A for writes. Copilot runs the `sessionStart` hook of an untrusted added project when the home is trusted (probe), so adding a project gives its hooks the home's trust. The guard fails open for a project with no repository above it (`guard.py:198-202`, read from code, not run) until shared change 1 exists.
- **Cost per session start.** One flag per project for each coordinator. One trust prompt per new project and vendor. The workspace rules in every first message.
- **How it fails, with detection and recovery.**
  - A moved project folder breaks its entry. Detection: `steer-it workspace check`. Recovery: `steer-it workspace add` with the new path.
  - An untrusted added folder stops a `claude --bg` coordinator. Detection: the start refuses. Recovery: trust the folder once in a terminal.
  - The list of added folders grows with the number of projects. No limit is known.

### C: no workspace repository

STEER-IT keeps the project list, the private rules and the memory in its state folder (`$XDG_STATE_HOME/steer-it`), outside git. Every session starts in a project folder. A coordinator starts in a project of the customer's choice and gets the other projects with `--add-dir`.

- **Setup for a new customer.** Install steer-it and the tools of the table above, then `steer-it workspace add PATH` for each project. The coordinator role files must still be placed: in the user home for Claude Code and Copilot, and inside the chosen project for Codex (`role.py:69`).
- **Private rules and memory.** In the state folder. The bubblewrap route hides the state folder and binds back only the stores that are not private (`wall.py:41`, `wall.py:45-49`). The Codex `--sandbox` route denies only parts of it (`codex.py:120-127`), so private rules there are readable on that route. Workspace rules have no history and no review, because they are not in git.
- **Reaching another project.** As in B. A coordinator starts in a project, so it gets that project's agent hooks and instructions, which are wrong for a coordinator.
- **Per-project gates and hooks.** Workers: as in A. The workspace agent hooks (the guard, `steer-it overseer hook`) have no folder to live in. STEER-IT must put them into user settings or pass them on the command line (`claude --settings`, or for Codex the `-c` option, which codex-cli 0.177.4 marks as deprecated), which a session can change for itself.
- **Workspace rules for a worker.** First message only, for every vendor.
- **Security boundary.** As in B, plus the Codex `--sandbox` gap of the state folder. The guard and the Overseer hook lose a fixed place.
- **Cost per session start.** As in B, plus the coordinator hooks on every command line. `codex exec` refuses a start folder outside git without `--skip-git-repo-check` (help).
- **How it fails, with detection and recovery.**
  - A lost or reset state folder loses the workspace rules and the decisions. Recovery: none, unless the customer keeps a copy.
  - Two computers cannot share the workspace.
  - The coordinator carries the rules of one project. Detection: none.

## Comparison

These rows hold only what the layout itself decides. What the shared changes fix is left out.

| Layout | For it | Against it |
| --- | --- | --- |
| A, root repository | no start flags and no added-folder trust for coordinators; rules in git | projects must move; a root `CLAUDE.md` hides project `AGENTS.md` for Claude; Copilot trust on the root covers every project |
| B, home repository | projects stay in place; the same rules for all vendors; no nested repositories; rules in git | one `--add-dir` per project at each coordinator start; an added-folder trust step per project whose cost is not established (spike 7); Copilot runs the hooks of an added project with the home's trust |
| C, no workspace repository | least setup | rules not in git; coordinator starts inside a project; hooks on the command line |

## Recommendation

Layout A, with the shared changes, and with these preconditions before it is offered to a customer:

1. Shared change 2: STEER-IT refuses a coordinator edit of a project file.
2. `steer-it start` makes Claude Code read each project's `AGENTS.md` (setting `claude-md-and-agents-md`), and spike 5 proves it.
3. Shared change 1: the resolver refuses a project outside the workspace, so no project fails open.

Reasons:

- A against C: A keeps the workspace rules in git with review, and its coordinators do not start inside a project.
- A against B is a close call. Both keep the rules in git, and both need the resolver of shared change 1 (precondition 3). The one reason in the layout itself: A needs no flag and no added-folder trust at a coordinator start, so a `claude --bg` coordinator cannot stop on an untrusted added folder. How much that saves is not established until spike 7 runs.
- The principal prefers A. In a close call that preference decides. The principal's reason, that a session at the root reaches every folder, holds for file access with all three vendors. It does not hold for gates: the agent hooks of a project do not run for a session started at the root. Precondition 1 closes that gap.

Conditions that flip the recommendation to B:

- Customers cannot move their projects under one folder.
- Spike 7 shows that a project trusted by its workers needs no second trust step as an added folder. Then B costs one generated flag per project and gives all three vendors the same rules.

How the recommendation can fail:

- If a vendor starts to load agent hooks of nested projects, or to skip git hooks, the vendor table changes. Each vendor upgrade needs the spikes again.
- Copilot trust on the root covers every nested project. A customer who adds an untrusted project under the root gives its agent hooks the root's trust.
- If spike 5 fails, Claude workers in A miss the `AGENTS.md` of projects that have no `CLAUDE.md`. The repair under A is a `CLAUDE.md` that imports `AGENTS.md` in each such project, which changes the customer's project. A customer who refuses that change needs B.

## Spikes before any build

Each spike names the result that would change this note.

1. Claude Code: start at a root, edit a file in a nested project with a marker PostToolUse hook in that project. Expected: the marker does not fire. If it fires, coordinators keep project hooks in A.
2. Each vendor: an agent commit in a project with a pre-commit hook that writes a marker. Expected: the marker is written. If a vendor skips it, that vendor's workers rely on CI only, in every layout.
3. Copilot: `--add-dir` of a project with a marker preToolUse hook, then an edit there. If it fires, Copilot coordinators in B keep project gates.
4. Claude Code: start at a root, read a file in a nested project that has `.claude/CLAUDE.md`. This shows whether Claude coordinators in A get project instructions.
5. Claude Code: a root `CLAUDE.md` and a nested project with only `AGENTS.md`; start in the project with and without the setting `claude-md-and-agents-md`. Expected: the `AGENTS.md` loads only with the setting. Also start in a project with only `AGENTS.md` and no `CLAUDE.md` above it (layout B). Expected: it loads. If it never loads under A, precondition 2 needs a `CLAUDE.md` that imports `AGENTS.md` in each project.
6. Codex: `codex exec` in a trusted project with a new `.codex/hooks.json`. Expected: the hook is skipped until a person trusts it. Then `steer-it workspace check` must report untrusted hooks.
7. Claude Code: trust a project from a worker start, then add it with `--add-dir` to a coordinator started with `--bg`. This settles the trust cost of B.

## Swarm dissent

A swarm teardown ran on 151d3b3 with four lenses: security, customer setup, vendor fit and architecture. All four failed the first draft, with 18 important findings (17 distinct). Two fresh agents checked them: 9 confirmed, 8 partly confirmed, none refuted. This version fixes the text of each one. What still stands against the recommendation:

- Architecture and review: the case for A against B rests on one layout reason, the coordinator start cost, and on the principal's preference. With shared change 1 built, the wall and guard gaps of B go away, and the choice is between moving projects and one flag and one trust step per project (spike 7).
- Security: the Claude Code channel to the private folders exists in every layout and is not tested. Shared change 7 and the wall gaps exist today, before any layout change.
- Customer setup: every layout needs shared changes 1 to 6 before a customer can start. None is built, so no layout works for a customer today.
- Vendor fit: the `AGENTS.md` rule and the Codex hook trust rest on vendor docs only (spikes 5 and 6). The `/cd` rule rests on vendor docs only, and no spike tests it. The Copilot help text and the Copilot probe disagree on the trust of an added folder's hooks.
- Not checked again: nine minor findings (wording, line numbers, the deprecated Codex `-c` option) were fixed in the text but not checked by a second agent.

## Open decisions

1. Which layout does STEER-IT set up and test by default? Recommendation: A with the three preconditions. It changes to B under the flip conditions in "Recommendation", or when spike 5 fails and a customer refuses the `CLAUDE.md` import.
2. Should STEER-IT refuse a coordinator edit of a project file (shared change 2)? Recommendation: yes, in every layout, because no project agent hook runs for that edit with Claude Code and Codex, and for Copilot only the `sessionStart` hook of an added project is proven (spike 3). It fails for a coordinator that only fixes a typo; it must hand that to a worker.
3. The private roots list of [metaharness.md](metaharness.md), open decision 2, stays as it is. Under A the resolver refuses a project outside the workspace, so A does not need the list. Under B the list, filled from the workspace file, is how the wall finds the private folders.
