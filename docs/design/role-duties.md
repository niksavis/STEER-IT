# Who does what: program, Orchestrator, Overseer

Record: steerly-u1elm.66264.12327. Status: proposal, no code. Date: 2026-12-22.

**Recommendation.** Keep one Orchestrator and let program code do the watching. The program puts a finding in front of the Orchestrator with the next message that it gets, so that nobody has to ask. The Overseer stays optional and keeps the questions that need judgement. Add no roles by duty. Do not add a second level of orchestrators until a measurement shows where the limit is.

Marks: **M** measured by a script that prints counts, **V** from a vendor document, **R** reported and not checked, **A** assumed. The measurements come from one person, 11 Orchestrator sessions in 15 days, all Claude Opus. "The busiest day" is the last of them: 9.6 hours, up to 7 other sessions (R), 257 messages from sessions, 37 compactions (M).

## What the facts say about the hypothesis

The hypothesis: the Orchestrator has no room for watching, because its context is full. So the number of workers depends on the context size.

- **Watching did not fill the context.** On the busiest day, 24 of about 5,100 tool calls read load, memory or disk (M). A stress run of 8 minutes with a load above the number of cores went unseen (R). Nothing in STEER-IT reads these values (M).
- **A command that shows a finding is not enough.** `steer status`, `needs`, `brief` and `overseer check` ran in 5% of all spans of 8 minutes (M). A message or a timer reached the Orchestrator in 96% of all spans of 6.5 minutes, and in 73% to 98% on the other days (M).
- **Context growth goes with its tool calls** (rank correlation 0.93 over 153 hours). Messages (0.68) and active sessions (0.53) add almost nothing once tool calls are held equal (M). Messages probably act through the calls that they cause.
- **No limit was found.** Calls for each message fall with more writing sessions on some days and rise on others (-0.87 to 0.48, M).

## 1 and 2. One owner for each duty

The person decides goal, priority and approvals. The Orchestrator is the only role that proposes, records and carries them. This holds in all four forms.

| Duty | Owner | What it does |
| --- | --- | --- |
| Load, memory, disk, temporary folder in memory | program (new) | reports |
| Idle, silent or waiting session | program (partly built: an idle session counts only when it saved a question) | reports |
| Usage pace | program (built, needs usage readings from another tool) | reports, holds orders near the limit |
| Forbidden local test runs | program (new) | refuses before the run, also for subagents |
| Leftover worktrees, branches, temporary files | program (new) | lists them; the session that made them deletes |
| Limits of a project in each order | program (new) | copies them from one file |
| Brief after a start or a compaction | program (built) | refuses orders until the Orchestrator read it |
| Goal, priority, approvals | the person | decides |
| Size and order of tasks, which worker, check of a result, answer to a finding | Orchestrator | decides |
| Why a failure repeats; whether a worker or the Orchestrator left the goal | Overseer | suggests, never orders |

The program never ends a process, deletes a file or stops a session, because it cannot know whether a heavy run is wanted. Its only action is a refusal. Refusals and findings need a hook. STEER-IT adds one to the Orchestrator in Claude Code today. For Codex and Copilot this is not measured.

## The four forms against the busiest day

Every form gets the same program part. Without it, each form misses the first row.

| What went wrong | A: one Orchestrator | B: A and an Overseer that wakes on events | C: a lead, one orchestrator for a group of projects | D: a lead, roles by duty |
| --- | --- | --- | --- | --- |
| Heavy tests, full temporary folder, leftovers, idle worker | seen (A) | seen (A) | seen (A) | seen (A) |
| A limit got lost between two sessions | refused by the hook | refused by the hook | the same, with one more handover for each order | the same, with one more handover for each finding |
| A worker or the Orchestrator leaves the goal | missed | may be seen; no event for it is known yet | a worker: may be seen; the lead: missed | depends on the role |
| Many messages for one session | not solved | not solved | shared | more messages to the lead |

**B** exists today with a clock of 2 hours instead of events. **C** is not possible today: STEER-IT allows one Orchestrator for each user. **D** adds messages, and no duty above needs it.

## 3. Where the limit is

