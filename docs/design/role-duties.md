# Who does what: program, Orchestrator, Overseer

Record: steerly-u1elm.66264.12327. Status: form A decided, no code yet. Date: 2026-12-22.

**Recommendation.** Keep one Orchestrator and let program code do the watching. The program puts a finding in front of the Orchestrator at its next prompt, so that nobody has to ask. The Overseer stays optional and keeps the questions that need judgement. Add no roles by duty.

**The open weak point:** this form does not solve many messages for one Orchestrator. Tried first: fewer messages. A worker reports only done, blocked or needs a decision, and the program shows the rest. A second level of orchestrators comes only when that is not enough and a measurement shows where the limit is.

Marks: **M** measured by a script that prints counts, **V** from a vendor document, **R** reported and not checked, **A** assumed. All measurements come from one workspace, one model family (Claude Opus) and few sessions.

## What the facts say about the hypothesis

The hypothesis: the Orchestrator has no room for watching, because its context is full.

- **Confirmed: the watching does not happen.** On a busy day, fewer than 1 in 200 tool calls read load, memory or disk (M). A stress run of several minutes with a load above the number of cores went unseen (R). Nothing in STEER-IT reads these values (M).
- **Not confirmed: a full context is the cause.** The remedy is the same: the watching must not depend on the Orchestrator.
- **A command that shows a finding is not enough.** `steer status`, `needs`, `brief` and `overseer check` ran in 5% of all spans of 8 minutes. A message or a timer arrived in 96% of all spans of 6.5 minutes, and in 73% to 98% on other days (M). These are arrivals. That the hook runs at each of them is assumed (A).
- **Context growth goes with its tool calls** (rank correlation 0.93). Messages (0.68) and active sessions (0.53) add almost nothing once tool calls are held equal (M). They probably act through the calls that they cause.
- **No limit was found.** With more writing sessions, the calls for each message fall in most sessions and rise in others (-0.87 to 0.48). All hours together give -0.51 from four writing sessions on, but that value mixes different days (M).

## 1 and 2. One owner for each duty

The person decides goal, priority and approvals. The Orchestrator is the only role that proposes, records and carries them, in all four forms. Exception, off by default: with the `record` setting, it may confirm a goal under a goal record.

| Duty | Owner | What it does |
| --- | --- | --- |
| Load, memory, disk, temporary folder in memory | program (new) | reports |
| Idle, silent or waiting session | program (partly built: an idle session counts only when it saved a question) | reports |
| Usage pace | program (built, needs usage readings from another tool) | reports, holds orders near the limit |
| Forbidden local test runs | program (new) | refuses before the run, also for subagents |
| Leftover worktrees, branches, temporary files | program (new) | lists them; the session that made them deletes |
| Limits of a project in each order | program (new) | copies them from one file |
| Brief after a start or a compaction | program (partly built) | refuses the order commands of `steer` until the Orchestrator read it |
| Goal, priority, approvals | the person | decides |
| Size and order of tasks, which worker, check of a result, answer to a finding | Orchestrator | decides |
| Why a failure repeats; whether a worker or the Orchestrator left the goal | Overseer; nobody when none runs | suggests, never orders |

The program never ends a process, deletes a file or stops a session, because it cannot know whether a heavy run is wanted. Refusals and findings need a hook. STEER-IT adds one to the Orchestrator in Claude Code today. For Codex and Copilot this is not measured.

## The four forms against the same busy day

Every form gets the same program part. Without it, each form misses the first row.

| What went wrong | A: one Orchestrator | B: A and an Overseer that wakes on events | C: a lead, one orchestrator for a group of projects | D: a lead, roles by duty |
| --- | --- | --- | --- | --- |
| Heavy tests, full temporary folder, leftovers, idle worker | seen (A) | seen (A) | seen (A) | seen (A) |
| A limit got lost between two sessions | refused by the hook (A) | refused by the hook (A) | the same, with one more handover for each order | the same, with one more handover for each finding |
| A worker or the Orchestrator leaves the goal | missed | may be seen; no event for it is known yet | a worker: may be seen; the lead: missed | depends on the role |
| Many messages for one session | **not solved**; fewer messages first | not solved | shared | more messages to the lead |

**B** exists today with a clock of 2 hours instead of events. **C** is not possible today: STEER-IT allows one Orchestrator for each user. **D** adds messages, and no duty above needs it.

