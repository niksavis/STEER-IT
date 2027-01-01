import json
from dataclasses import asdict, dataclass

from steer_it import keys

JSON_VERSION = 1
PERSON, NOT_NEEDED, SAME = "only a person", "not needed", "the command of that key"
PRESS, OPEN, SEND = "steer cockpit press KEY", "steer cockpit open NAME", "steer cockpit send NAME TEXT"
ANSWERS = "the person answers on this page, and to open and read it is the first part of an answer; steer cockpit state gives the number of the tasks"
KEYBOARD = "the keyboard of the person is in the session or next to it"
FRONT = "it changes what the person has in front"
START = "steer start NAME"
COCKPIT_KEYS, WAITING_KEYS = ((keys.ALWAYS[action], *keys.DEFAULTS[action]) for action in (keys.COCKPIT, keys.WAITING))
TAB_KEYS = tuple(key for action in (keys.PREVIOUS, keys.NEXT) for key in (keys.ALWAYS[action], *keys.DEFAULTS[action]))
STATES = {
    "sessions": "The sessions show, as cards, as a board or as a list. The screen of one session can be open below them",
    "number": "The first digit of a number is typed, for 1.5 seconds",
    "screen": "The screen of a session is open to read",
    "docked": "A session is open below the list and your keys go to it",
    "beside": "A session is open below the list and your keys go to the list",
    "goals": "The page of goals and tasks shows",
    "tasks": "The list of the tasks for you shows. In a window of at least 100 columns the selected task shows beside it",
    "task": "One task for you is open",
    "task-text": "You type an answer to a task",
    "panel": "The panel for a new session is open",
    "goal": "The form for a goal is open",
    "goal-question": "The question to store or to discard a change of a goal is open",
    "stop": "The question to stop a session is open",
    "question": "The cockpit asks if it may show what each agent does",
    "room": "The cockpit asks if the selected session gets room for more messages, or if its room ends",
    "keys": "The box with all keys is open",
    "note": "A box with a message is open",
    "tab": "Any tab is in front, also the one of the cockpit. The keys with Alt do the same as F12, F9, F10 and F6 on each page, and the settings of STEER-IT can change them",
    "none": "No key does this",
}


@dataclass(frozen=True)
class Action:
    name: str
    state: str
    keys: tuple[str, ...]
    does: str
    command: str
    when: str = ""
    part: tuple[str, ...] = ()
    why: str = ""


