import argparse
import os
import sys
from pathlib import Path

from steer_it import answer, aside, beside, beside_build, beside_run, brief, bring, bring_wait, clean, cockpit_change, cockpit_choose, cockpit_page, cockpit_print, cockpit_state, cockpit_tab, cockpit_turn, consent, control, controls, coordinator, decision, doctor, engine, facts, goal_propose, goal_set, goal_start, goals, guard, health, home, hook, idle, json_answer, keepalive, keys, kept_tabs, ledger, lessons, mail_command, memory, memory_about, memory_entries, migration, move, needs, note_command, overseer, own_tab, pace, pace_report, prompts, question, ready, report, restart, room, room_command, seat, seat_hook, send, setup, shadow, start_steps, state, status, tracker, up, update, verifier, version, wake, watch, workspace
from steer_it.session import NAMES, SourceError, checked_name


class _Titled(argparse.ArgumentParser):
    def format_help(self) -> str:
        return f"STEER-IT! One cockpit for your coding agents\n\n{super().format_help()}"


def _version() -> str:
    found = version.number()
    return f"STEER-IT {found}" if found else "STEER-IT, run from its source folder, without a version"


def _of_a_second() -> str:
    if sys.argv[1:2] == ["beside"]:
        os.environ.pop(beside.VARIABLE, None)
    try:
        beside_build.hand_over(sys.argv[1:])
    except ValueError as error:
        return f"{beside.VARIABLE}: {error}"
    if beside.name() and engine.MARK not in os.environ and (home.opens() or home.plain() or sys.argv[1:2] == ["watch"]):
        return f"{beside.name()} has one cockpit. Open it with: steer beside {beside.name()}"
    return ""


