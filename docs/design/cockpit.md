# The cockpit: one lane for each session

Record: steerly-lnxrvm.96044. Status: built, first step of six. Date: 2026-12-22.

A person looks at the cockpit for a second and knows who needs them, who works and since when. They read text only after that. The drawings below show invented projects, names and records.

## The main view

```text
 ! 1 NEEDS YOU    ? 1 question for you   ● 4 work   - 1 idle   · 1 no signal   × 2 ended                                                   8 sessions   20:19   STEER-IT!
   █ needs you   █ works now   █ worked   █ waited for you   ─ idle   ┈ no signal            18:30          19:00          19:30          20:00    now  since 18:08
 ► ! orchard-tools  claude  asks 4m          orchard-u60074      +4  [Space] open              │   ▄▄▄        ▄▄▄▄▄▄▄▄▄▄    ▄▄▄▄▄        ▄▄▄│  ▄▄▄▄▄▄▄  worked 5 times
     permission to run: python3 tools/prices.py --apply --all-suppliers                        │   ███────────██████████────█████────────███┼──███████  41m in all
     Show the bill of each month on one page and let a person download it as a f…              │              │              │              │
                                                                                               │              │              │              │
── work One order of work for all four projects ───────────────────────────────────            │              │              │              │
  ▌ ● works      7m  ◆ Orchestrator  claude                       home-u60037                  │         ▄▄▄▄▄▄▄▄▄  ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄         │     ▄▄▄▄  worked 3 times
  ▌                  Read the weather of the next three days for each field                    │         █████████──███████████████─────────┼─────████  30m in all
  ▌                  Grep: every caller of load_prices                                         │              │              │              │
                                                                                               │              │              │              │
    - idle      15m  ◆ Overseer  claude                                                        │           ▄▄▄▄▄▄▄▄▄▄▄▄▄     │ ▄▄▄▄▄▄▄▄   ▄▄▄▄▄         worked 3 times
                                                                                               │  ─────────█████████████─────┼─████████───█████───────  43m in all
                                                                                               │              │              │              │
                                                                                               │              │              │              │
── harbor Halve the time of the first page ────────────────────────────────────────            │              │              │              │
  ▌ ● works     51m  harbor  claude                             harbor-u60222               ▄▄▄▄▄▄▄▄▄▄▄▄      │    ▄▄▄▄▄▄  ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄  worked 3 times
  ▌                  Open the first page in under a second on a slow phone                  ████████████──────┼────██████──███████████████████████████  1h 24m in all
  ▌                  Agent: review the change of the bill page                                 │              │              │              │
                                                                                               │              │              │              │
    ? asked     38m  harbor-search-index  claude                harbor-u60185                  │              │ ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄         │           worked 1 time
                     Send one mail a day in place of ten                                       │              │ ███████████████████─────────┼─────────  35m in all
                     The page is ready. Shall I also write the text for the                    │              │              │              │
                     export?                                                                   │              │              │              │
                                                                                               │              │              │              │
── orchard Ship the first version of the price list to ten growers ────────────────            │              │              │              │
  ▌ ● works      2m  orchard  claude                           orchard-u60148                  │      ▄▄▄▄▄▄▄▄▄▄▄           ▄▄▄▄▄▄▄▄        │       ▄▄  worked 3 times
  ▌                  Find a name also when it holds a typing mistake of one                    │      ███████████───────────████████────────┼───────██  37m in all
  ▌                  letter                                                                    │              │              │              │
  ▌                  Grep: every caller of load_prices                                         │              │              │              │
                                                                                               │              │              │              │
  ▌ ● works     25m  orchard-roles  claude                  orchard-u60111      +4            ▄▄▄▄▄▄▄▄▄▄▄▄▄   │   ▄▄▄▄ ▄▄▄▄▄▄▄▄▄▄▄▄      ▄▄▄▄▄▄▄▄▄▄▄▄▄  worked 4 times
  ▌                  Move the price list of each supplier into one table and                  █████████████───┼───████─████████████──────█████████████  1h 15m in all
  ▌                  keep the old numbers readable                                             │              │              │              │
  ▌                  Agent: review the change of the bill page                                 │              │              │              │
                                                                                               │              │              │              │
── other ──────────────────────────────────────────────────────────────────────────            │              │              │              │
    · no signal 11m  Codex, no name  window                                                    │              │              │              │           times not known
                                                                                               │            ┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈
                                                                                               │              │              │              │
                                                                                               │              │              │              │





── orchard-tools ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
   State      needs you, 4m, claude, background session, worker
   Task       orchard-u60074      +4  Show the bill of each month on one page and let a person download it as a file
   Goal       Ship the first version of the price list to ten growers
── usage ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
   claude     5h    ━━━━━━━━━━━━━━━━━━━━ 27%  resets in 2h 29m       week  ━━━━━━━━━━━━━━━━━━━━ 41%  resets in 2d 15h                                        read 44s ago
   codex      5h  not reported by Codex                              week  ━━━━━━━━━━━━━━━━━━━━ ≥44% resets in 4d 15h                                     read 2h 30m ago
   copilot                                                           month ━━━━━━━━━━━━━━━━━━━━ ≥3%  ≥60/1900 this machine                                read 1h 56m ago
 [Space] open orchard-tools  [Tab] write to it  [↑↓] choose  [Enter] full screen  [s] new session  [b] goals and tasks  [u] usage  [t] changes  [?] all keys
 STEER-IT!                                                                                                                   F6: next waiting  F9 F10: tabs  F12: cockpit
```

