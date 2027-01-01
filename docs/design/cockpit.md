# The cockpit: who needs you, then everything else

Records: steerly-lnxrvm.96044, steerly-lnxrvm.58427. Status: built. Date: 2026-12-23.

A person looks at the cockpit for a second, also from across the room, and knows whether a session needs them. After that they see which sessions run, on what, since when and what was finished.

## The areas

| Area | What it says |
| --- | --- |
| The first row | Who needs the person, said once in words, then how many sessions work, are idle or stopped with an error. "nothing waits for you" stands there in quiet grey and needs proof: each listed session was read, none waits or asked, no task for the person is open, and no wait in another STEER-IT is known, except in a trial. One wait has a name: "Orchestrator waits" when it cannot go on, "Orchestrator asks" when its last answer has a question. Several have a number, "3 waiting". Open tasks for the person follow, "2 tasks for you", in the color of a wait. Sessions without proof follow the known waits, "1 waiting, 2 not checked". An idle session has proof only when its last answer was read and any question mark in it stands at the end of its last line, or before a short choice such as "Yes or no." that ends the line. In a narrow window the number never gives way |
| The top | In the cards, a band with a fixed number of rows. While nothing waits, it shows the timeline. A session that waits, or a question of STEER-IT itself, takes the same rows with a red frame, so the cards do not move: the words of the first row in large letters, the question or the whole command, the reason, the task and the key that answers. Only a long text of a task for the person can make the frame higher. A guess, a session that was not checked and a wait in another STEER-IT never get the frame. The first row names them. In the other views, a frame of its own shows the sessions that wait |
| The line of tabs | In the tab of a session, the words of the first row while the cockpit runs |
| The sessions | One frame for each project in its own color. Each session has a number, name, tool, state, time in that state, task and last step. The time starts where the last unbroken bar of the timeline starts. The goal of the project stands after the word goal |
| The timeline | One lane for each session on one axis, with the hours above and the legend beside it. The window is as short as the oldest bar allows, at most six hours |
| The selected session | Its task, its last answer or calls, and when it worked |
| Finished and next | What each project finished today, and its next task. With a goal of today, this is the first free record that the goal names or that is below a named one, by priority and then by age, also when it is in another project. A project without a tracker of its own uses the one of the workspace. When none is free, it says "the goal has no free record", but only when every tracker was read. Without a goal, it is the first record that is ready to start |
| The usage | One bar for each limit of each tool, with a gap between the bars. It never shares a line with the keys |
| The last line | Only keys that work now |

## The look of each state

One word for each state, the same on every page. Each state has a color, a sign and a form, so that it reads without color and from far away.

| State | Sign | Color | Card | Name, number |
| --- | --- | --- | --- | --- |
| asks you: a known question or approval waits for the person | `!` | red | A heavy frame, a full bar `█` across the line of the state | red |
| may ask: the text of an answer that nobody answered looks like a question, a guess that calls nobody. It stays while the session works on and after a look at its tab | `?` | light grey | A thin edge `┃` at the left, a thin line `━` across the line of the state | light grey |
| works | `●` | green | A thin edge `┃` at the left, a thin line `━` across the line of the state | green |
| error: its last turn stopped with an error | `▲` | amber | A thin edge `┃` at the left, a thin line `━` across the line of the state | amber |
| idle | `○` | grey | No edge, no line | grey |

The number and the name have the color of the state in the cards, the board, the list and the lanes. The lanes show the sign before the number. In the timeline a wait and a question have a stretch each, and the legend names both. Idle sessions that share one box have their sign in the title of the box. With `NO_COLOR` the signs stay, and the timeline fills a wait with `!` and a question with `?`. When the window has no room for a session, the last line says so. In the cards it names the number of the session behind the sign of its state, as far as the line has room. The board and the list give counts there, and the board also names the numbers of the sessions that wait. The counts of a page never count a session with an error as idle.

## The views

| Window | View |
| --- | --- |
| At least 150 columns and 46 rows | Cards. `Space` changes to the board and back |
| At least 150 columns and 34 rows | The board, one row for each session |
| At least 72 columns and 18 rows | A list with lanes |
| Smaller | A plain list |

