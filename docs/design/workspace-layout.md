# Workspace layout for a steerly customer

Record: steerly-u1elm.22360. Status: design, no code. Date: 2026-12-13. Needs a decision.

A steerly customer runs several agent sessions (Claude Code, Codex, Copilot) across several git repositories at the same time: one Orchestrator, workers and one Overseer. Today steerly reads files of one root repository that houses every project (the workspace of its authors). A customer does not have that repository. This note compares four layouts and recommends one.

Recommendation: layout A, a root repository that houses the projects, with every workspace file owned and created by steerly. Workers start in their own project folder in every layout. The reasons and the ways it fails are in "Recommendation" below.

Terms used in this note:

- A project is one git repository that the customer works on.
- The workspace is the folder from which the Orchestrator and the Overseer start, with the files that steerly needs to steer the sessions.
- A coordinator is the Orchestrator or the Overseer. A worker is a session that changes one project.
- Private content is the folder of private workspace rules and memory (`.basicly-local`), the folder of mail, lessons and state (`.orchestrator`), and the private memory store of [metaharness.md](metaharness.md). This note names these folders and their role only.
- The wall is the bubblewrap command that steerly puts around a Codex or Copilot session (`wall.around`, see [metaharness.md](metaharness.md), part 4).
- Agent hooks are the hooks of the agent tool (`.claude/settings.json`, `.codex/hooks.json`, `.github/hooks/`). Git hooks are the hooks of git (pre-commit, commit-msg, pre-push).
- The start folder is the folder where a session starts.

## Sources

- steerly code on main at 507b6ac, read by an architect agent on 2026-12-13.
- Claude Code 2.1.346 (`claude --help`) and the vendor docs at code.claude.com/docs (pages permissions, memory, settings, hooks, skills, changelog), read on 2026-12-13.
- codex-cli 0.177.4 (`codex --help`, `codex debug prompt-input` probes), the vendor docs at learn.chatgpt.com/docs and the source at tag rust-v0.177.4 of github.com/openai/codex, read on 2026-12-13.
- GitHub Copilot CLI 1.0.125 (`copilot --help`, `copilot help config`, `copilot help hooks`, `copilot help permissions`, `copilot help sandbox`, offline probes with a scratch Copilot home) and docs.github.com/en/copilot (custom instructions, hooks reference, config folder reference), read on 2026-12-13.

Each vendor fact below names its vendor and its source kind: docs, help text or probe. A probe is a run of the installed tool in a scratch folder. "Docs only" marks a fact that no run has checked.

## What steerly assumes today

steerly finds the workspace by a climb from the current folder to the first folder that holds `.scripts/projects.toml`. No setting overrides it. Each project is a folder below that workspace. These couplings must change in every layout, because a customer has none of these files:

| Coupling | Where in steerly | Without the root repository |
| --- | --- | --- |
| Workspace found by `.scripts/projects.toml` | `order.py:12`, `order.py:40-58` | refuses, or finds no projects |
| Orchestration record in the root ledger | `goal.py:70-75`, `needs.py:219-228` | goals are null, `goal` refuses |
| A project is a subfolder of the workspace | `goal.py:87-95`, `decide_repo.py:65-70`, `needs.py:84-90`, `watch.py:257` | refuses `--repo`, no records, cockpit off |
| Overseer starts through the root session script `.orchestrator/bin/session` | `seat.py:21`, `seat.py:96`, `watch.py:43`, `watch.py:206`, `seat_hook.py:16` | refuses with a message that names a root file |
| Lessons in `.orchestrator/lessons` | `lessons.py:11-13`, `lessons.py:43-47` | refuses |
| Overseer cadence and state in `.basicly-local/overseer` | `wake.py:12`, `wake.py:41-53`, `guard.py:43`, `guard.py:266-273` | refuses |
| Overseer and worker roles through the `orch` tool | `role.py:16-27` | works only when `orch` is installed |
| Orchestrator and Overseer agent files and the orchestration skill | in the root repository only | the role file is missing |
| Guard: a project has a git repository above it | `guard.py:198-202`, `guard.py:334` | fails open (read from code, not run) |
| Wall: private folders are at or above the start folder | `wall.py:9`, `wall.py:30-32`, `codex.py:127` | fails open for a private folder beside the project (read from code, not run) |