## 3. Where the limit is

Not known. The counts support neither a number of sessions nor the context size as the cause. Claude Code advises 3 to 5 teammates for its agent teams (V1), which is another feature.

Missing measurement: first read it from days that already happened, as idle hours of workers against the number of workers. If that is not enough, run the same tasks with 2, 4, 6 and 8 workers, after release 1. Until then STEER-IT refuses no number.

## 4. Compaction

**200,000 is not the vendor default.** It is a choice that the examples of STEER-IT show.

| Tool and model | Default | Source |
| --- | --- | --- |
| Claude Fable, Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5 | model limit 1M; compacts at about 367,000, in some cases later | V2 |
| Claude Opus 4.6 and Sonnet 4.6 without the 1M option | 200,000 | V2 |
| Codex: GPT-6.3 and 6.2 Astra; GPT-6.2 Sol | context 272,000; 500,000. Point of compaction not stated | V3 |
| Copilot CLI | starts at about 80% in the background, waits at about 95% | V4 |

- **Speed:** no clear difference found. The median wait is 0.0 s below 250,000 tokens and 0.1 s above. Waits over 10 seconds: 15% below, none above (M). On the busy day, waits took 1.8% of the time (M).
- **Cost:** no clear difference found. The list price for each model call with the larger size lies inside the range of the smaller one (M).
- **Lost facts: not known.** The vendor says that accuracy falls as the context grows (V5) and that early instructions can get lost in a compaction (V6). Repeated commands did not rise after a compaction (31.3% after, 30.9% before, M), but that proves little.
- **Above 400,000, and for other models:** not measured.

**Decided:** STEER-IT sets no size and keeps the default of each vendor. The person can choose one in the start dialog, and one example shows it as a choice, not as advice.

## 5. What lives outside a context

Built: goal, decisions, approvals in the words of the person and the handover are on the orchestration record in the tracker. Orders and reports are on the task. Open questions are in `steer ask`, and who works on what is in the claims and `steer state`. Missing: rules that a program can check live only in texts, and need a hook.

STEER-IT sees a compaction only when `steer hook --state` runs, which the person sets up by hand today. Test: a fresh Orchestrator that gets only the brief names each goal, open question and running order. One missing item fails the test.

## 6. Release 1 and later

**Smallest first step.** `steer start --role orchestrator` adds `steer hook --state` to the session. At each prompt the hook reads load, cores, free memory, free disk and the fill of a temporary folder in memory. When a limit is passed, it adds one line with the value and the limit. `steer status` prints the same line. The line names no session, because the program cannot yet know the cause. Linux and Claude Code first; elsewhere it says `not known` once.

First limits (A): less than 10% memory or disk free, or the temporary folder over half full. For load, the average of 1 minute is above the number of cores and the average of 5 minutes is above three quarters of it. From zero, 1.3 times the cores gives a line after about 4 minutes, twice the cores after 2.4, and 8 times after half a minute (calculated). So an ordinary short peak gives none.

**The check that can fail.** On GitHub, the answer of the hook to a prompt event holds no load line. Then twice as many busy processes as cores run for 3 minutes, and the answer must hold the load line. A value that cannot be read gives `not known`. This fails today, because nothing reads the load. Then the builder sends a message to one real Orchestrator while a limit is passed, and notes on the record whether the line arrived.

| Then, in this order | Release |
| --- | --- |
| Finding "idle, holds an open task". It needs a timer, because an idle team sends no message | 1 |
| Workers report only done, blocked or needs a decision | after 1 |
| Refusal of forbidden test runs; limits copied into orders | after 1 |
| Name the session that caused most of the load; list of leftovers | after 1 |
| Overseer wakes on an event, once a countable sign of a lost goal is known | open |
| Form C | open, when fewer messages do not help and part 3 has an answer |

**This is wrong if** the Orchestrator gets findings and does not act on them.

## Dissent

One reviewer wants the later forms and the wake of the Overseer cut from the design. They stay, without a date. One wants the idle worker in the first step. It comes second, because it needs a timer.

## Sources

Read on 2026-12-22. V1 code.claude.com/docs/en/agent-teams. V2 the same site, /model-config. V3 developers.openai.com/codex/models. V4 docs.github.com, Copilot CLI context management. V5 platform.claude.com/docs, context windows. V6 code.claude.com/docs/en/how-claude-code-works.