This is the front page. `Space` (the board), `d` (details), `t` (last changes) and `e` (ended sessions) show another view. While one of them shows, the line of keys names `Esc`, which goes back to the front page. The first line names each page but the front page, in the words of the line of keys: board, details, changes or ended sessions. In a narrow line, a wait or a question of any session comes before that name and before the calm counts, and a count without room leaves the sign `…`. The goals and tasks have their name on their own frame, and the line of keys always names `b` from 80 columns up, as "goals" where the long name has no room. When something is open over the view, such as a box, the goals or the screen of a session, `Esc` closes that first and keeps the view. The line of keys counts each open page: "front page", "2 times to front page" or "3 times to front page".

The state that a person chose (view, selected session, open panel) is apart from the drawing. An open panel, such as the keys or the goals, stands in a frame of its own. A short question or note stands in one box in the middle of the page, with the page behind it drawn dim. The box is as large as its text. When its whole text has no room there, the frame below the list shows it. The cockpit draws the box itself, so it needs no window of tmux.

## Rules

- **One loud thing.** Red and amber are only for a session that needs the person. A project color is never red, amber or the green of work. The sign and the words say the same without color.
- **The person reads before they approve.** A command that waits shows whole, or the cockpit says that it is cut and does not count it as shown. `y` still opens its page, which shows the whole command.
- **No key allows a command.** `y` only opens the page where the passkey allows it.
- **A number belongs to its session.** It stays when others end and after a restart of the cockpit. Ten minutes after its session ended, it is free again. When numbers moved less than 0.4 seconds ago, a typed digit means the session that the person saw.
- **Nothing is guessed.** The cockpit never says that no session needs the person, because it cannot find each question in free text. A state that the tool does not report is `no signal`. A value that was not read yet says so. A time stands only where STEER-IT measured it.
- **An ended session does not stay as a running one.** STEER-IT reads the list of Claude Code again when a session file changes, when the process of a listed session is gone, and at least every 30 seconds. "Still runs in the background" stands only for a session whose process is not known to be gone. The closed tab of an ended session does not count for a new session of the same name that has a tab of its own.
- **Nothing is dropped.** What does not fit is counted, with the way to reach it.
- **The view never moves by itself.** A session that starts to wait changes the top, not the place of the others.
- **The terminal keeps its colors.** STEER-IT sets text colors only.

## Which task a session shows

A session can hold several records. STEER-IT looks at the records in progress first, and at the open ones only when there are none. Of these it names the one with the newest sign: its claim, a commit that names it, or the report of the session. `+4` counts the others.

## Sessions of another STEER-IT

A test or a second installation can run its own STEER-IT with its own runtime folder. Its sessions get no number, card or lane here. The cockpit counts them in one line. When it cannot read where a session belongs, the session stays in view.

When one of them waits, the first row counts it, and a line above the last row says who waits, how to get there, and in which folder. The folder comes last, so that a narrow window cuts it before the way. The way is a command that works in any terminal, `claude attach` with the number of the session, or the window of the session itself. Further waits follow with their names.

A STEER-IT whose runtime folder lies below the temporary folder is a trial. A session of Claude Code whose id starts with `57ee1747-7e57-8` is a trial too: `scripts/claude_trial.py` gives this id, and a name, a folder or a text of a session never makes it a trial. Nobody has to answer a trial, so its waits and its missing signals leave the first row alone. One quiet line names the trial sessions that wait, so that nothing is hidden. A low window gives its rows to the sessions of this cockpit: below 18 rows the quiet line goes, and below 14 rows both go. The first row still counts a real wait. A trial can then be out of sight. A long open question of STEER-IT itself can take the rows of both lines too. A real STEER-IT with its runtime folder in the temporary folder counts as a trial too, because the cockpit knows only the folder.

## What the person cannot do here yet

No key in the cockpit answers a question directly: the person types into the session with `Tab`. A light theme and 16 colors are not built.

## Sources of the ideas

- One lane for each worker on a shared time axis is the form of the Gantt chart and of the swimlane chart.
- The dark and quiet cockpit of an aircraft: a normal state shows no light, so each light means something.
- The rest comes from the words of the principal on the earlier layouts, and from tests with fresh readers. They saw only the pictures and said who needs them, who works, since when and on what.