- **Text on the left, time on the right.** They never share a column. One time axis serves all lanes, and the hours stand directly above them.
- **One loud thing.** Orange is only for a session that waits for the person: its block at the top, its lane, its tab and the count in the first line. When nobody waits, only the legend and past waits are orange.
- **A question of a session that stopped** is quieter: yellow text, and a count in the first line. The session does not wait, so it is not orange, and it is not counted as idle.
- **The time stands once.** The number beside the state and the start of the bar in the lane come from the same time.
- **Nothing is guessed.** A state that the tool does not report is `no signal` with a dotted lane.
- **Details below, on request.** The facts of the selected session take at most five lines. `t` opens the last changes in words.

## A session is open

```text
 ! 1 NEEDS YOU    ? 1 question for you   ● 4 work   - 1 idle   · 1 no signal   × 2 ended                                                   8 sessions   20:19   STEER-IT!
   █ needs you   █ works now   █ worked   █ waited for you   ─ idle   ┈ no signal            18:30          19:00          19:30          20:00    now  since 18:08
 ► ! orchard-tools  claude  asks 4m                      orchard-u60074      +4                │   ▄▄▄        ▄▄▄▄▄▄▄▄▄▄     ▄▄▄▄        ▄▄▄│  ▄▄▄▄▄▄▄  worked 5 times
     permission to run: python3 tools/prices.py --apply --all-suppliers                        │   ███────────██████████─────████────────███┼──███████  41m in all
── work One order of work for all four projects ───────────────────────────────────            │              │              │              │
  ▌ ● works      7m  ◆ Orchestrator      claude   Read the weather of the next th…             │         ▆▆▆▆▆▆▆▆▆──▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆─────────┼─────▆▆▆▆  30m, 3 times
    - idle      15m  ◆ Overseer          claude                                                │  ─────────▆▆▆▆▆▆▆▆▆▆▆▆▆─────┼─▆▆▆▆▆▆▆▆───▆▆▆▆▆───────  43m, 3 times
── harbor Halve the time of the first page ────────────────────────────────────────            │              │              │              │
  ▌ ● works     51m  harbor              claude   Open the first page in under a …          ▆▆▆▆▆▆▆▆▆▆▆▆──────┼────▆▆▆▆▆▆──▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆  1h 24m, 3 times
    ? asked     38m  harbor-search-index  The page is ready. Shall I also write t…             │              │ ▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆─────────┼─────────  35m, 1 time
── orchard Ship the first version of the price list to ten growers ────────────────            │              │              │              │
  ▌ ● works      2m  orchard             claude   Find a name also when it holds …             │      ▆▆▆▆▆▆▆▆▆▆▆▆──────────▆▆▆▆▆▆▆▆────────┼───────▆▆  37m, 3 times
  ▌ ● works     25m  orchard-roles       claude   Move the price list of each sup…            ▆▆▆▆▆▆▆▆▆▆▆▆▆───┼───▆▆▆▆─▆▆▆▆▆▆▆▆▆▆▆▆▆─────▆▆▆▆▆▆▆▆▆▆▆▆▆  1h 15m, 4 times
── other ──────────────────────────────────────────────────────────────────────────            │              │              │              │
    · no signal 11m  Codex, no name      window                                                │            ┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈  times not known
── orchard-tools  you only read here, your keys do not go to it ───────────────────────────────────────────────────────────────────────────── [Tab] answer  [Esc] close ──
> Show the bill of each month on one page and let a person download it as a file.

● The new prices are read and checked: 412 lines, 3 suppliers.

  Bash command

    python3 tools/prices.py --apply --all-suppliers

  Do you want to proceed?

  ❯ 1. Yes
    2. No, and tell what to do instead

  Enter to choose
```