steerly keeps its own state in `$XDG_STATE_HOME/steerly` (`session.py:61-62`). That does not depend on the layout.

## What each vendor loads, and from where

The question that decides the layout is not "can a session reach a folder". Every vendor can reach another folder (`--add-dir` or the start folder). The question is "which instructions, agent hooks and trust apply to that folder".

| Fact | Claude Code 2.1.346 | Codex 0.177.4 | Copilot CLI 1.0.125 |
| --- | --- | --- | --- |
| Agent hooks and project settings load from | the start folder only (docs) | `.codex` folders from the git root down to the start folder, trusted project only (docs) | the git root of the start folder, and each folder added with `--add-dir` (probe, `sessionStart` hook only) |
| Hooks of a nested project below the start folder | do not load (docs) | do not load (docs) | do not load (probe) |
| Instruction files above the start folder | loaded, also across a git root (seen in a live session) | not across a git root (probe) | not across a git root (probe) |
| Instruction files of a nested project below the start folder | `CLAUDE.md` loads when a file there is read (docs). `.claude/CLAUDE.md` there: not established | not loaded (probe) | not loaded (probe) |
| Instruction files of an added folder | only with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`, and never its `AGENTS.md` (docs) | not loaded (probe) | not loaded; `COPILOT_CUSTOM_INSTRUCTIONS_DIRS` adds its `AGENTS.md` (probe) |
| Write access outside the start folder | `--add-dir`, `/add-dir` or `permissions.additionalDirectories` (help, docs) | `--add-dir` adds a writable workspace root (probe) | `--add-dir`, `/add-dir` (help); the path check on shell commands is heuristic (docs) |
| Trust | per git root; does not cover a nested repository (docs) | exact folder match outside Windows; trusting a parent does not trust a nested repository (source) | per folder, covers subfolders and nested repositories (probe) |
| Trust of an added folder | `--add-dir` asks for trust since 2.1.326; `claude --bg` refuses an untrusted folder (changelog) | not established | not checked: a trusted start folder runs the hooks of an untrusted added repository (probe) |

Git hooks belong to git, not to the agent. A commit inside a project runs that project's git hooks unless something sets `core.hooksPath` or passes `--no-verify`. No vendor adds either to a commit that the agent runs (text search of docs and help; for Codex also a source search). Codex sets `core.hooksPath` to an empty value for its own internal git commands (source, `git-utils/src/operations.rs` at rust-v0.177.4). Codex in `workspace-write` mode keeps `.git` read-only, so a commit there needs an escalation (docs, probe).

Two results follow, and they hold for every layout:

1. A project's agent hooks run only in a session that starts in that project. Copilot with `--add-dir` is the only exception, and only `sessionStart` was checked. So a worker that changes a project must start in that project. steerly and the session script already start workers there (`watch.py:258`).
2. A coordinator that starts anywhere else must not change project files, because the project's agent hooks do not run for it. Its edits meet only the project's git hooks and CI.

So for workers the layouts do not differ. They differ in where the coordinators start, where the private content lives, how the workspace rules reach a worker, and what the customer must set up.

## The options

### A: a root repository that houses the projects (today's layout)

The workspace is a git repository. Each project is a cloned repository in a subfolder. A `.gitignore` that ignores everything and admits only the workspace files keeps the projects out of the root history.

- **Setup for a new customer.** `steerly workspace init` (design) creates the folder, `git init`, the whitelist `.gitignore`, a steerly workspace file that lists the projects, the coordinator role files, and the agent settings and hooks that call `steerly`. The customer clones or moves each project into a subfolder, then runs `steerly workspace add PATH` (design). steerly must ship what the root gives today: the session start that `.orchestrator/bin/session` does, the coordinator roles, and the project list.
- **Private rules and memory.** They live in folders of the workspace (`.basicly-local`, `.orchestrator`) that the whitelist `.gitignore` does not admit, so they are in no project history. The wall hides them, because they are above the start folder of every worker (built and measured, steerly-d05ai).
- **Reaching another project.** A coordinator starts at the root, so every project is in its start folder. No flags. A worker reaches another project only for reading, by path, and changes it only through a worker of that project.
- **Per-project gates and hooks.** A worker starts in its project, so the project's agent hooks and git hooks run. The root agent hooks run for coordinators only.
- **Workspace rules for a worker.** Claude Code loads the root instruction files upward. Codex and Copilot do not, so steerly passes the rules in the first message (built: `facts.before` and the start prompt).
- **Security boundary.** A coordinator can write every project. With Copilot, one trust answer for the root covers every nested project, and their agent hooks then run without a prompt. Claude Code and Codex ask for trust per project. A Claude worker also reads the root instruction files, so workspace rules must hold no secret (they hold none by rule).
- **Cost per session start.** Coordinators: no extra flags. Workers: none. Claude Code reads the root instruction files in every project session (counted from docs, size not measured).
- **How it fails.** A customer whose projects must stay where they are (a monorepo elsewhere, a fixed folder of a company tool) must move them or clone them again. The root `.gitignore` hides the projects from `rg` at the root. A project placed outside the root by mistake gets no wall and no guard (the fail-open rows above). Nested repositories confuse tools that climb to a git root.

### B: a home repository beside the projects

The workspace is its own git repository (the home). The projects stay where they are. steerly holds the list of project paths in the home. Coordinators start in the home and get each project with `--add-dir`. Workers start in their project.

- **Setup for a new customer.** `steerly workspace init` in a new folder. `steerly workspace add PATH` for each project, at any place. steerly ships the same files as in A.
- **Private rules and memory.** They live in the home. A project is not below the home, so the wall does not find them today. The wall needs the list of private roots from [metaharness.md](metaharness.md), part 4 (design, not built). Until then a Codex or Copilot worker can read the private folders (read from `wall.py:30-32`, not run).
- **Reaching another project.** One `--add-dir` per project for each coordinator start. Claude Code asks for trust for each added folder it has not trusted (changelog 2.1.326), and `claude --bg` refuses one. A project added during a session needs `/add-dir` from a person.
- **Per-project gates and hooks.** Workers: as in A. Coordinators: as in A, except that Copilot loads the agent hooks of each added project.
- **Workspace rules for a worker.** No vendor loads them by itself. steerly passes them in the first message for every vendor.
- **Security boundary.** As in A for writes. Copilot runs the hooks of an untrusted added project when the home is trusted (probe), so adding a project trusts it. The guard fails open for a project with no repository above it (`guard.py:198-202`, read from code, not run).
- **Cost per session start.** One flag per project for each coordinator, and one trust prompt per new project and vendor. Workspace rules in every first message.
- **How it fails.** The private roots list is not built, so B is unsafe for Codex and Copilot until it is. A moved project folder breaks its entry in the list. The list of added folders grows with the number of projects.

### C: no workspace repository

steerly keeps the project list, the private rules and the memory in its state folder (`$XDG_STATE_HOME/steerly`), outside git. Every session starts in a project folder. A coordinator starts in a project of the customer's choice and gets the other projects with `--add-dir`.

- **Setup for a new customer.** `steerly workspace add PATH` for each project. Nothing else.
- **Private rules and memory.** In the state folder, which the wall already hides. Workspace rules have no history and no review, because they are not in git.
- **Reaching another project.** As in B. A coordinator starts in a project, so it gets that project's agent hooks and instructions, which are wrong for a coordinator.
- **Per-project gates and hooks.** Workers: as in A. Workspace agent hooks (the guard, `steerly overseer hook`) have no folder to live in. steerly must put them into user settings or pass them on the command line (`claude --settings`, `codex -c`), which a session can change for itself.
- **Workspace rules for a worker.** First message only, for every vendor.
- **Security boundary.** The wall works without the private roots list. The guard and the Overseer hook lose a fixed place.
- **Cost per session start.** As in B, plus the coordinator hooks on every command line. `codex exec` refuses a start folder outside git without `--skip-git-repo-check` (help), which matters only if a coordinator starts in the state folder.
- **How it fails.** A lost or reset state folder loses the workspace rules and the decisions. Two computers cannot share the workspace. The coordinator carries the rules of one project.

### D: one steerly workspace file, any of the layouts above

This is A and B behind one interface. steerly reads only its own workspace file, which names the workspace folder and the path of each project. A project below the workspace works as in A. A project outside it works as in B and needs the private roots list.

It is the code change that A and B both need, not a separate layout. The decision is which layout steerly sets up and tests by default.

## Comparison

| Layout | Wall for a project | Customer must move projects |
| --- | --- | --- |
| A, root repository | built and measured | yes |
| B, home repository | needs the private roots list (design) | no |
| C, no workspace repository | built | no |
| D, workspace file | A: built; B: design | only for A |

| Layout | Coordinator start flags | Workspace rules in git |
| --- | --- | --- |
| A | none | yes |
| B | one `--add-dir` per project | yes |
| C | one `--add-dir` per project and the hooks | no |
| D | as A or B | yes |

## Recommendation

Layout A, built through the workspace file of D, so that B stays possible later without a second rewrite.

- A is the only layout in which the wall is built and measured. B fails open for Codex and Copilot until the private roots list exists.
- A needs no extra flags or trust prompts at a coordinator start. That matters for `claude --bg`, which refuses an untrusted added folder.
- A keeps the workspace rules in git with review, which C does not.
- The principal's reason for A, that a session at the root reaches every folder, is true for file access with all three vendors. It is not true for gates: the agent hooks of a project do not run for a session started at the root. The rule "a coordinator does not change project files" closes that gap in every layout.

How the recommendation can fail:

- Customers who cannot move their projects need B. Then the private roots list becomes a release blocker.
- If a vendor starts to load agent hooks of nested projects or to skip git hooks, the table above changes. Each vendor upgrade needs the spikes below again.
- Copilot trust on the root covers every nested project. A customer who adds an untrusted project under the root gives its agent hooks the root's trust.

Steps before any build (spikes, each with the result that would change this note):

1. Claude Code: start at a root, edit a file in a nested project with a marker PostToolUse hook in that project. Expected: the marker does not fire. If it fires, coordinators keep project hooks in A.
2. Each vendor: an agent commit in a project with a pre-commit hook that writes a marker. Expected: the marker is written. If a vendor skips it, that vendor's workers rely on CI only, in every layout.
3. Copilot: `--add-dir` of a project with a marker preToolUse hook, then an edit there. If it fires, Copilot coordinators in B keep project gates.
4. Claude Code: start at a root, read a file in a nested project that has `.claude/CLAUDE.md`. This shows whether Claude coordinators in A get project instructions.

Code changes that A needs (each its own record after the decision): the steerly workspace file instead of `.scripts/projects.toml`; a steerly session start instead of `.orchestrator/bin/session`; coordinator roles shipped with steerly; `steerly workspace init` and `add`; a refusal instead of the two fail-open paths of the guard and the wall when a project is outside the workspace.

## Swarm dissent

To be filled by the swarm teardown of this note.

## Open decisions

1. Which layout does steerly set up and test by default? Recommendation: A, through the workspace file of D. It fails when customers cannot move their projects.
2. Does the private roots list become a requirement of version 1? Recommendation: no for A, yes as soon as one customer needs B.
3. Should a coordinator be refused when it edits a project file? Recommendation: yes, with a steerly agent hook in the workspace, because no project gate runs for that edit. It fails for a coordinator that only fixes a typo; it must hand that to a worker.
