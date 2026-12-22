# Who does what: program, Orchestrator, Overseer

Record: steerly-u1elm.66264.12327. Status: proposal, no code. Date: 2026-12-22.

**Recommendation.** Keep one Orchestrator. Give the watching to program code that prints its findings inside the commands that the Orchestrator already runs. Keep the Overseer for judgement, and later wake it on a finding instead of a clock. Do not add roles by duty. Add one orchestrator for each project only when a person regularly has more than four sessions that write to one Orchestrator.

Each number has a mark: **M** measured by a script that prints counts, **V** taken from a vendor document, **R** reported and not checked, **A** assumed. The measurements come from one person's workspace: 11 Orchestrator sessions in 15 days, all Claude Opus. They show what happened there, not a law.

## What the facts say about the hypothesis

The hypothesis was: the Orchestrator has no room for watching, because its context is full, so the number of workers depends on the context size.

- **Watching did not fill the context. It did not happen.** On the busiest day, 2.3% of 5,163 tool calls looked at load, disk or processes and 0.8% at leftovers (M).
- **The Orchestrator looked, but the program had nothing to show.** It asked for the state of its sessions in 96% of all spans of 8 minutes (M). No line of STEER-IT reads load, memory or disk (M). A stress run of 8 minutes with a load above the number of cores went unseen (R).
- **Its own reading fills the context, not the number of sessions.** Growth per hour follows its tool calls (rank correlation 0.93, 153 hours, M). Messages reach 0.68 and active sessions 0.53, and both fall to 0.1 or less once tool calls are held equal (M). Messages still matter, because they cause the calls.
- **Attention runs out first.** From four writing sessions on, growth per hour stays level at about 150,000 to 180,000 tokens, while messages rise from 27 to 83 an hour. Tool calls for each message fall from 7.8 to 3.5 (M). So each message gets less checking. The days differ in other ways too, so this is a sign and no proof.
- **The wait for compaction is small.** The busiest day had 37 compactions and 616 seconds of waiting in 9.6 hours, 1.8% (M).

## 1 and 2. One owner for each duty

The person owns goal, priority and approvals. The Orchestrator alone holds them for the person. No other role changes them, in any of the four forms.

| Duty | Owner | What it does |
| --- | --- | --- |
| Load, memory, disk, temporary folder in memory | program | reports, and names the session with the most processes |
| Idle, silent or waiting session | program (partly built) | reports |
| Usage pace | program (built) | reports, and holds new orders near the limit |
| Forbidden local test runs | program | refuses before the run, by a hook that also covers subagents |
| Leftover worktrees, branches, temporary files | program | lists them with the command; the session that made them deletes |
| Limits of a project in each order | program | copies them from one file into the order |
| State after a compaction or a restart | program | prints the brief without being asked |
| Goal of the day, size and order of tasks, which worker | Orchestrator | decides |
| Check of a result, answer to a finding | Orchestrator | decides |
| Why a failure repeats; whether a worker or the Orchestrator left the goal | Overseer | suggests, never orders |
| Approvals | the person | the Orchestrator asks and carries the answer |

The program never ends a process, deletes a file or stops a session by itself. It cannot know whether a heavy run is wanted. Its one action is a refusal before a run that the project forbids. That needs a hook. STEER-IT has such hooks for Claude Code today; for Codex and Copilot this part is not measured.

## The four forms against the same day

| What went wrong that day | A: one Orchestrator, program code | B: A and an Overseer that wakes on events | C: a lead, one orchestrator for each project | D: a lead, roles by duty |
| --- | --- | --- | --- | --- |
| Heavy test runs, full temporary folder, leftovers | seen | seen | missed without the program: no project owns the computer | seen, but a model pays for each look |
| A limit got lost between two sessions | stopped by the hook | stopped by the hook | one more handover for each order | one more handover for each finding |
| Idle worker | seen | seen | seen | seen |
| Worker or Orchestrator leaves the goal | **missed** | seen, if the finding wakes it | seen for a worker, missed for the lead | depends on the role |
| Less checking for each message | **missed** | **missed** | helped: messages stay in the project | worse: more sessions write to the lead |
| Added cost | none | one session, asleep most of the time | one session for each project | one session for each duty |

A comes first because every other form needs its program part. B adds the one thing that A cannot do. C answers a different problem, too many messages. D pays a model for 3% of the calls and adds messages where they already hurt.

## 3. Where the limit is