Everything that opens stands below the lanes: the screen of a session, the start of a session, the keys, the goals and tasks, a note, the question before a stop. The lanes get smaller and keep their time and their facts. `Space` opens a screen only to read it, so the title says that the keys do not go to it. `Tab` opens it to write.

## Many sessions

```text
 ! 3 NEED YOU    ? 1 question for you   ● 20 work   - 25 idle   · 1 no signal           50 sessions   20:21   STEER-IT!
   █ needs you   █ works now   █ worked   █ waited for you   ─ idle   ┈ no signal                    19:00           now
 ► ! orchard-bill-page  claude  asks 45m                  orchard-u60296       [Space] open         ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄
██ │ permission to run: python3 tools/prices.py --apply --all-suppliers                         ────████████████████████
   ! harbor-price-list  claude  asks 21m                               harbor-u60333            ▄▄  ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄
██ │ Round each line of the bill, or only the total? The two differ by up to 3 cents.           ██──████████████████████
   ! orchard-tools  claude  asks 4m                                orchard-u60074      +4              ▄▄▄▄▄▄    ▄▄▄▄▄▄▄
██ │ permission to run: python3 tools/prices.py --apply --all-suppliers                                ██████────███████
   ? harbor-search-index  38m  The page is ready. Shall I also write the text for the expor…      ────▆▆▆▆▆▆▆▆▆▆────────
── work ────────────────────────        19:00           now  ── meadow ──────────────────────          │
  ● ◆ Orchestrator          7m            ▆▆▆▆▆▆────────▆▆▆    ● meadow-plan-merge-3     7m            │ ▆▆▆───▆▆▆▆▆▆▆▆▆
  - ◆ Overseer             15m            │ ▆▆▆▆▆──▆▆▆▆▆───    ● meadow-photo-grid-2    12m          ─▆▆▆──▆▆▆▆▆──▆▆▆▆▆▆
── harbor ──────────────────────          │                    ● meadow-photo-grid-3    31m    ▆▆▆─▆───┼▆▆▆▆▆─▆▆▆▆▆▆▆▆▆▆
  ● harbor-price-list-4     7m    ▆▆▆▆▆──▆▆▆▆▆───▆▆▆▆▆──▆▆▆    ● meadow-first-page       1h     ───────┼▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆
  ● harbor-typing-help     10m            │▆▆▆▆▆───▆▆▆▆─▆▆▆    - meadow-plan-merge       8m      ▆▆▆▆▆─┼─▆▆▆▆▆▆▆▆▆▆▆▆▆──
  ● harbor                 51m            ┼────▆▆▆▆▆▆▆▆▆▆▆▆    - meadow-plan-merge-2     9m            ┼───▆▆▆▆▆▆▆▆▆▆▆──
  ● harbor-typing-help-2   58m         ▆▆▆▆▆▆─▆▆▆▆▆▆▆▆▆▆▆▆▆    - meadow-first-page-3     9m        ▆▆▆▆┼▆▆▆───▆▆▆──▆▆▆──
  ● harbor-price-list-3     1h            ▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆    - meadow-photo-grid-4    19m        ───▆▆▆▆▆───▆▆▆─▆▆────
  - harbor-price-list-2    30m            │─▆▆────▆▆▆──────    - meadow-first-page-2    33m          ▆▆▆▆▆▆─▆▆▆▆▆───────
  ? harbor-search-index    38m       ────▆▆▆▆▆▆▆▆▆▆────────    - meadow-photo-grid       1h          ──┼────────────────
  - harbor-export-file     50m            ┼▆▆▆▆▆▆──────────  ── orchard ─────────────────────          │
  - harbor-typing-help-4   58m         ▆▆▆┼▆▆▆▆────────────    ● orchard                 2m         ───┼▆▆▆▆▆──▆▆▆─▆▆▆▆▆
  - harbor-export-file-2    1h         ▆▆▆▆────────────────    ● orchard-login-check-2  13m    ▆▆▆───▆▆▆▆▆▆▆▆▆▆▆▆───▆▆▆▆
  - harbor-export-file-3    1h        ──▆▆▆────────────────    ● orchard-roles          25m     ▆▆▆▆▆──┼─▆▆▆──────▆▆▆▆▆▆
  - harbor-typing-help-3    1h       ▆▆▆▆─┼────────────────    ● orchard-undo-delete-4  40m            │───▆▆──▆▆▆▆▆▆▆▆▆
── lantern ─────────────────────          │                    ● orchard-bill-page-2     1h      ──▆▆──┼─▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆
  ● lantern-mail-queue     54m          ▆▆▆▆───▆▆▆▆▆▆▆▆▆▆▆▆    ● orchard-login-check-3   1h       ─────▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆
  ● lantern-color-theme-2  59m         ▆▆▆▆───▆▆▆▆▆▆▆▆▆▆▆▆▆    - orchard-undo-delete     7m            │ ▆▆▆──▆▆▆▆▆▆▆▆──
  ● lantern-color-theme     1h         ───▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆    - orchard-login-check    13m           ▆▆─▆▆▆──▆▆▆▆▆▆▆───
  ● lantern-weather-read-3  1h            ▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆▆    - orchard-bill-page-4    31m       ▆▆▆▆─┼─▆▆▆▆▆▆▆▆───────
  - lantern-mail-queue-2    6m       ▆▆▆▆▆▆────▆▆▆▆────▆▆▆─    - orchard-undo-delete-2   1h    ───▆▆▆▆▆▆▆─▆▆────────────
  - lantern-weather-read-2 10m          ▆▆▆▆──▆▆▆─▆▆▆▆▆▆▆──    - orchard-undo-delete-3   1h         ▆▆─┼────────────────
  - lantern-mail-queue-3   17m    ▆▆▆▆▆──▆▆▆▆▆▆─▆▆▆▆▆▆▆────    - orchard-bill-page-3     1h   ▆▆▆──────┼────────────────
  - lantern-color-theme-3  55m            ▆▆▆▆▆▆───────────  ── other ───────────────────────          │
  - lantern-mail-queue-4    1h          ▆▆▆────────────────    · Codex, no name         11m           ┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈
  - lantern-weather-read    1h     ───────┼────────────────


 claude week 41%   codex week ≥44%   copilot month ≥3%
 [Space] open orchard-bill-page  [Tab] write to it  [F6] next waiting  [↑↓←→] choose  [Enter] full screen  [?] all keys
 STEER-IT!                                                                 F6: next waiting  F9 F10: tabs  F12: cockpit
```

The view gets smaller in this order: fewer lines for each session, two columns of lanes, names without lanes, one line for each project. Each session has a mark or a count at every size.

## What the person cannot do here yet

No key in the cockpit allows a command or answers a question. The next steps, each with its own record: answer a question from the cockpit, bring in a session from another window, safe permissions, settings with a light theme and 16 colors, and results with the history of the steps.

## Sources of the ideas

- One lane for each worker on a shared time axis is the form of the Gantt chart and of the swimlane chart.
- The dark and quiet cockpit of an aircraft: a normal state shows no light, so each light means something.
- The rest comes from the words of the principal on the earlier layouts, and from tests with fresh readers. They saw only the pictures and said who needs them, who works, since when and on what.