Not known. The counts do not support a number of sessions, and they do not show the context size as the cause. Claude Code advises 3 to 5 teammates for its agent teams (V1), which is another feature.

Missing measurement: the same tasks with 2, 4, 6 and 8 workers. Count the hours that workers were idle, the wrong results that the Orchestrator accepted, and its calls for each message. Until then STEER-IT refuses no number.

## 4. Compaction

**200,000 is not the vendor default.** It is a choice that the examples of STEER-IT show.

| Tool and model | Default | Source |
| --- | --- | --- |
| Claude Fable, Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5 | model limit 1M; compacts at about 367,000, in some cases later | V2 |
| Claude Opus 4.6 and Sonnet 4.6 without the 1M option | 200,000 | V2 |
| Codex: GPT-6.3 and 6.2 Astra; GPT-6.2 Sol | context 272,000; 500,000. Point of compaction not stated | V3 |
| Copilot CLI | starts at about 80% in the background, waits at about 95% | V4 |

- **Speed:** no clear difference. The median wait is 0.0 s below 250,000 tokens and 0.1 s above. Waits over 10 seconds: 22 of 147 below, 0 of 18 above (M). On the busiest day all waits took 616 seconds, 1.8% of the time (M).
- **Cost:** no clear difference. 1,000 model calls cost $42 to $81 at list price in 8 sessions with the small size, and $63 to $68 in 3 sessions with the larger one (M).
- **Lost facts: not known.** The vendor says that accuracy falls as the context grows (V5) and that early instructions can get lost in a compaction (V6). Repeated commands did not rise after a compaction (31.3% after, 30.9% before, 163 cases, M), but that proves little.
- **Above 400,000, and for other models:** not measured.

**Proposed:** STEER-IT sets no size and keeps the default of each vendor. Its examples stop showing `200k`. The person can still choose one.

## 5. What lives outside a context

Built: goal, decisions, approvals in the words of the person and the handover are on the orchestration record in the tracker. Orders and reports are on the task. Open questions are in `steer ask`, and who works on what is in the claims and `steer state`. Missing: rules that a program can check live only in texts, and need a hook.

STEER-IT sees a compaction only when `steer hook --state` runs. The person sets that up by hand today. The start of the Orchestrator should add it.

Test: a fresh Orchestrator that gets only the brief names each goal, open question and running order. One missing item fails the test.

## 6. Release 1 and later

**Smallest first step.** `steer start --role orchestrator` adds `steer hook --state` to the session. At each prompt the hook reads load, cores, free memory, free disk and the fill of a temporary folder in memory. When a limit is passed, it adds one line with the value and the limit. `steer status` prints the same line. First limits (A): load of the last minute above the number of cores, less than 10% memory or disk free, temporary folder over half full. The line names no session, because the program cannot yet know the cause. Linux and Claude Code first; elsewhere it says `not known` once.

**The check that can fail.** On GitHub, twice as many busy processes as cores run for 3 minutes. A prompt event then goes to the hook, and its answer must hold the load line. Without the load it must hold nothing. A value that cannot be read gives `not known`. This fails today, because nothing reads the load. Then one real Orchestrator gets a message from a worker while a limit is passed, and the line must be in its context.

| Then, in this order | Release |
| --- | --- |
| Finding "idle, holds an open task, N minutes". It needs a timer, because an idle team sends no message | 1 |
| Refusal of forbidden test runs; limits copied into each order | after 1 |
| Name the session, by processor time and only when it caused most of the load; list of leftovers | after 1 |
| Overseer wakes on an event, once a countable sign of a lost goal is known | open |
| Form C | open, after the measurement of part 3 |

**What would prove this wrong:** the Orchestrator gets findings and does not act on them.

## Dissent

- *Simplest form:* cut the later forms and the wake of the Overseer from the design. Kept, but without a date.
- *Ten workers:* the idle worker belongs in the first step. It is the second, because it needs a timer.

## Sources

Read on 2026-12-22. V1 code.claude.com/docs/en/agent-teams. V2 the same site, /model-config. V3 developers.openai.com/codex/models. V4 docs.github.com, Copilot CLI context management. V5 platform.claude.com/docs, context windows. V6 code.claude.com/docs/en/how-claude-code-works.