It is neither the number of sessions alone nor the context size. The best single sign is the number of tool calls that the Orchestrator still makes for each message. It fell above four writing sessions (M). Claude Code advises 3 to 5 teammates for most agent teams (V1), which fits, but is about another feature.

Still missing: the same work with 2, 4, 6 and 8 workers, and for each the share of wrong results that the Orchestrator accepted. Until then STEER-IT shows the number and refuses nothing.

## 4. Compaction

**200,000 is not the vendor default.** It is a choice that our own examples show.

| Tool and model | Default | Source |
| --- | --- | --- |
| Claude Fable, Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5 | window 400,000, compacts at about 367,000 | V2 |
| Claude Opus 4.6 and Sonnet 4.6 without the 1M option | 200,000 | V2 |
| Codex with GPT-6.3 Astra or GPT-6.2 Astra | context 272,000; the point of compaction is not stated | V3 |
| Codex with GPT-6.2 Sol | context 500,000; the point of compaction is not stated | V3 |
| Copilot CLI | starts at about 80% of the window in the background, waits at about 95% | V4 |

| Measured for the Orchestrator | Compacts at 167,000 (8 sessions) | At 324,000 to 367,000 (3 sessions) |
| --- | --- | --- |
| Compactions for 1,000 model calls | 17.0 | 4.9 |
| Wait for each compaction | 6.5 s | 2.3 s |
| List price for 1,000 model calls | $58 | $64 |

- **Speed:** 160 of 164 compactions were prepared in the background (M).
- **Cost:** the larger window cost 11% more for each call (M). The sessions ran on different days, so this is a hint. Claude Haiku 5.5 costs five times as much for a prompt above 100,000 tokens (V5), so there a window of 100,000 is right.
- **Lost facts: not known.** The vendor says that accuracy falls as the context grows (V6) and that early instructions can get lost in a compaction (V7). In our counts, repeated commands did not rise after a compaction (31.3% after, 30.9% before, 163 cases, M). That does not show that no fact was lost.

**Decision proposed:** STEER-IT sets no size and leaves the vendor default. Its examples stop showing `200k`. Codex and Copilot keep their defaults, because nothing was measured there.

## 5. What lives outside a context

| What | Where |
| --- | --- |
| Goal of the day, decisions, approvals with the words of the person | orchestration record in the tracker |
| Order with goal, limits and proof; reports of the worker | the task in the tracker |
| Open questions | `steer ask` |
| Who works on what, since when | claims and `steer state` |
| Open findings of the program, with first and last time | a state file of STEER-IT (new) |
| Rules of a project | files of the project, and a hook where a rule can be checked |

The role text asks the Orchestrator to run `steer brief` after a compaction. A session that just lost its memory should not have to remember that. Claude Code can run a hook at that moment and add its output (V8).

Test: a fresh Orchestrator that gets only the brief names each goal, open question, running order and open finding. One missing item fails the test.

## 6. Release 1 and later

**Smallest first step, release 1.** One function reads load, cores, free memory, free disk and the fill of a temporary folder in memory. When a limit is passed, `steer status`, `steer needs`, `steer brief`, `steer overseer check` and the cockpit print one line with the value, the limit and the session with the most processes. No new command: on the busiest day the Orchestrator ran `steer needs` twice (M). First limits (A): load above the number of cores, less than 10% memory or disk free, temporary folder in memory over half full.

**The check that can fail.** A test replays the recorded day: load 1.3 times the cores, temporary folder 57% full. Each of the five places must print both findings and the right session. With load 0.4 and 10% they must print nothing. A value that cannot be read must print `not known`. The test fails today. On GitHub, one started session keeps all cores of the runner busy, and `steer status` must name it within 2 minutes.

| Next | Starts when |
| --- | --- |
| The brief after each compaction, by a hook | release 1, second step |
| Refusal of forbidden test runs, limits copied into orders | after release 1 |
| List of leftovers; the Overseer wakes on a finding that stays open | after release 1 |
| One orchestrator for each project | a person has more than four writing sessions on most days, and the measurement of part 3 confirms the limit |

**What would prove this wrong:** findings are printed and the Orchestrator does not act on them. Then the program must send a message or wake the Overseer sooner. The state file shows it: a finding that stays open for more than 15 minutes (A).

## Sources

Read on 2026-12-22. V1 code.claude.com/docs/en/agent-teams. V2 and V7 code.claude.com/docs/en/model-config and /how-claude-code-works. V3 developers.openai.com/codex/models. V4 docs.github.com, Copilot CLI context management. V5 and V6 platform.claude.com/docs, pricing and context windows. V8 code.claude.com/docs/en/context-window.