def main() -> int:
    if why := _of_a_second():
        print(f"steer: {why}", file=sys.stderr)
        return 2
    if home.opens():
        return home.host()
    if home.plain():
        return home.run()
    prog = Path(sys.argv[0]).name if Path(sys.argv[0]).name in NAMES else "steer"
    bound = keys.now()
    parser = _Titled(prog=prog, description=f"{prog} alone opens the cockpit on your workspace, in a tmux of its own with a tab for each session. {prog} --plain opens it without tabs, and then tmux is not needed. In the tabs, {bound.either(keys.COCKPIT)} switches between the cockpit and a session, {bound.either(keys.PREVIOUS)} shows the previous tab and {bound.either(keys.NEXT)} the next one, {bound.either(keys.WAITING)} goes to the session that has waited longest for you, and a click on a tab shows it.")
    parser.add_argument("--version", action="version", version=_version(), help="print the version and end")
    if sys.argv[1:] in ([], [home.HOST], [home.PLAIN]):
        print(f"{prog}: the cockpit needs a terminal. To see your sessions here, run: {prog} needs. For all commands, run: {prog} --help", file=sys.stderr)
        return 2
    commands = parser.add_subparsers(dest="command", required=True, parser_class=argparse.ArgumentParser)
    command = commands.add_parser("needs", help="list the sessions that wait for you and the idle ones, newest first")
    command.set_defaults(run=needs.run)
    command.add_argument(
        "--json", dest="run", action="store_const", const=needs.run_json, help="print the list as JSON for another program"
    )
    command = commands.add_parser("watch", help="show the same list in the whole terminal and keep it current")
    command.set_defaults(run=watch.run)
    of_cockpit = commands.add_parser("cockpit", help="what an agent or a person can do with the open cockpit").add_subparsers(required=True)
    command = of_cockpit.add_parser("state", help="print the sessions of steer needs --json, and as screen what the open cockpit shows: the page, the open box, the toggles, the chosen session, the visible part of a long page and the size; only a person in a terminal and the Orchestrator or the Overseer that STEER-IT started get the screen; it only reads")
    command.set_defaults(run=cockpit_state.run)
    command = of_cockpit.add_parser("choose", help="select one session in the open cockpit, as a key does; it opens nothing and answers nothing. Only a person in a terminal and the Orchestrator that STEER-IT started can do it, not while the person uses the cockpit, and the cockpit shows who did it. Prints one JSON line")
    command.set_defaults(run=cockpit_choose.run)
    target = command.add_mutually_exclusive_group(required=True)
    target.add_argument("name", nargs="?", help="the name or the id of a session, as steer cockpit state prints it")
    target.add_argument("--next-waiting", action="store_true", help="the next session that waits for the person")
    target.add_argument("--role", choices=("orchestrator",), help="the session with this role")
    only = "Only a person in a terminal and the Orchestrator that STEER-IT started can do it, not while the person uses the cockpit, and the cockpit shows who did it. Prints one JSON line with the page, the toggles and the visible part after the drawing"
    command = of_cockpit.add_parser(cockpit_turn.SHOW, help=f"open one page of the open cockpit: the cards, the board or the goals. {only}")
    command.set_defaults(run=cockpit_change.run, action=cockpit_turn.SHOW)
    command.add_argument("page", choices=cockpit_turn.PAGES)
    command = of_cockpit.add_parser(cockpit_turn.SET, help=f"show or hide one part of the open cockpit until it closes; the choice of the person on the disk stays. {only}")
    command.set_defaults(run=cockpit_change.run, action=cockpit_turn.SET)
    command.add_argument("name", choices=tuple(cockpit_turn.SETTINGS))
    command.add_argument("state", choices=("on", "off"))
    command = of_cockpit.add_parser(cockpit_turn.SCROLL, help=f"scroll the list or the goals of the open cockpit; the selected session stays. {only}")
    command.set_defaults(run=cockpit_change.run, action=cockpit_turn.SCROLL)
    command.add_argument("by", type=cockpit_change.lines, metavar="N", help=f"the lines to scroll, down when above 0 and up when below 0, at most {cockpit_turn.FARTHEST}")
    command = of_cockpit.add_parser(cockpit_turn.BACK, help=f"go back to the sessions: close the goals that an agent opened, or hide the details, the last changes and the ended sessions. {only}")
    command.set_defaults(run=cockpit_change.run, action=cockpit_turn.BACK)
    command = of_cockpit.add_parser(cockpit_turn.LOAD, help="load the installed version of STEER-IT in the open cockpit, as the key c does: the tabs, the sessions, the selected session and the text of the answers stay, and when the new version does not start, the cockpit before it is back and says why. Only a person in a terminal and the Orchestrator that STEER-IT started can do it, not while the person uses the cockpit or a session waits on a permission or a choice, and the cockpit shows who did it. Prints one JSON line; changed is false when no newer version is installed")
    command.set_defaults(run=cockpit_change.run, action=cockpit_turn.LOAD)
    command = of_cockpit.add_parser(cockpit_turn.PRESS, help="press one key in an open cockpit that an agent opened and that no terminal shows; a cockpit of a person refuses it. It presses only the keys that steer cockpit keys lists with this command for the page that shows, and never while a session waits, except to close the screen of a session. It answers no question and types into no session. Only a person in a terminal and the Orchestrator that STEER-IT started can do it. Prints one JSON line with the screen of steer cockpit state after the drawing; after a refusal, next names the command that helps")
    command.set_defaults(run=cockpit_page.press)
    command.add_argument("key", metavar="KEY", help=f"the name of the key: {', '.join(cockpit_turn.VALUES[cockpit_turn.PRESS])}")
    command = of_cockpit.add_parser("open", help="without a name: start the cockpit with its tabs, without a terminal. With the name of a running background session of Claude Code: open it in a tab, behind the page that shows. Only a person in a terminal and the Orchestrator that STEER-IT started can do it. Prints one JSON line")
    command.set_defaults(run=cockpit_tab.open_)
    command.add_argument("name", nargs="?", help="the name of the session")
    command = of_cockpit.add_parser("read", help="without a name: print as JSON the lines and the state of the page that the open cockpit shows, when an agent opened it and no terminal shows it. With a name: print the lines that the tab of a session shows now, and if its input is free. Without secrets. For a person in a terminal and for the Orchestrator or the Overseer that STEER-IT started; it only reads")
    command.set_defaults(run=cockpit_page.read)
    command.add_argument("name", nargs="?", help="the name of the session")
    command.add_argument("--page", help=f"print this page, drawn new from the same sources, in place of the page that shows: {', '.join(cockpit_print.LEAST)}. The open cockpit is not asked and does not change, so it also works beside the cockpit of a person. Needs --size")
    command.add_argument("--size", metavar="COLUMNSxROWS", help=f"the size of this page; {cockpit_print.TAKES}")
    command = of_cockpit.add_parser("send", help="type one line into the tab of an idle session and press Enter. Refused at a question or a permission prompt, while the input holds text, and while the person has the tab in front. Only a person in a terminal and the Orchestrator that STEER-IT started can do it; the text of the Orchestrator says who wrote it. Prints one JSON line")
    command.set_defaults(run=cockpit_tab.send)
    command.add_argument("name", help="the name of the session")
    command.add_argument("text", help="the text, one line")
    command = of_cockpit.add_parser("close", help="with a name: close the tab of a session; the session runs on. Without a name: end a cockpit that an agent opened, when no tab is open and no terminal shows it. Only a person in a terminal and the Orchestrator that STEER-IT started can do it. Prints one JSON line")
    command.set_defaults(run=cockpit_tab.close)
    command.add_argument("name", nargs="?", help="the name of the session")
    command = of_cockpit.add_parser("keys", help="print each key and action of the cockpit, with the state in which it is true and with its command, or with the reason why only a person does it; it only reads")
    command.set_defaults(run=controls.run)
    command.add_argument("--json", dest="as_json", action="store_true", help="print the table as JSON for another program")
    command = commands.add_parser("activity", help="on: let STEER-IT read the session files of the agents on this machine to show what each does; all: also show its last answer, its last calls and the command that waits; off: stop it")
    json_answer.add(command)
    command.set_defaults(run=consent.run)
    command.add_argument("state", choices=("on", "all", "off"), help="on, all or off")
    command = commands.add_parser("accept", help="check a relayed decision against the exact action before you run it, and record its one use")
    command.set_defaults(run=decision.accept)
    command.add_argument("--record", required=True, help="the record the decision names")
    command.add_argument("--repo", required=True, help="the target repository the decision names")
    command.add_argument("--action", required=True, help="the exact command you will run")
    command.add_argument("--file", required=True, help="the file that holds the relayed decision text, or - for standard input")
    command = commands.add_parser("decide", help="write a decision with its exact action on the orchestration record, for steer accept")
    command.set_defaults(run=decision.decide)
    for flag, text in (
        ("--item", "the ask-first item, such as push"),
        ("--repo", "the target repository"),
        ("--action", "the exact command that the decision allows"),
        ("--rule", "the words of the rule that lets the Orchestrator decide"),
        ("--rule-date", "the date of that rule, YYYY-MM-DD"),
        ("--reason", "why the action is right now"),
        ("--condition", "what must hold when it runs, such as the head commit"),
        ("--proof", "the command that proves it worked"),
        ("--if-proof-fails", "what happens when the proof fails"),
    ):
        command.add_argument(flag, required=True, help=text)
    command.add_argument("--record", help="a record of the workspace ledger; the orchestration record when left out")
    command.add_argument("--project-record", default="", help="the record of a housed project that the decision is about")
    command.add_argument("--council", default="", help="the council run that decided a test, gate or hook item, and its result")
    command.add_argument("--risk", action="append", default=[], help="RISK => CHECK, where CHECK is also one line of --action")
    command.add_argument("--pr-head", default="", help="gh pr view N --json headRefName")
    command.add_argument("--pr-base", default="", help="gh pr view N --json baseRefName")
    command.add_argument("--fact", action="append", default=[], help="a fact the decision rests on")
    command.add_argument("--git-diff", default="", help="a file whose git diff STEER-IT hashes and writes into the decision")
    command.add_argument("--git-diff-in", type=Path, help="the lane folder where git diff -- FILE runs")
    command = commands.add_parser("send", help="check an order with all ten controls and print it; with --deliver, type it into an idle Claude pane")
    command.set_defaults(run=send.run)
    json_answer.add(command)
    command.add_argument("--order", dest="order_", action="store_true", required=True, help="the order to a session")
    command.add_argument("--to", required=True, help="the session name")
    command.add_argument("--record", required=True, help="the record the order is on")
    command.add_argument("--seen", default="", help="the newest event (max_seq) of --record that you read")
    command.add_argument("--reopen", action="store_true", help="order work on a closed --record")
    command.add_argument("--decision", default="", help="the entry stamp of the steer decide decision for a merge in the order")
    for flag in ("--goal", "--limits", "--proof"):
        command.add_argument(flag, dest=flag[2:] + ("_text" if flag == "--goal" else ""), default="")
    command.add_argument("--repo", required=True, help="the workspace project; it needs a goal of today")
    command.add_argument("--purpose", choices=("repair", "stop"), help="repair or stop passes with no goal of today, at most 3 times a day")
    command.add_argument("--purpose-record", default="", help="the open record of the red CI run or stop order")
    command.add_argument("--deliver", action="store_true", help="type the order into the Claude pane of --to through Herdr, only at an empty input with no dialog")
    command = commands.add_parser("void", help="void a decision by its entry stamp, with the fact that changed")
    command.set_defaults(run=decision.void)
    command.add_argument("--stamp", required=True, help="the entry stamp of the decision, as in 2026-11-28T12:38:42+00:00")
    command.add_argument("--reason", required=True, help="the fact that changed")
    command.add_argument("--record", help="the record of the workspace ledger that holds the decision; the orchestration record when left out. The void always goes on the orchestration record, where steer accept reads it")
    changes = commands.add_parser("goal", help="start goals that run until you end them; check, set or confirm the goal of today for a project").add_subparsers(required=True)
    for name, run, text in (
        ("check", goal_set.check, "check a goal and print the digest that the owner confirms; writes nothing"),
        ("set", goal_set.put, "ask the owner and write the confirmed goal on the orchestration record; exit 2 while the owner has not answered"),
    ):
        command = changes.add_parser(name, help=text)
        command.set_defaults(run=run)
        command.add_argument("--repo", required=True, help="the workspace project the goal is for")
        command.add_argument("--goal", dest="goal_text", required=True, help="the goal of today in one line; it names a record under an anchor of the goal record")
        command.add_argument("--proof", required=True, help="a gh, git or basicly command that names the project")
        command.add_argument("--replace", action="store_true", help="replace the goal of today of this project")
    command.add_argument("--by-orchestrator", action="store_true", help="confirm as the Orchestrator, without the program, when each named record is under an anchor of the goal record")
    changes.add_parser("confirm", help="show each goal that waits for the owner and ask yes or no; runs only in a terminal of the owner").set_defaults(run=goal_set.confirm)
    command = changes.add_parser("start", help="show the goals of a file, ask once and start them; each runs until a person ends it; runs only in a terminal of the owner")
    command.set_defaults(run=goal_start.start)
    json_answer.add(command)
    command.add_argument("--file", required=True, help="a TOML file with each goal as [[goal]] and each part as [[goal.part]]")
    command = changes.add_parser("propose", help="propose a new, changed, reached or stopped goal from a coding agent; a person answers in the cockpit, and no goal changes before that")
    command.set_defaults(run=goal_propose.propose, ended="")
    command.add_argument("--goal", dest="goal_text", default="", help="the title or the id of the goal to change or end; leave it out for a new goal")
    command.add_argument("--title", help="the title of the goal, at most 60 characters")
    command.add_argument("--text", help="what is true when the goal is reached")
    command.add_argument("--next", dest="following", help="the next milestone that can be checked")
    command.add_argument("--records", help="task ids with a comma between them; their closed tasks are counted")
    command.add_argument("--since", default="", help="the day YYYY-MM-DD on which the goal started; today for a new goal when left out")
    command.add_argument("--project", default="", help="the workspace project of a new goal")
    command.add_argument("--part-of", default="", help="the title or the id of the goal that gets the new goal as a part")
    ends = command.add_mutually_exclusive_group()
    ends.add_argument("--reached", dest="ended", action="store_const", const=goals.REACHES, help="propose that the goal is reached")
    ends.add_argument("--stopped", dest="ended", action="store_const", const=goals.STOPS, help="propose to stop the goal without being reached")
    command.add_argument("--reason", required=True, help="why, in one line; the person reads it")
    command = commands.add_parser("pace", help="show how fast the usage windows of each tool fill, the target at the reset and one advice: one more, steady, one fewer or finish")
    command.set_defaults(run=pace_report.show)
    json_answer.add(command)
    stop = command.add_subparsers().add_parser("stop", help="set the stop of a UTC day, as the owner gave it; steer pace and steer send use it")
    stop.set_defaults(run=pace.set_stop)
    json_answer.add(stop)
    stop.add_argument("--percent", type=float, required=True, help="the 7-day used percent at which work stops, above 0 and at most 100")
    stop.add_argument("--source", required=True, help="who set the stop and when, for example 'owner 18:00 UTC'")
    stop.add_argument("--day", help="the UTC day YYYY-MM-DD; today when left out")
    command = commands.add_parser("status", help="show the state each session reported next to the state its tool reports")
    command.set_defaults(run=status.run)
    json_answer.add(command)
    command = commands.add_parser("health", help="name each running session that is over a limit for context, memory or processor time, or that may hang, with the next step; it only reads")
    command.set_defaults(run=health.run)
    command.add_argument("--all", dest="every", action="store_true", help="also show the values of the sessions below each limit")
    command.add_argument("--json", dest="as_json", action="store_true", help="print the values as JSON for another program")
    changes = commands.add_parser("orchestrator", help="the checks for the Orchestrator").add_subparsers(required=True)
    command = changes.add_parser("guard", help="the edit guard of the Orchestrator in Claude Code: refuse Edit and Write in a project of the workspace; reads the hook event on stdin")
    command.set_defaults(run=coordinator.run)
    command.add_argument("--workspace", required=True, help="the workspace folder in which the Orchestrator started")
    command = changes.add_parser("watch", help=f"for the Stop hook of the Orchestrator in Claude Code: wait until a worker is idle too long while it holds a task, then print it and end with exit code {idle.WAKES}")
    command.set_defaults(run=idle.watch)
    command.add_argument("--workspace", required=True, help="the workspace folder in which the Orchestrator started")
    command = commands.add_parser("overseer", help="checks for the Overseer")
    changes = command.add_subparsers(required=True)
    command = changes.add_parser("check", help="print the seat, the stale facts and the sessions that wait too long; exit 1 when there is something to do")
    command.set_defaults(run=overseer.check)
    command.add_argument("--limit", type=int, default=overseer.LIMIT_MINUTES, help="minutes a session may wait for you; default 60")
    command = changes.add_parser("hook", help="the seat hook for SessionStart and PreToolUse of the overseer agent: admit or renew the STEER-IT seat, or refuse; reads the hook event on stdin")
    command.set_defaults(run=seat_hook.run)
    command = changes.add_parser("guard", help="the tool guard of the overseer agent, ported from orch-overseer-guard: refuse a write outside its own overseer- lane; reads the hook event on stdin")
    command.set_defaults(run=guard.run)
    command = changes.add_parser("sleep", help="before the Overseer goes cold: renew the STEER-IT seat for the cadence plus 15 minutes and arm one wake at the next cadence tick")
    command.set_defaults(run=wake.sleep)
    command = changes.add_parser("wake", help="send the cadence tick to the Herdr pane of the session that holds the STEER-IT seat, only when its input is empty and no dialog shows")
    command.set_defaults(run=wake.wake)
    command.add_argument("--session", required=True, help="the session id that the wake belongs to")
    command = commands.add_parser("seat", help="claim, renew, release or stop the Overseer seat that STEER-IT keeps")
    changes = command.add_subparsers(required=True)
    for name, run, text in (
        ("claim", seat.claim, "take the seat for this session for 15 minutes"),
        ("renew", seat.renew, "keep the seat for 15 more minutes"),
        ("release", seat.release, "give the seat back"),
        ("stop", seat.stop, "end the seat; a stopped session does not take it again"),
    ):
        command = changes.add_parser(name, help=text)
        command.set_defaults(run=run)
        command.add_argument("--session", help="the session id; default: this Claude Code session")
        if name == "release":
            command.add_argument("--handover", default="", help="RECORD#ev-ID, the event id of the handover comment on your own record; required")
        if name == "stop":
            command.add_argument("--request", action="store_true", help="ask the Overseer to stop; steer overseer check stops the seat when the request stays unread for 10 minutes")
    command = commands.add_parser("ask", help="give the person a task, a question or a choice, and list, keep open or close your own; steer status counts the open ones")
    command.set_defaults(run=question.run)
    change = command.add_mutually_exclusive_group(required=True)
    change.add_argument("--question", metavar="TEXT", help=f"ask the person, in one line of at most {question.LONGEST} characters")
    change.add_argument("--do", metavar="TEXT", help="tell the person what to do, in one line")
    change.add_argument("--list", dest="listed", action="store_true", help="print the new answers of the person and the open tasks of this session")
    change.add_argument("--wait", dest="waits", action="store_true", help="wait until the person answers a task of this session, at most 60 minutes, then print the answer and the open tasks")
    change.add_argument("--keep", type=int, metavar="NUMBER", help="keep a task of this session open, or open it again; needs --note")
    change.add_argument("--close", type=int, metavar="NUMBER", help="close a task of this session that is no longer needed; needs --note")
    change.add_argument("--resolve", metavar="RECORD", help="read the reply in --words and print the one option that it names")
    change.add_argument("--withdraw", metavar="RECORD", help=f"close the open question of this record; with the word {question.CHAT}: take back the questions that this session asked in the text of its answers")
    command.add_argument("--record", help="with --question: the record of the question; it replaces the question before it")
    command.add_argument("--options", help="with --question: 2 to 4 options, such as 'A|B'; they get the ids 1, 2 and so on")
    command.add_argument("--recommend", metavar="ID", help="with --options: the option id that a plain go or yes means")
    command.add_argument("--why", metavar="TEXT", help="with --question or --do: why you ask, in one line")
    command.add_argument("--command", dest="shell", action="append", metavar="LINE", help="with --do: one exact command line that the person runs. With --question and --options: one exact command line that the person decides on. Give it again for each line")
    command.add_argument("--note", metavar="TEXT", help="with --keep or --close: the reason, in one line")
    command.add_argument("--words", help="with --resolve: the reply, word for word")
    command.add_argument("--json", dest="as_json", action="store_true", help="print the tasks as JSON")
    command = commands.add_parser("brief", help="print the handover, today's goals, owner items, sessions and later notes of a record")
    command.set_defaults(run=brief.show)
    command.add_argument("record", help="the record id, such as dev-j6oqo")
    command.add_argument("--ledger", help="the folder whose tracker holds the record; default: the tracker that steer ledger uses here")
    command = commands.add_parser("lessons", help="list the open lessons of the workspace, or add one")
    command.set_defaults(run=lessons.show)
    lesson = command.add_subparsers()
    command = lesson.add_parser("add", help="add a lesson to the workspace lessons that orch reads too")
    command.set_defaults(run=lessons.add)
    for name in lessons.FIELDS:
        command.add_argument(f"--{name}", required=True)
    command.add_argument("--scope", required=True, choices=lessons.SCOPES)
    command = lesson.add_parser("search", help="list the open lessons that hold all these words")
    command.set_defaults(run=lessons.show)
    command.add_argument("words", nargs="+")
    command = commands.add_parser("memory", help="ask the permanent memory: the code, the project memory, notes, lessons, goals, records and commits; or write to the project memory")
    kept = command.add_subparsers(required=True)
    command = kept.add_parser("add", help="write a decision, a lesson or a reason to the memory of this project; a check refuses private facts, and a doubtful text waits for the person")
    command.set_defaults(run=memory_entries.add)
    command.add_argument("--kind", required=True, choices=memory_entries.KINDS)
    command.add_argument("--record", metavar="ID", help="the record that it comes from")
    command.add_argument("--file", metavar="PATH", help="the file that it is about; Git must track it")
    command.add_argument("--replaces", metavar="ID", help="the entry that this one takes the place of")
    command.add_argument("text", metavar="TEXT", help=f"at most {memory_entries.LONGEST} signs, fit to be public")
    command = kept.add_parser("remove", help="delete an entry or a waiting note of this project; its text cannot come back")
    command.set_defaults(run=memory_entries.remove)
    command.add_argument("identity", metavar="ID")
    command = kept.add_parser("check", help="list the records, commits and goals of this project that hold a private fact, and take each entry that holds one out of the project memory")
    command.set_defaults(run=memory_entries.check)
    command = kept.add_parser("release", help="only for a person: list the notes that wait, or move one into the project memory")
    command.set_defaults(run=memory_entries.release)
    command.add_argument("identity", metavar="ID", nargs="?")
    command = kept.add_parser("ask", help="print one JSON answer with the best hits for these words; it changes no memory entry and keeps an index of the code", description=memory.ABOUT)
    command.set_defaults(run=memory.ask)
    command.add_argument("words", nargs="+", help="what you look for; hits with all words come first")
    command.add_argument("--file", metavar="PATH", help="search the commits of this file too, and put the records that they name first")
    command.add_argument("--code", action="store_true", help="search only the code: files, functions and classes with their lines; this is the fastest question")
    command.add_argument("--all-projects", action="store_true", help="search the code, the entries and the records of every project that shares this tracker; the folder of a workspace searches all its projects without it")
    command.add_argument("--private", action="store_true", help="also search private notes and the lessons of the workspace, which are personal and not project memory; Codex and Copilot never get them. Add it only when the person asks for them")
    command.add_argument("--most", type=int, choices=range(1, memory.MOST + 1), default=memory.MOST, metavar="N", help=f"at most this number of hits, 1 to {memory.MOST}")
    command = kept.add_parser("about", help="print one JSON answer with the neighbours of one function, class, file, record or commit: who calls it, what it calls, which commits changed it and for which record", description=memory_about.ABOUT)
    command.set_defaults(run=memory_about.about)
    command.add_argument("thing", metavar="THING", help="a name, a path, PATH:NAME, PATH:LINE, a record id or the hash of a commit")
    command = commands.add_parser("report", help="write a report on a record in the tracker")
    command.set_defaults(run=report.write)
    command.add_argument("record", help="the record id, such as demo-cb7so")
    command.add_argument("--state", required=True, choices=report.STATES, help="the state of the work")
    command.add_argument("--summary", required=True, help="what happened, in plain words")
    command.add_argument("--recommend", help="the option you recommend; needed for needs-decision")
    changes = commands.add_parser("mail", help="send a message to another session of STEER-IT, read the ones for this session and see what became of yours").add_subparsers(required=True)
    command = changes.add_parser("send", help="store a message for the session NAME; the text is a note unless you name another kind")
    command.set_defaults(run=mail_command.send)
    json_answer.add(command)
    command.add_argument("to", metavar="NAME")
    command.add_argument("text", metavar="TEXT")
    kind = command.add_mutually_exclusive_group()
    kind.add_argument("--question", action="store_true", help="the text needs an answer")
    kind.add_argument("--order", metavar="RECORD", help="the text is an order about this record; it is refused when this session has no right to give it")
    _allows(command)
    for name, run, text in (("read", mail_command.read, "print each open message for this session"), ("sent", mail_command.sent, "print what became of the messages of this session")):
        command = changes.add_parser(name, help=text)
        command.set_defaults(run=run)
        json_answer.add(command)
    changes.add_parser("wait", help=f"for the hooks of a Claude Code session: wait until a message or a notice of an answer can be brought to it, then print it and end with exit code {bring.WAKES}; reads the hook event on stdin").set_defaults(run=bring_wait.run)
    command = changes.add_parser("room", help="let more messages than the limit from one sender go to and from the session NAME for a time; only for a person in a terminal")
    command.set_defaults(run=room_command.run)
    command.add_argument("name", metavar="NAME")
    command.add_argument("--hours", type=int, default=room.HOURS[0], help=f"how long, 1 to {room.MOST_HOURS}; {room.HOURS[0]} when you name none")
    command.add_argument("--messages", type=int, default=room.MESSAGES[0], help=f"how many messages, 1 to {room.MOST_MESSAGES}; {room.MESSAGES[0]} when you name none")
    command.add_argument("--end", action="store_true", help="end the room now; the normal limit then holds again")
    for name, words, run, text in (
        ("accept", "say that this session takes an order or a question", mail_command.accept, None),
        ("decline", "say no to an order or a question, with the reason", mail_command.decline, "reason"),
        ("done", "say that an order is finished, with the result", mail_command.done, "result"),
        ("answer", "answer a question", mail_command.answer, "text"),
        ("withdraw", "take back an order, a question or a note of this session that is still open", mail_command.withdraw, None),
    ):
        command = changes.add_parser(name, help=words)
        command.set_defaults(run=run)
        json_answer.add(command)
        command.add_argument("code", metavar="CODE")
        if text:
            command.add_argument(text, metavar=text.upper())
            _allows(command)
    command = commands.add_parser("state", help="save the state that this session reports about itself")
    changes = command.add_subparsers(required=True)
    command = changes.add_parser("set", help="save the state of this session; steer status shows it")
    command.set_defaults(run=state.save)
    command.add_argument("--state", choices=state.STATES, help="what the session does now; with it, each of the four texts below that you leave out is cleared, and without it, it stays")
    for name, text in (("item", "the record id it works on"), ("now", "what it does now"), ("next", "what it does next"), ("waiting", "what it waits for")):
        command.add_argument(f"--{name}", help=f"{text}; one line of at most {state.LONGEST} characters")
    command.add_argument("--last", help="the last result; it stays until the next one")
    command.add_argument("--failed", action="store_true", help="the result of --last failed")
    command.add_argument("--refusal", help="what refused the work, such as a hook; it stays until the next --state or the next --last without --failed")
    command.add_argument("--after-reset", choices=state.AFTER_RESET, help="whether the session has work after the usage reset; steer keepalive pings only needed sessions, and the mark stays until the next one")
    command.add_argument("--session", help="the session id when no session variable is set")
    command = commands.add_parser("keepalive", help="type one fixed line into the Herdr pane of each needed Claude Code session whose last prompt is 40 to 55 minutes old, so that its prompt cache stays warm")
    command.set_defaults(run=keepalive.run)
    command.add_argument("--dry-run", action="store_true", help="send nothing and name the sessions that are due")
    command = commands.add_parser("hook", help="record a permission request; Claude Code runs this, not you", description="Record a permission request while its prompt is open. A coding agent runs this as a hook and gives the event on stdin. With --state, connect it to SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PermissionRequest, Notification and Stop.")
    command.set_defaults(run=hook.run)
    command.add_argument("--label", action="store_true", help="also label the Herdr pane as blocked or paused, from any hook event")
    command.add_argument("--state", action="store_true", help="also save the state of the session that the hook event shows")
    for name, run, text in (
        ("start", control.start, "start a session that keeps running when its window closes"),
        ("attach", control.attach, "open such a session in this window; close the window to leave it running"),
        ("stop", control.stop, "end such a session"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("name", type=_name, nargs="?" if name == "start" else None, help="the name of the session, or its id")
        command.add_argument("--tool", choices=control.DRIVERS, default=None if name == "start" else "claude")
        if name == "start":
            command.add_argument("--here", action="store_true", help="for a person inside Herdr: open in this window and not in a new tab")
            command.add_argument("--prompt", metavar="FILE", help="a text file with the first message")
            command.add_argument("--agent", help="for Claude Code; the agent that runs the session")
            command.add_argument("--role", help="the role of the session: orchestrator, overseer and worker are built in; your own role is .agents/roles/ROLE.md, or for Claude Code and Copilot an agent file of that name; a worker is refused while another worker runs in the same repository")
            command.add_argument("--model", help="the model of the session")
            command.add_argument("--effort", help="reasoning effort, such as low, medium or high, depending on tool and model")
            command.add_argument("--autocompact", metavar="SIZE", help="for Claude Code and Codex; the number of tokens at which the tool shortens the conversation, such as 200k")
            choices = command.add_mutually_exclusive_group()
            choices.add_argument(
                "--save",
                action="store_true",
                help="save the tool, model, effort, autocompact and first message of this command for the next start of the role orchestrator or overseer; "
                "a start without --save uses the saved choices for each option that you leave out",
            )
            choices.add_argument("--unsaved", action="store_true", help="use no saved choices of the role for this start, and leave them as they are")
            command.add_argument(
                "--ends-worktree",
                action="store_true",
                help="for Claude Code; steer stop then ends the trun runs of this linked worktree and removes it",
            )
        json_answer.add(command)
        if name == "stop":
            command.add_argument("--reason", metavar="TEXT", help="why the session ends, in one line; the log and steer status show it. An agent has to give it")
            command.add_argument("--tab", type=int, metavar="NUMBER", help="for Codex and Copilot; the number of the tab of STEER-IT, when several sessions have this name. The refusal of this command names the numbers")
        else:
            access = command.add_mutually_exclusive_group()
            access.add_argument("--sandbox", choices=control.SANDBOXES, help=f"for Codex; {'read-only' if name == 'attach' else 'workspace-write'} when not given")
            access.add_argument(
                "--full-access", dest="sandbox", action="store_const", const=control.FULL_ACCESS,
                help="for Codex and Copilot; the session runs every tool and command without asking you",
            )
        command.set_defaults(run=run)
    command = commands.add_parser("restart", help="end a running Claude Code session and open the same conversation again, in its tab when that is free, else in the background; it names first what would be lost")
    command.set_defaults(run=restart.run)
    json_answer.add(command)
    command.add_argument("name", type=_name)
    command.add_argument("--autocompact", metavar="SIZE", help="the autocompact size after the restart, such as 200k; the size of its start when not given")
    command.add_argument("--hard", action="store_true", help="only for a person: end the session at once when it does not end within 10 seconds, then stop the programs below it that still run")
    command = commands.add_parser("ready", help="a session that will be restarted says with this command that its work is saved")
    command.set_defaults(run=ready.answer)
    json_answer.add(command)
    command.add_argument("code", help="the code from the request")
    command = commands.add_parser("set-aside", help="take a session that ended, or an entry that STEER-IT cannot read, off the session list; nothing is deleted")
    command.set_defaults(run=aside.run)
    json_answer.add(command)
    command.add_argument("name", help="the name from the message")
    command = commands.add_parser("go-on")
    command.set_defaults(run=own_tab.go_on)
    command.add_argument("pipe", type=Path)
    command = commands.add_parser(kept_tabs.LIST)
    command.set_defaults(run=kept_tabs.conversations)
    command.add_argument("--tool", choices=kept_tabs.KEEPS, required=True)
    for name in ("--tab", "--folder"):
        command.add_argument(name, required=True)
    command.add_argument("ids", nargs="+")
    command = commands.add_parser("move", help="bring a Claude Code session that runs in another window into STEER-IT; it ends there first")
    command.set_defaults(run=restart.take)
    json_answer.add(command)
    command.add_argument("name", type=_name, nargs="?", help="the name of the session")
    command.add_argument("--role", help="worker: open the session again in its own tab as a worker, so that STEER-IT knows it from then on and can restart it; orchestrator: make this session the Orchestrator where it is, only for a person; a session that runs already gets no other role")
    command.add_argument("--autocompact", metavar="SIZE", help="with --role: the autocompact size after it, such as 200k")
    command.add_argument("--setting", dest="choice", choices=(move.ASK, move.ALWAYS), help="always: move without a question when nothing that STEER-IT can see would be lost; ask is the default")
    command = commands.add_parser("up", help="start each session of a file that does not run yet")
    command.set_defaults(run=up.run)
    json_answer.add(command)
    command.add_argument("file", nargs="?", help="the list of sessions; steer-it.toml when not given")
    command = commands.add_parser("facts", help="print the facts that sessions share, or change them")
    command.set_defaults(run=facts.show)
    command.add_argument(
        "--removed", dest="run", action="store_const", const=facts.show_removed, help="print the removed facts instead"
    )
    command.add_argument("--all", dest="run", action="store_const", const=facts.show_all, help="print each fact, also the older ones")
    command.add_argument("--by", dest="run", type=facts.of, metavar="WRITER", help="print each fact of one writer: person, codex, copilot, unknown, or the name or the id of a Claude Code session")
    changes = command.add_subparsers()
    command = changes.add_parser("add", help="share one fact with the sessions that start later")
    command.set_defaults(run=note_command.add)
    command.add_argument("--source", required=True, help="a short name of where the fact comes from")
    command.add_argument("--not-private", action="store_true", help="also give the fact to Codex and Copilot sessions")
    command.add_argument("--kind", choices=facts.KINDS, default=facts.KINDS[0], help="what the entry is; fact when not given")
    command.add_argument("text", help="what is true, in one line")
    forever = "To delete the text from this computer too, run: steer facts erase ID"
    for name, run, text in (
        ("remove", note_command.remove, "stop sharing a fact, or all facts of one writer; the file keeps the text"),
        ("restore", note_command.restore, "share a removed fact again, or the facts that were removed together"),
        ("erase", facts.erase, "delete the text of a fact from this computer"),
    ):
        command = changes.add_parser(name, help=text, epilog=forever)
        command.set_defaults(run=run)
        target = command.add_mutually_exclusive_group(required=True)
        target.add_argument("identity", nargs="?", metavar="ID", help="the id that steer facts prints")
        if name == "remove":
            target.add_argument("--by", metavar="WRITER", help="all facts of this writer, as in steer facts --by; it asks once, and only a person at a terminal can do it")
        if name == "restore":
            target.add_argument("--together", metavar="MARK", help="the mark that steer facts remove --by printed")
    command = changes.add_parser("search", help=f"print the newest {facts.MOST_FOUND} entries whose text holds every word, and count the older ones")
    command.set_defaults(run=facts.search)
    command.add_argument("words", nargs="+", help="the words to look for; case does not matter")
    changes.add_parser("stale", help="print the entries whose review date is over; sessions still get them").set_defaults(run=facts.stale)
    command = changes.add_parser("keep", help="give an entry a date on which somebody should check it again")
    command.set_defaults(run=note_command.keep)
    command.add_argument("identity", metavar="ID", help="the id that steer facts or steer facts stale prints")
    command.add_argument("--until", required=True, help="the new review date, YYYY-MM-DD")
    command = commands.add_parser("ledger", help="read or write the records of the tracker of this project or its workspace, such as steer ledger ready or steer ledger show ID; STEER-IT brings the tracker with it")
    command.set_defaults(run=ledger.run)
    command.add_argument(ledger.FLAG, dest="of_workspace", action="store_true", help="use the tracker of the workspace, also in a project that has its own; write it before the verb")
    command.add_argument("verb", choices=ledger.VERBS)
    command.add_argument("words", nargs=argparse.REMAINDER, help="the arguments of the verb, such as a record id and --text TEXT")
    command = commands.add_parser("tracker", help="list the tracker vaults that are open for Codex and Copilot")
    command.set_defaults(run=tracker.show)
    changes = command.add_subparsers()
    for name, run, text in (
        ("allow", tracker.allow, "open the vault of this repository for Codex and Copilot that start in it; only you run this, in a terminal"),
        ("close", tracker.close, "close that vault again for this repository"),
    ):
        changes.add_parser(name, help=text).set_defaults(run=run)
    command = commands.add_parser(
        "prompts",
        help="print the permission prompts of this user, also closed ones, with when each was asked, shown and closed",
        description="The output holds the commands of the permission prompts of all sessions of this user, with secrets masked. Any program of this user can read it.",
    )
    command.set_defaults(run=prompts.run_json)
    command.add_argument("--json", action="store_true", required=True, help="print the prompts as a JSON list")
    command.add_argument("--since", help="leave out prompts asked before this time: seconds since 1970 or an ISO 8601 time")
    command = commands.add_parser(
        "answer",
        help="refuses: a permission prompt is answered only on the passkey page, never by a command of this user",
        description="An agent of the same user could run any command that you can run, so this command never answers a prompt. It leaves the prompt open and names where you answer it.",
    )
    command.set_defaults(run=answer.run)
    command.add_argument("request", help="the id of the prompt, from steer prompts --json")
    choice = command.add_mutually_exclusive_group(required=True)
    choice.add_argument("--allow", action="store_true")
    choice.add_argument("--deny", action="store_true")
    command = commands.add_parser("update", help="install another version of STEER-IT while your sessions run", description="Install another version of STEER-IT in a new folder and switch to it in one step. The command steer works at each moment. Linux only.")
    command.add_argument("source", metavar="SOURCE", help="the address or the file of the new version, as for uv tool install")
    command.set_defaults(run=update.run)
    command = commands.add_parser("beside", help="open a second STEER-IT with its own folders and its own cockpit beside this one, or end it", description="Open the STEER-IT that runs this command as a second one, with its own folders and its own cockpit, while the one that you use goes on. Its first line shows TEST, NAME, the version and the build. When NAME is on the disk already, it goes on with the state that is there.")
    command.set_defaults(run=beside_run.run)
    command.add_argument("name", metavar="NAME", help="1 to 20 lowercase letters, digits and hyphens")
    command.add_argument("--end", action="store_true", help="end it with the sessions that it started, and say what stays on the disk")
    command = commands.add_parser("doctor", help="warn when the gate can be off without a message: no gate entry, a gate entry that is not the installed tool, disableAllHooks, or a server that does not run from the installed tool")
    command.set_defaults(run=doctor.run)
    command.add_argument("folders", nargs="*", help="project folders to check, the current folder when left out")
    command = commands.add_parser("gate", help="read what the gate in shadow mode logged")
    changes = command.add_subparsers(required=True)
    shown = changes.add_parser("report", help="count the principal items that the shadow gate logged, per day and rule")
    shown.add_argument("--days", type=int, default=7, help="the number of UTC days to count, today included (default 7)")
    shown.add_argument("--json", dest="as_json", action="store_true", help="print the counts as JSON")
    shown.set_defaults(run=shadow.report)
    command = commands.add_parser("setup", help="set up STEER-IT with your projects: check the tools, make the workspace and open the cockpit; it asks before each write, and a second run changes nothing")
    command.set_defaults(run=setup.run)
    command.add_argument("folder", nargs="?", default=".", help="the folder that holds your projects, the current folder when left out")
    command = command.add_mutually_exclusive_group()
    command.add_argument("--earlier", action="store_true", help="only show the earlier versions and the deleted tasks that --share would send too; it sends and changes nothing")
    command.add_argument("--share", default="", metavar="ADDRESS", help="share the tasks with your other computers through this private Git repository: an empty one, or the one that holds your tasks already")
    command = commands.add_parser("workspace", help="set up a workspace for an Orchestrator, workers and an Overseer")
    changes = command.add_subparsers(required=True)
    command = changes.add_parser("init", help="make FOLDER a git repository with a workspace ledger that holds one orchestration record; a second run creates nothing")
    command.set_defaults(run=workspace.run_init)
    command.add_argument("folder", nargs="?", default=".", help="the workspace folder, the current folder when left out; created when missing")
    command.add_argument("--prefix", help=f"the id prefix of the workspace ledger; when left out, the one that the ledger has already, or {workspace.PREFIX}")
    command = changes.add_parser("add", help="list the project at PATH in the workspace file and make Claude Code read its AGENTS.md; a second run adds nothing")
    command.set_defaults(run=workspace.run_add)
    command.add_argument("path", help="the top folder of a git repository inside the workspace")
    command = commands.add_parser("clean", help="remove the merged worktrees and branches that coding agents left behind in the workspace, and say why each other one stays; it saves first what only they hold")
    command.set_defaults(run=clean.run)
    command.add_argument("--dry-run", action="store_true", help="list each item with its size, its reason and what would happen, and change nothing")
    command.add_argument("--json", action="store_true", dest="as_json", help="print the list for another program")
    command = commands.add_parser("server", help="start, stop or check the STEER-IT server that checks signed answers to gated tool calls")
    changes = command.add_subparsers(required=True)
    for name, run, text in (
        ("start", verifier.start, "start the server in the background; it refuses while one runs"),
        ("stop", verifier.stop, "stop the server and remove its socket"),
        ("status", verifier.status, "exit 0 when the server answers, else 1"),
    ):
        changes.add_parser(name, help=text).set_defaults(run=run)
    changes.add_parser("serve").set_defaults(run=verifier.run_serve)
    arguments = vars(json_answer.parsed(parser))
    if arguments["command"] == "up" and arguments["file"] is None:
        arguments["file"] = migration.up_file()
    answers, command, run = arguments.pop("answers", None), arguments.pop("command"), arguments.pop("run")

    def work() -> int:
        if why := start_steps.refusal(command):
            return json_answer.tell(SourceError(why, next_step=why.rpartition(start_steps.FIRST)[2].removesuffix(start_steps.WHICH)))
        return run(**arguments)

    return json_answer.give(answers, work) if answers else work()


def _allows(command: argparse.ArgumentParser) -> None:
    command.add_argument(mail_command.ALLOW, choices=(mail_command.VENDOR,), help="the text may go to GitHub Copilot; needed when the receiver is a Copilot session or its coding tool is not known, and the filter for secrets must find nothing in the text")


def _name(text: str) -> str:
    try:
        return checked_name(text)
    except SourceError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
