# Goals

STEER-IT has two kinds of goals:

- A **goal that runs** says where the workspace or a project is going. It runs until you end it or confirm that it is reached. The page of goals in the cockpit shows it, with the running sessions that took a task of it.
- A **goal of today** says what a project delivers today. It ends with the day. The check of orders uses it. The page of goals calls it "Order goal of today" and names who confirmed it: you, the Orchestrator, or, in quotation marks, the name that your own [`confirm` program](#settings-that-you-can-add) gives. When an agent wrote the goal of today down for you, the page says "you, says an agent".

## Start goals that run

1. Write the goals in a file, for example `goals.toml`. A goal without `project` belongs to the workspace and can have parts.

   ```toml
   [[goal]]
   title = "Open the shop"
   goal = "A customer can order and pay on the start page."
   since = 2026-01-31
   next = "The first paid order"

   [[goal.part]]
   title = "Payment"
   goal = "A customer can pay with a card."
   records = ["shop-12", "shop-15"]

   [[goal]]
   project = "launch"
   title = "Start page"
   goal = "The start page is online."
   ```

2. Run this in a new terminal in the workspace. A command that you type with `!` in the chat of an agent does not count:

   ```sh
   steer goal start --file goals.toml
   ```

3. STEER-IT shows each goal and asks once. Only `yes` or `y` starts them. With any other answer, no goal starts.
4. Press `b` in the cockpit to see them.

`title` and `goal` are needed. `since` is the day from which the goal counts; without it, that is today. `records` names the tasks that belong to the goal, and the page counts the tasks below each of them. It counts a named task itself only when no task is below it. `next`, `reason` and `proposed_by` are texts that the page shows.

The goals are stored in the task store of the workspace, in a task with the title "Goals of this workspace". Who can read the task store can read the goals. When you share or publish the task store, you share the goals with it. STEER-IT writes your yes to its own folder on this computer first. When the task store cannot be reached, the yes stays there, and the cockpit tries again about every 30 seconds. The page then says "not stored yet" and why.

`steer goal start` refuses a goal with the same title that runs already, a text with a path or a secret that the task store would hide, and every start inside a coding agent. The task store does not know each form of a path or a password, so read the text before you answer yes. An agent can write to the task store itself, but the page does not count a goal that an agent wrote there. A program of your user account that sets out to look like you can still get around this.

## Add, change or end a goal in the cockpit

1. Press `b` to open the page of goals, and choose a goal with `↑` and `↓`.
2. Press one of these keys:
   - `a` adds a goal. The field "Belongs to" says where: the workspace, a part of a goal of the workspace, or a project. Change it with `←` and `→`.
   - `c` changes the goal. When the goal has ended, the change starts it again.
   - `x` ends the goal. Choose "reached" or "stopped, without being reached".
3. Fill in the fields. `Tab` goes to the next field. `Enter` checks the form and does not start a new line. To write more than one line in the field "Goal", paste the text. A change and an end need a reason.
4. Press `Enter`. STEER-IT shows what it will store. For a change, it shows the old and the new text. Nothing is stored yet.
5. Press `y` to store it, or `Esc` to go back to the form. When the text is longer than the window, press `↓` to read on before you answer.

STEER-IT refuses a text with a path or a secret, a text that is too long for the task store, and a day that has not come yet. It also refuses your yes when the goal was changed while the form was open. Close the form then and start again. The form does not work in a cockpit inside a coding agent.

When you end a goal, its parts go on until you end each of them. The earlier texts stay: choose the goal and press `Enter` to read each change with its time, its reason and the text before it.

A change that is not stored yet waits on this computer. Press `x` on the goal to discard it. STEER-IT first reads the task store, and does not discard a change that is stored already. Changes that you confirmed with one yes are discarded together.

When two computers changed the same goal, the page shows both versions. Press `c` on the goal, choose the version that stays, and give a reason.

## Goals that an agent proposes

A coding agent cannot set, change or end a goal that runs. It can propose one:

```sh
steer goal propose --title "Open the shop" --text "A customer can order and pay on the start page." --reason "The payments are ready"
steer goal propose --goal "Open the shop" --text "A customer can order, pay and return." --reason "Returns were asked for"
steer goal propose --goal "Open the shop" --reached --reason "The first order was paid"
```

`--project` or `--part-of` says where a new goal belongs. Without them, it belongs to the workspace. `--next`, `--records` and `--since` are optional, and `--stopped` proposes to stop the goal.

The last lines of the cockpit then name the proposal. Press `v` to read it. The question shows which session proposed it, its reason, and for a change the old and the new text. It cuts no text: every line can be read with `↓`.

- `y` stores it. It counts only after the last line was on the screen, so press `↓` when the text is longer than the box.
- `n` refuses it. For 90 days from your answer, STEER-IT does not ask you about the same proposal again. With another text or another reason, or after a change of the goal, it is a new proposal.
- `Esc` closes the question, and the proposal waits. It does not end with the day. When more proposals wait, the next one is named first.

A newer proposal for the same goal takes the place of the older one, and a new goal that you store also answers every proposal for a new goal with the same title before it. When the goal is changed in the meantime, STEER-IT no longer offers the proposal. A proposal that the task store cannot take can only be refused. While 20 proposals wait, STEER-IT takes one more only for a goal that has one already. A Codex or Copilot session that STEER-IT starts cannot see the proposals of Claude Code, so it counts only those of Codex and Copilot. It also does not learn that you refused a text of Claude Code. When it proposes that text, the command takes it, and STEER-IT does not ask you. Proposals stay on this computer, and only a yes writes to the task store. The name of the session comes from the session itself. A program of your user account that writes these files itself, or that sets out to look like you or like another session, can still get around this.

## Goals of today

A goal says what a project delivers today and how you see that it is done. `steer send --order` needs a goal of today for the project of the order.

### Set a goal yourself

Run this in a terminal in the workspace. STEER-IT shows the goal and asks yes or no. Only yes writes it.

```sh
steer goal set --repo launch --goal "Put the start page online" --proof "git -C launch log -1"
```

The proof is one `gh`, `git` or `basicly` command that names the project. A project has one goal for each UTC day. To change it, add `--replace`.

### Confirm a goal that the Orchestrator asks for

The Orchestrator runs the same command. Then no question shows in its session. STEER-IT keeps the request, and `steer status` says that a goal waits. Read and answer it in a terminal in the workspace:

```sh
steer goal confirm
```

- `yes` writes the goal on the orchestration record.
- `no` refuses it. No tool can ask for the same goal again on that day.
- Any other answer, or Ctrl-C, leaves it waiting.

This works for an Orchestrator in Claude Code, Codex and Copilot. `steer goal confirm` refuses inside a coding agent. A program of the same user can still pretend to be your terminal, so this stops a mistake and not an attack.

A request holds the goal, the proof and a digest of both. When one of them changes before you answer, STEER-IT refuses the request and writes nothing. It does the same when the project gets another goal while the question is open, and when the text holds characters that a terminal does not show. A request ends with its UTC day, or when you set a goal for the project yourself.

### Settings that you can add

Without settings, you alone decide about each goal. The section `[goal]` of `.steer-it/workspace.toml` can add two things:

- `record` names the record whose section `## Repository goals` lists the anchors. Each goal must then name a record under an anchor. The Orchestrator in Claude Code can then also confirm a goal itself, with `--by-orchestrator`. STEER-IT must [prove that session as Orchestrator](usage.md#ask-for-a-decision); the name alone is not enough.
- `confirm` names a program in the workspace that asks you, in place of `steer goal confirm`. It needs `record` too.

[Check a goal](usage.md#check-a-goal) describes both.