ACTIONS = (
    Action("choose-near", "sessions", ("Up", "Down", "k", "j"), "select the session before or after", "steer cockpit choose NAME"),
    Action("choose-page", "sessions", ("PgUp", "PgDn"), "select a session one page up or down", "steer cockpit choose NAME"),
    Action("choose-end", "sessions", ("Home", "End"), "select the first or the last session", "steer cockpit choose NAME"),
    Action("choose-number", "sessions", tuple("0123456789"), "select the session with this number", "steer cockpit choose NAME"),
    Action("choose-click", "sessions", ("click on a session",), "select this session", "steer cockpit choose NAME"),
    Action("choose-wheel", "sessions", ("wheel",), "scroll the sessions, or select the session before or after in a window below 72 columns or 18 rows", "steer cockpit scroll N", part=("steer cockpit choose NAME",)),
    Action("choose-waiting", "sessions", ("F6", "w"), "select the next session that waits for you", "steer cockpit choose --next-waiting"),
    Action("choose-orchestrator", "sessions", ("o",), "select the Orchestrator", "steer cockpit choose --role orchestrator", "an Orchestrator runs"),
    Action("start-orchestrator", "sessions", ("o",), "open the panel for a new session with the role Orchestrator", "steer start Orchestrator --role orchestrator", "no Orchestrator runs"),
    Action("cards-or-board", "sessions", ("Space",), "change between the cards and the board", "steer cockpit show board", "the cards or the board show in a window of at least 150 columns and 46 rows: no details, no last changes, no ended sessions and nothing else open", part=("steer cockpit show cards",)),
    Action("look", "sessions", ("l", "Space"), "select the session that waits longest, or keep the selected one when it waits or when none waits, and open its screen to read", PRESS, "STEER-IT can show the screen; for Space also: not on the cards or the board of a large window", ("steer cockpit open NAME", "steer cockpit read NAME")),
    Action("look-in-full", "sessions", ("l", "Space"), "select the same session as above and open it as Enter does", OPEN, "STEER-IT cannot show the screen; for Space also: not on the cards or the board of a large window", ("steer attach NAME",)),
    Action("open", "sessions", ("Enter", "double click on a session"), "open the selected session in the whole window, in its tab or in its own window", OPEN, part=("steer attach NAME",)),
    Action("write", "sessions", ("Tab",), "open the selected session below the list; your keys then go to it", SEND, "STEER-IT has a tab for the session or can open one; not in steer --plain", ("steer cockpit open NAME",)),
    Action("write-in-herdr", "sessions", ("Tab",), "go to the Herdr tab of the selected session", PERSON, "the session runs in a Herdr tab; not in steer --plain", ("steer attach NAME",), why="it changes the Herdr tab that the person has in front"),
    Action("approve", "sessions", ("y",), "open the page where you allow or refuse the held call of the selected session", PERSON, "the gate holds a call of this session and the screen shows it"),
    Action("new-session", "sessions", ("s",), "open the panel for a new session", START),
    Action("ask-stop", "sessions", ("x", "Del"), "ask if the selected session must stop; for a session that did not start, close its tab", "steer stop NAME"),
    Action("goals-open", "sessions", ("b",), "open the page of goals and tasks", "steer cockpit show goals"),
    Action("tasks-open", "sessions", ("f", "F8"), "answer the questions and tasks that sessions have for you: open the one that the front page shows, else their list", PERSON, why=ANSWERS),
    Action("usage", "sessions", ("z",), "show or hide the usage of each tool", "steer cockpit set usage STATE", part=("steer pace",)),
    Action("details", "sessions", ("d",), "show or hide the details of each session; when the ended sessions show, hide them", "steer cockpit set details STATE", part=("steer status",)),
    Action("changes", "sessions", ("t",), "show or hide the last changes in words", "steer cockpit set changes STATE"),
    Action("ended", "sessions", ("e",), "show or hide the sessions that ended", "steer cockpit set ended STATE"),
    Action("front-page", "sessions", ("Esc",), "go back to the front page: hide the details, the last changes, the ended sessions and, in a window that has room for the cards, the board", "steer cockpit back", "one of these shows"),
    Action("helpers", "sessions", ("h",), "show or hide idle Codex helpers", "steer cockpit set helpers STATE"),
    Action("idle", "sessions", ("i",), "show or fold the idle sessions of a long list", "steer cockpit set idle STATE", part=("steer needs",)),
    Action("activity-off", "sessions", ("a",), "stop showing what each agent does", "steer activity off", "STEER-IT reads the session files"),
    Action("activity-on", "sessions", ("a",), "show what each agent does, with the last answers and calls when you said yes to them before", PERSON, "STEER-IT does not read the session files", ("steer activity on", "steer activity all")),
    Action("not-a-question", "sessions", ("n",), "say that the text beside may ask is not a question, so that it goes away; when no question of the session shows any more, press n again to bring back each one that you took away", PERSON, "the selected session may ask you something, or you took its question away just before"),
    Action("question-hidden", "sessions", ("a", "n"), "say why the question about activity does not show yet", NOT_NEEDED, "that question waits behind something else"),
    Action("held-back", "sessions", ("any other key",), "nothing, so that a key that you meant for the session before does not act on another one; Esc and q work", NOT_NEEDED, "an agent changed the cockpit with steer cockpit choose, show, set, scroll, back or press less than 2 seconds ago"),
    Action("late-answer", "sessions", ("y", "n"), "nothing, so that a late answer does not open or start anything", NOT_NEEDED, "the question to stop a session closed less than 2 seconds ago"),
    Action("passkeys", "sessions", ("p",), "confirm the changes of your passkeys", PERSON, "the last lines name such a change"),
    Action("let-go-on", "sessions", ("g",), "let the sessions go on whose messages wait after 20 from one sender without a word of yours, and take the line of a room that ended away", PERSON, "the last lines name such sessions or such a room"),
    Action("room-ask", "sessions", ("r",), "ask if the selected session gets room for more messages above the limit of 20 from one sender, or, when it has room, if the room ends", PERSON, "the session is in the list of sessions of STEER-IT"),
    Action("read-proposal", "sessions", ("v",), "read the goal that an agent proposes, with the old and the new text", PERSON, "the last lines name such a goal"),
    Action("load-version", "sessions", ("c",), "load the installed version of STEER-IT in this terminal; the sessions, the selected session and the text of your answers stay", "steer cockpit load", "the last lines name a newer version than the one that runs; not in steer --plain, and not while a session starts"),
    Action("mouse", "sessions", ("m",), "give the mouse to the terminal to mark text, or take it back", PERSON),
    Action("press-by-click", "sessions", ("click on a key name",), "the same as this key", SAME),
    Action("all-keys", "sessions", ("?",), "open the box with all keys", "steer cockpit keys"),
    Action("quit", "sessions", ("q", "Ctrl+C"), "close the cockpit; Ctrl+C does it in each state in which the cockpit has the keyboard", "steer cockpit close"),
    Action("number-back", "number", ("Esc",), "select the session that was selected before the digit", NOT_NEEDED),
    Action("number-unknown", "number", ("Enter", "Tab", "Space", "l", "x", "y", "r"), "drop the number and do nothing else", NOT_NEEDED, "no session has this number"),
    Action("screen-close", "screen", ("Esc",), "close the screen", PRESS),
    Action("screen-close-again", "screen", ("l", "Space"), "close the screen", PRESS, "it is the screen of the session that these keys would open"),
    Action("docked-close", "docked", COCKPIT_KEYS, "close the session below the list; it runs on", PERSON, why=KEYBOARD),
    Action("docked-next", "docked", WAITING_KEYS, "show the next session that waits in its place, and your keys go to it; when it has no tab, close what is open below the list", PERSON, "another session waits", why=KEYBOARD),
    Action("docked-write", "docked", ("any other key",), "goes to the session, also Esc; the keys for the tab before and after change the tab", PERSON),
    Action("above-answer", "docked", ("Alt+1", "Alt+2", "Alt+3", "Alt+4", "click on an option"), "answer the question of the session with this option; it only counts after the end of the question stood on the screen", PERSON, "a question of the session with options stands above it"),
    Action("above-hide", "docked", ("Alt+0",), "show the session in the whole window until the tab changes", PERSON, "a question of the session stands above it", why=KEYBOARD),
    Action("above-not-asked", "docked", ("Alt+5", "click on a key name"), "say that the text above the session is not a question; it goes away here and on the front page, and the next open question of the session takes its place", PERSON, "a question from the text of an answer stands above the session"),
    Action("above-open", "docked", ("F8",), "open the question on the page of the tasks, to answer in your own words", PERSON, "a question of the session stands above it", why=ANSWERS),
    Action("above-read", "docked", ("wheel",), "scroll the question; the mouse is on it", PERSON, "a question of the session stands above it", why=KEYBOARD),
    Action("docked-scroll", "docked", ("F7", "wheel"), "show the earlier output of the session, as in its tab", PERSON, "the program in the session does not fill the whole screen; for the wheel also: it did not ask for the mouse", why=KEYBOARD),
    Action("beside-close", "beside", (*COCKPIT_KEYS, "Esc"), "close the session below the list; it runs on", PERSON, why=KEYBOARD),
    Action("beside-write", "beside", ("Tab",), "write to the selected session", SEND),
    Action("beside-look", "beside", ("l", "Space"), "select the session that waits longest, or keep the selected one when it waits or when none waits, and show it below the list; when STEER-IT cannot show its screen, open it as Enter does", "steer cockpit read NAME"),
    Action("beside-next", "beside", WAITING_KEYS, "select the next session that waits and show it below the list, and your keys then go to it; when it has no tab, close what is open below the list", PERSON, "another session waits", why=KEYBOARD),
    Action("beside-others", "beside", ("any other key",), "the same as with the sessions; when another session is selected, it shows below the list, or nothing does when it has no tab", SAME),
    Action("goals-close", "goals", ("b", "Esc"), "go back to the sessions; from an opened goal, Esc goes back to the list of goals first", "steer cockpit back"),
    Action("goals-open-one", "goals", ("Enter",), "open the selected goal; when the goals cannot be read, read them again", PRESS),
    Action("goals-line", "goals", ("Up", "Down", "wheel"), "select the goal above or below; in an opened goal, scroll by one line; the wheel moves by three", PRESS, part=("steer cockpit scroll N",)),
    Action("goals-page", "goals", ("PgUp", "PgDn", "k", "j"), "scroll the text of the goal by one page", "steer cockpit scroll N"),
    Action("goals-end", "goals", ("Home", "End"), "select the first or the last goal; in an opened goal, go to its first or last line", PRESS, part=("steer cockpit scroll N",)),
    Action("goals-project", "goals", ("Left", "Right"), "go to the project before or after", PRESS),
    Action("goals-waiting", "goals", ("F6",), "close the page and select the next session that waits for you", "steer cockpit back", "another session waits", ("steer cockpit choose --next-waiting",)),
    Action("goals-click", "goals", ("click on a session", "double click on a session"), "select this session; the page stays open", "steer cockpit choose NAME"),
    Action("goals-add", "goals", ("a",), "open the form for a new goal", PERSON, part=("steer goal start --file FILE",)),
    Action("goals-change", "goals", ("c",), "open the form to change the selected goal, or to choose one of its two versions; a goal that has ended runs again after a change", PERSON, "a goal is selected"),
    Action("goals-finish", "goals", ("x",), "open the form to end the selected goal as reached or stopped; for a change that is not stored yet, ask if it must be discarded", PERSON, "the selected goal runs, or its change is not stored yet"),
    Action("goals-others", "goals", ("s", "m", "q", "p", "g", "v", "f", "F8", "click on a key name"), "the same as with the sessions", SAME),
    Action("tasks-close", "tasks", ("Esc", "f"), "go back to the sessions", PERSON, why=ANSWERS),
    Action("tasks-line", "tasks", ("Up", "Down", "wheel"), "select the task above or below; the wheel does this only when no task shows beside the list", PERSON, why=ANSWERS),
    Action("tasks-page", "tasks", ("PgUp", "PgDn", "Home", "End", "wheel"), "scroll the text of the selected task", PERSON, "the task shows beside the list", why=ANSWERS),
    Action("tasks-pick", "tasks", ("click on a task",), "select this task", PERSON, why=ANSWERS),
    Action("tasks-open-one", "tasks", ("Enter",), "open the selected task", PERSON, why=ANSWERS),
    Action("tasks-answer", "tasks", ("1", "2", "3", "4", "c", "x", "u"), "answer the selected task or take the answer back, the same as in the opened task", PERSON, "the task shows beside the list"),
    Action("tasks-session", "tasks", ("Tab",), "close the list and open the session of the selected task below the sessions", PERSON, "the session is in the list of the sessions", why=ANSWERS),
    Action("tasks-waiting", "tasks", ("F6",), "close the list and select the next session that waits for you", PERSON, "another session waits", why=ANSWERS),
    Action("tasks-click", "tasks", ("click on a session", "double click on a session"), "select this session; the list stays open", PERSON, why=ANSWERS),
    Action("tasks-others", "tasks", ("m", "q", "?", "F8", "click on a key name"), "the same as with the sessions", SAME),
    Action("task-back", "task", ("Esc", "F8"), "go back to the list of the tasks", PERSON, why=ANSWERS),
    Action("task-close", "task", ("f",), "go back to the sessions", PERSON, why=ANSWERS),
    Action("task-read", "task", ("Up", "Down", "PgUp", "PgDn", "Home", "End", "wheel"), "scroll the text of the task", PERSON, why=ANSWERS),
    Action("task-mark", "task", ("Up", "Down"), "select the option above or below; at first the recommended option is selected", PERSON, "the task has options and fits the window"),
    Action("task-choose", "task", ("1", "2", "3", "4"), "answer with this option; the key only counts after the end of the task stood on the screen", PERSON, "the task has options"),
    Action("task-enter", "task", ("Enter",), "answer with the selected option, say that the work is done, or start to type the answer; after the answer, go to the tab of the session while the answer is not sent or not read", PERSON),
    Action("task-write", "task", ("c",), "type an answer in your own words", PERSON),
    Action("task-remove", "task", ("x",), "remove the task without an answer; the session hears that you removed it. When it is not certain that an answer arrived, say that it arrived", PERSON),
    Action("task-take-back", "task", ("u",), "take your answer back, or answer again when it is not certain that the answer arrived", PERSON, "the session has not read the answer"),
    Action("task-session", "task", ("Tab",), "close the task and open its session below the sessions", PERSON, "the session is in the list of the sessions", why=ANSWERS),
    Action("task-others", "task", ("m", "q", "?", "F6", "click on a key name", "click on a session", "double click on a session"), "the same as in the list of the tasks", SAME),
    Action("task-send", "task-text", ("Enter",), "send the answer", PERSON),
    Action("task-text-stop", "task-text", ("Esc", "F8"), "stop typing; the text stays until STEER-IT ends", NOT_NEEDED),
    Action("task-text-read", "task-text", ("PgUp", "PgDn", "wheel"), "scroll the text of the task", NOT_NEEDED),
    Action("task-text-type", "task-text", ("a character", "a pasted text", "Left", "Right", "Home", "End", "Backspace", "Del", "Ctrl+U"), "change the text", PERSON),
    Action("panel-cancel", "panel", ("Esc",), "close the panel; nothing starts", NOT_NEEDED),
    Action("panel-start", "panel", ("Enter",), "start the session", START, "the last line names no reason why it cannot start"),
    Action("panel-worker", "panel", ("Enter",), "open the worker of this folder; nothing starts", OPEN, "the role is worker and the folder has a worker already", ("steer attach NAME",)),
    Action("panel-field", "panel", ("Tab", "Shift+Tab"), "go to the next field or the one before", NOT_NEEDED),
    Action("panel-more", "panel", ("Ctrl+R",), "show or hide the fields for the role and the record", NOT_NEEDED),
    Action("panel-choice", "panel", ("Left", "Right", "Up", "Down"), "change the choice of the field", f"{START} --tool TOOL --role ROLE --model MODEL --effort EFFORT --autocompact SIZE", "the field has choices; for the field Folder the command has no option, it starts in the folder where it runs"),
    Action("panel-access", "panel", ("Left", "Right", "Up", "Down"), "give full access", PERSON, "the field Access of Codex or Copilot"),
    Action("panel-path", "panel", ("/", "~", "."), "type the path of another folder", START, "the field Folder; the command starts in the folder where it runs"),
    Action("panel-text", "panel", ("a character", "a pasted text"), "type into the field, such as the first message", f"{START} --prompt FILE", "the field takes text"),
    Action("panel-erase", "panel", ("Backspace", "Ctrl+U"), "delete the last character, or the whole text", NOT_NEEDED, "the field takes text"),
    Action("goal-close", "goal", ("Esc",), "close the form; nothing is stored; when you changed something, the first Esc says so and the second one closes", NOT_NEEDED),
    Action("goal-check", "goal", ("Enter",), "check the form and show the question with the old and the new text", PERSON),
    Action("goal-field", "goal", ("Tab", "Shift+Tab"), "go to the next field or the one before", NOT_NEEDED),
    Action("goal-line", "goal", ("Up", "Down"), "go to the line above or below, and from the first or last line to the next field", NOT_NEEDED),
    Action("goal-choice", "goal", ("Left", "Right"), "change the choice of the field", NOT_NEEDED, "the field has choices"),
    Action("goal-caret", "goal", ("Left", "Right", "Home", "End"), "move inside the text", NOT_NEEDED, "the field takes text"),
    Action("goal-text", "goal", ("a character", "a pasted text"), "type into the field; a pasted text keeps its lines in the field for the goal and becomes one line in the others", NOT_NEEDED, "the field takes text"),
    Action("goal-erase", "goal", ("Backspace", "Del", "Ctrl+U"), "delete the character before or after, or the whole text", NOT_NEEDED, "the field takes text"),
    Action("goal-yes", "goal-question", ("y",), "store the change, or discard it; y only counts after the question stood on the screen", PERSON),
    Action("proposal-no", "goal-question", ("n",), "refuse the goal that an agent proposed; n only counts after the question stood on the screen", PERSON, "the question shows a proposed goal"),
    Action("goal-no", "goal-question", ("Esc", "n"), "go back to the form with its text; from the question to discard, close it and keep the change; from a proposed goal, Esc closes it and you answer later", NOT_NEEDED),
    Action("goal-read", "goal-question", ("Up", "Down", "PgUp", "PgDn"), "read the rest of the question", NOT_NEEDED, "the question is longer than the box"),
    Action("stop-yes", "stop", ("y",), "stop the session; the first y only counts after the question stood on the screen", "steer stop NAME"),
    Action("stop-no", "stop", ("any other key",), "close the question; the session runs on", NOT_NEEDED),
    Action("question-yes", "question", ("a",), "show it, also the last answers, the last calls and the command that waits", PERSON, part=("steer activity all",)),
    Action("question-no", "question", ("n",), "show nothing of it", PERSON, "it is the first question: Show what each agent is doing?", ("steer activity off",)),
    Action("question-no-more", "question", ("n",), "show what each agent does, but no answers and calls, and do not ask again", PERSON, "it is the second question: Show more of each Claude Code session?", ("steer activity on",)),
    Action("room-yes", "room", ("y",), "give the room, or end it; the first y only counts after the question stood on the screen", PERSON),
    Action("room-size", "room", ("r",), "ask for the next size: 8 hours and 200 messages, 4 and 100, or 12 and 400", PERSON, "the question gives room"),
    Action("room-no", "room", ("any other key",), "close the question; nothing changed", NOT_NEEDED),
    Action("keys-close", "keys", ("Esc", "?", "Space", "Enter"), "close the box", NOT_NEEDED),
    Action("keys-click", "keys", ("click", "wheel"), "close the box", NOT_NEEDED, "the click hits a session or the name of a key"),
    Action("keys-pass", "keys", ("any other key",), "close the box and do what the key does with the sessions", SAME),
    Action("note-close", "note", ("any key",), "close the box", PERSON),
    Action("note-activity-off", "note", ("a",), "stop showing what each agent does", "steer activity off", "the box is about the screen of a Herdr tab"),
    Action("tab-cockpit", "tab", COCKPIT_KEYS, "go to the cockpit, or from the cockpit to the last tab", PERSON, part=("steer cockpit read NAME",), why=FRONT),
    Action("tab-near", "tab", TAB_KEYS, "go to the tab before or after", PERSON, part=("steer cockpit read NAME",), why=FRONT),
    Action("tab-click", "tab", ("click on a tab",), "go to this tab", PERSON, part=("steer cockpit read NAME",), why=FRONT),
    Action("tab-waiting", "tab", WAITING_KEYS, "from the tab of a session, go to the next session that waits for you, or to the cockpit when that one has no tab", PERSON, "another session waits", ("steer cockpit read NAME",), why=FRONT),
    Action("tab-tasks", "tab", ("F8",), "answer the questions and tasks for you: go to the cockpit and open the one that the front page shows, else their list", PERSON, why=ANSWERS),
    Action("tab-scroll", "tab", ("F7", "wheel"), "show the earlier output of the tab; there, the arrows, PgUp, PgDn, Home and End move, Space marks, Enter copies, and Esc goes back to the program", PERSON, "the program in the tab does not fill the whole screen; for the wheel also: it did not ask for the mouse", ("steer cockpit read NAME",), why=FRONT),
    Action("restart", "none", (), "end a session and open the same conversation again", "steer restart NAME"),
    Action("move", "none", (), "bring a session from another window into STEER-IT", PERSON, part=("steer move NAME",)),
    Action("send", "none", (), "send an order to a session", "steer send --order --to NAME --record RECORD --repo REPO --deliver"),
)


def run(as_json: bool = False) -> int:
    print(json.dumps({"version": JSON_VERSION, "states": STATES, "actions": [asdict(action) for action in ACTIONS]}, ensure_ascii=False) if as_json else report())
    return 0


def report() -> str:
    blocks = ["\n".join([f"{told}:", *(line for action in ACTIONS if action.state == state for line in _lines(action))]) for state, told in STATES.items()]
    return "\n\n".join([*blocks, f"{len(ACTIONS)} actions. {sum(action.command == PERSON for action in ACTIONS)} of them say {PERSON}: no command does them for an agent."])


KEYS = tuple(dict.fromkeys(key for action in ACTIONS for key in action.keys if " " not in key and key not in ("wheel", "click")))


def _lines(action: Action) -> list[str]:
    keys = f"{' '.join(action.keys) if all(len(key) < 10 for key in action.keys) else ', '.join(action.keys)}: " if action.keys else ""
    part = f" (nearest: {' or '.join(action.part)})" if action.part else ""
    return [f"  {keys}{action.does}", *([f"    when: {action.when}"] if action.when else []), f"    command: {action.command}{part}", *([f"    why: {action.why}"] if action.why else [])]
