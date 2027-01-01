import contextlib
import fcntl
import os
import re
import secrets
import shlex
import signal
import stat
import string
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import NewType, Protocol

from steer_it import beside, cells, keys, own_scope, privacy, terminal
from steer_it.session import environment

Handle = NewType("Handle", str)
SESSION = "steer-it"
COCKPIT = "cockpit"
BEHIND = "steer-load"
LEAST = (3, 2)
MARK = "STEER_IT_ENGINE"
HOSTED = "STEER_IT_HOSTED"
FROM_COCKPIT = "STEER_IT_FROM_COCKPIT"
WAIT = 10
ENDS_WITHIN = 10
PROVES_FOR = 2
PROVES_AT_MOST = 6
TURN_WITHIN = 30
LOOK_EVERY = 0.05
LONGEST_SOCKET = 100
TAIL = 20
LONGEST_NAME = 40
NO_NAME = "session"
DEAD_LINE = "Pane is dead ("
LAUNCHER = ("env", "-u", "TMUX", "-u", "TMUX_PANE")
KEY_OPTION = "@steer_key"
OPENED_BY = "@steer_opened_by"
RESTARTS = "@steer_restarts"
LOCKS = "@steer_locks"
DOCKED = "@docked"
OPENINGS, DOCKINGS = "@openings", "@dockings"
VIEWERS = "#{window_active_clients}"
COUNTS_AN_OPENING = f'set -wF {OPENINGS} "#{{e|+:#{{{OPENINGS}}},1}}"'
OPENS_A_TAB = ("session-window-changed[8264]", "client-session-changed[8264]", "window-pane-changed[8264]")
COUNTS_A_DOCKING = f"#{{e|+:#{{{DOCKINGS}}},1}}"
SEEN_SIGNS = re.compile("[\u2801-\u28ff]+")
STANDS = "#{pane_id} #{pane_in_mode} #{cursor_x} #{cursor_y}"
AS_OPENED = f"#{{window_id}}:#{{{OPENINGS}}}:#{{{DOCKINGS}}}"
ABOVE = "@above"
GUESS = "@guess"
ANSWERED, TOLD_COUNT = "@answered", "@told_count"
LET_GO = "@let_go"
RUNS = "@steer_runs"
LOADS = "@steer_loads"
PROVES = "@steer_proves"
ENDS = "@steer_ends"
TOLD = "@steer_told"
OUTSIDE = "STEER_IT_OUTSIDE"
SHOWS = "@steer_shows"
INSIDE = "@steer_inside"
HIDES_WITHIN = 10
HELD_BACK = "They are not shown here: they can hold text of Codex or Copilot, and this terminal is inside another multiplexer, where an agent could read it. To read them, run the same command in a terminal outside it before the cockpit starts again."
DIED_WAITING = "the cockpit ended while this command waited to open it, so nothing opened here. Run the same command again"
STILL_SHOWS = "the cockpit did not hide the text of Codex and Copilot, and this terminal is inside another multiplexer, where an agent could read it. Run the same command again in a moment"
PROCESS_ID = re.compile(r"[2-9]|[1-9][0-9]{1,8}")
PROCESS = re.compile(r"([1-9][0-9]{0,9}):([0-9]{1,20})")
DOCK_SHARE = "60%"
HOLDER = ("sh", "-c", "trap '' INT QUIT TSTP; exec tail -f /dev/null")
PANE_FIELDS = "#{pane_dead}\t#{pane_dead_status}\t#{pane_dead_signal}"
WINDOW_FIELDS = f"#{{window_id}}\t{PANE_FIELDS}\t#{{{KEY_OPTION}}}\t#{{pane_pid}}\t#{{{OPENED_BY}}}\t#{{window_name}}"
IN_COCKPIT = f"docked #{{{DOCKED}}}"
STATES = f"#{{pane_id}}\t{PANE_FIELDS}\t#{{pane_pid}}"
PANES = f"#{{pane_id}}\t#{{window_id}}\t#{{{RESTARTS}}}\t#{{pane_dead}}\t#{{pane_pid}}"
WAITING_STYLE = "fg=colour209,bold"
WIDEST = 1000
WAITS_HERE, WAITS, SAYS = "@waits_here", "@waits", "@says"
CONFIG = """\
set -s escape-time 0
set -s exit-empty on
set -s extended-keys on
set -s focus-events on
set -g prefix None
set -g prefix2 None
set -g mouse on
set -g display-time 1500
set -g remain-on-exit failed
set -gq remain-on-exit-format ''
set -g window-size latest
set -g status on
set -g status-interval 0
unbind -a -T prefix
unbind -a -T root
unbind -a -T copy-mode
unbind -a -T copy-mode-vi
set-hook -g pane-exited 'set -agF @ended " #{hook_pane}:0:"'
set-hook -g pane-died 'set -agF @ended " #{hook_pane}:#{pane_dead_status}:#{pane_dead_signal}"'
"""
TABS = """\
set -g renumber-windows on
set -g status-style default
set -g pane-border-style fg=colour238
set -g pane-active-border-style fg=colour238
set -g status-left ""
set -g @lives "#{W:#{?#{&&:#{==:#{window_id},#{@cockpit}},#{!=:#{pane_dead},1}},1,}}"
set -g @told "#{?#{==:#{window_id},#{@cockpit}},,#{?#{E:@lives},#{@says},}}"
set -g @next "#{e|>:#{@waits},#{?#{||:#{@waits_here},#{&&:#{@above},#{!=:#{@guess},1}}},1,0}}"
set -g @tight "#{&&:#{&&:#{!=:#{E:@told},},#{E:@next}},#{e|<:#{client_width},110}}"
set -g @scroll "#{?#{&&:#{&&:#{!=:#{window_id},#{@cockpit}},#{!=:#{alternate_on},1}},#{&&:#{&&:#{==:#{E:@told},},#{!=:#{E:@next},1}},#{e|>=:#{client_width},110}}}, F7: scroll back ,}"
set -g @back "#{?#{E:@tight}, Esc: back , Space: mark  Enter: copy  Esc: back }"
set -g @bar "#{?#{!=:#{E:@told},}, #{E:@told} ,}#{?#{E:@next}, WAITING_KEY: next waiting ,}#{?#{pane_in_mode},#{E:@back},#{?#{E:@tight}, COCKPIT_KEY: cockpit ,#{@steer}#{E:@scroll}}}"
set -g status-right "#{?#{!=:#{@answered},}, #{@answered} ,#{E:@bar}}"
set -g status-right-style default
set -g @steer " PREVIOUS_KEY NEXT_KEY: tabs  COCKPIT_KEY: cockpit "
set -g status-right-length 110
set -g window-status-separator ""
set -g window-status-format "#{?#{==:#{@above},#{window_id}},#[fg=colour221#,bold],} #{?#{==:#{window_id},#{@cockpit}},STEER-IT!,#{?#{@waits_here},! ,}#W} "
set -g window-status-current-format "#{?#{@above},#[default],} #{?#{==:#{window_id},#{@cockpit}},STEER-IT!,#{?#{@waits_here},! ,}#W} "
set -g window-status-current-style fg=colour221,bold
set -g window-status-bell-style underscore
set -g message-style fg=colour221,bold
set -g assume-paste-time 0
set -g @again 0
set -g @now "%s"
set -g mode-keys vi
set -g mode-style fg=colour221,bold,underscore
set -g history-limit 10000
set -s set-clipboard external
set -s terminal-features[90] "*:clipboard"
"""
BAR = """\
set -g status-format[0] "#[align=left fg=colour245]#{?#{client_utf8},""" + "\\u2500" * WIDEST + "," + "-" * WIDEST + """}"
set -g status-format[1] "#[align=left range=left]#{E:status-left}#[norange default]#[list=on align=left]#[list=left-marker]<#[list=right-marker]>#[list=on]#{W:#[range=window|#{window_index} #{E:window-status-style}#{?window_bell_flag, #{E:window-status-bell-style},}]#[push-default]#{E:window-status-format}#[pop-default]#[norange default],#[range=window|#{window_index} list=focus #{E:window-status-current-style}#{?window_bell_flag, #{E:window-status-bell-style},}]#[push-default]#{E:window-status-current-format}#[pop-default]#[norange list=on default]}#[nolist align=right range=right #{E:status-right-style}]#[push-default]#{E:status-right}#[pop-default]#[norange default]"
set -gq message-line 1
set -g status 2
"""
TOLD_FOR = 6
ONE_MORE = f"#{{e|+:0#{{{TOLD_COUNT}}},1}}"
FORGETS = f'if -F "##{{==:##{{{TOLD_COUNT}}},#{{{TOLD_COUNT}}}}}" "set -gu {ANSWERED}"'
TELLS = f"set -g {ANSWERED} \"WORDS\" ; set -gF {TOLD_COUNT} '{ONE_MORE}' ; run-shell -b -d {TOLD_FOR} -C '{FORGETS}'"
FILLS = TELLS.replace("WORDS", "This program shows its earlier output itself. To copy, hold Shift and drag")
NOTHING_EARLIER = TELLS.replace("WORDS", "This tab has no earlier output")
COPIED = TELLS.replace("WORDS", "Sent to the clipboard of your terminal")
LET_GO_FOR = 3
RELEASED_AT = f"#{{e|+:#{{T:@now}},{LET_GO_FOR}}}"
WAITS_FOR_THE_RELEASE = f'set -gF {LET_GO} "{RELEASED_AT}"'
RELEASED_AFTER_A_TASK = f"#{{?#{{{GUESS}}},#{{{LET_GO}}},{RELEASED_AT}}}"
GONE = f'set -gu {ABOVE} ; set -gF {LET_GO} "{RELEASED_AFTER_A_TASK}" ; set -gu {GUESS}'
BECOMES_A_GUESS = f'set -gF {LET_GO} "#{{?#{{&&:#{{{ABOVE}}},#{{!=:#{{{GUESS}}},1}}}},{RELEASED_AT},#{{{LET_GO}}}}}" ; set -g {GUESS} 1'
TAB_KEY = """\
bind {table} {key} {{ if -F '#{{@above}}' {{ run-shell -C '{gone} ; select-window -t #{{@above}} ; {moves}' }} {{ if -F '#{{!=:#{{session_windows}},1}}' {moves} }} {stay} }}
"""
MOVES = {keys.NEXT: "next-window", keys.PREVIOUS: "previous-window"}
KEY_TABLES = """\
bind {table} MouseDown1Status {{ if -F '#{{@above}}' {{ {gone} }} ; select-window -t = {stay} }}
bind {table} DoubleClick1Status {{ if -F '#{{@above}}' {{ {gone} }} ; select-window -t = {stay} }}
bind {table} TripleClick1Status {{ if -F '#{{@above}}' {{ {gone} }} ; select-window -t = {stay} }}
bind {table} F7 {{ if -F '{own}' {{ send-keys F7 }} {{ if -F '#{{pane_in_mode}}' {{ copy-mode -eu }} {{ if -F '#{{alternate_on}}' {{ {fills} }} {{ if -F '#{{history_size}}' {{ copy-mode -eu }} {{ {nothing} }} }} }} }} {stay} }}
"""
OWN = "#{&&:#{==:#{window_id},#{@cockpit}},#{==:#{pane_index},0}}"
PASSES = f"#{{||:#{{||:#{{alternate_on}},#{{mouse_any_flag}}}},{OWN}}}"
WHEEL = 3
SCROLL_KEYS = """\
bind {table} WheelUpPane {{ if -F '#{{pane_in_mode}}' {{ send-keys -X -N {wheel} scroll-up }} {{ if -F '{passes}' {{ send-keys -M }} {{ if -F '#{{history_size}}' {{ copy-mode -e ; send-keys -X -N {wheel} scroll-up }} }} }} {stay} }}
bind {table} WheelDownPane {{ if -F '#{{pane_in_mode}}' {{ if -F '#{{&&:#{{selection_active}},#{{e|<=:#{{scroll_position}},{wheel}}}}}' {{ send-keys -X history-bottom }} {{ send-keys -X -N {wheel} scroll-down }} }} {{ send-keys -M }} {stay} }}
"""
COPY_KEYS = """\
bind -T copy-mode-vi Up send-keys -X cursor-up
bind -T copy-mode-vi Down send-keys -X cursor-down
bind -T copy-mode-vi Left send-keys -X cursor-left
bind -T copy-mode-vi Right send-keys -X cursor-right
bind -T copy-mode-vi PPage send-keys -X page-up
bind -T copy-mode-vi NPage { if -F '#{&&:#{selection_active},#{e|<=:#{scroll_position},#{pane_height}}}' { send-keys -X history-bottom } { send-keys -X page-down } }
bind -T copy-mode-vi Home send-keys -X history-top
bind -T copy-mode-vi End send-keys -X history-bottom
bind -T copy-mode-vi Escape send-keys -X cancel
bind -T copy-mode-vi C-c send-keys -X cancel
bind -T copy-mode-vi Space send-keys -X begin-selection
bind -T copy-mode-vi Enter { if -F '#{selection_active}' { send-keys -X copy-selection-and-cancel ; COPIED } { send-keys -X cancel } }
"""
LINE = """\
set -g pane-border-status top
set -g pane-border-format '#{{?#{{==:#{{pane_index}},0}},#[fg=colour221#,bold] {line} #[default],}}'
"""
OPENERS = ("Enter", "KPEnter", "Tab")
ANSWERS = (
    *(f"{held}{key}" for held in ("", "S-", "C-", "M-") for key in OPENERS),
    *("C-j", "C-m", "C-i"),
    *(f"{held}{digit}" for held in ("", "C-", "M-") for digit in "0123456789"),
    *(f"KP{digit}" for digit in "0123456789"),
)
CHOICES = ("Escape", "BTab", "C-c", "Up", "Down", "Left", "Right")
LETTERS = (*string.ascii_letters, "Space")
LEFT = "@left"
HELD_KEYS = "".join(
    [
        *(f"bind -T opened {key} switch-client -T opened\n" for key in ANSWERS + LETTERS + CHOICES),
        "bind -T opened Any if -F '#{!=:#{mouse_x},}' { switch-client -T opened } { switch-client -T opened ; send-keys }\n",
        *(f"bind -T same {key} if -F '#{{{LEFT}}}' {{ switch-client -T root ; send-keys }} {{ set -gF @again '#{{e|+:#{{@again}},1}}' ; switch-client -T same }}\n" for key in ANSWERS),
        *(f"bind -T same {key} {{ switch-client -T root ; send-keys }}\n" for key in LETTERS),
        "bind -T same Any if -F '#{!=:#{mouse_x},}' { switch-client -T same ; send-keys -M } { switch-client -T same ; send-keys }\n",
    ]
)
TABLES = {"-n": "", "-T opened": "; switch-client -T opened", "-T same": "; switch-client -T same"}
MARKED = """\
set -g @cockpit {cockpit}
set -w -t {cockpit} remain-on-exit on
set -gu @steer_proves
set-hook -w -t {cockpit} pane-died {{ if -F '#{{&&:#{{session_attached}},#{{==:#{{pane_index}}#{{@steer_proves}},0}}}}' {{ detach-client -s ={session} }} }}
"""
KEPT_KEYS = "@steer_keys"
NEXT_WAITING = "bind {table} {key} {{ send-keys -t {cockpit}.0 F6 {stay} }}\n"
TOGGLE = """\
bind {table} F8 {{ select-window -t {cockpit} ; select-pane -t {cockpit}.0 ; send-keys -t {cockpit}.0 F8 }}
bind {table} F12 {{ {goes} }}
"""
GOES = "@steer_goes"
CHANGES_VIEW = """\
set -g {left} 1 ; if -F '#{{==:#{{window_id}},{cockpit}}}' {{ if -F '#{{!=:#{{@docked}},}}' {{ select-pane -t {cockpit}.0 ; send-keys -t {cockpit}.0 F12 }} {{ if -F '#{{W:#{{?window_last_flag,1,}}}}' {{ last-window }} }} }} {{ select-window -t {cockpit} }}"""
GOES_BACK_AFTER, NOT_HELD_AFTER = 0.15, 1.1
HOLDABLE = """\
bind {table} {key} {{ set -gF @beat '#{{e|+:0#{{@beat}},1}}' ; if -F '#{{@streak}}' {{ set -gF @streak '#{{?#{{==:#{{@streak}},1}},2,3}}' }} {{ set -g @streak 1 ; {goes} }} ; run-shell -b -d {soon} -C 'if -F "##{{==:##{{@beat}},#{{@beat}}}}" {{ if -F "##{{==:##{{@streak}},2}}" {{ #{{{option}}} }} ; set -g @streak 1 }}' ; run-shell -b -d {later} -C 'if -F "##{{==:##{{@beat}},#{{@beat}}}}" {{ set -gu @streak }}' }}
"""
LET_THROUGH = "bind {table} {key} {{ if -F '{own}' {{ }} {{ send-keys }} {stay} }}\n"
PRESSED = "@pressed"
TAKES_A_GUESS = f"#{{&&:#{{{ABOVE}}},#{{==:#{{{GUESS}}},1}}}}"
TAKES_ALL, TAKES_A_NUMBER = f"#{{{ABOVE}}}", f"#{{&&:#{{{ABOVE}}},#{{!=:#{{{GUESS}}},1}}}}"
NOT_ASKED = 5
IS_HELD = f"#{{e|<:#{{T:@now}},#{{{LET_GO}}}}}"
ALT_NUMBER = """\
bind {table} M-{number} {{ set -gF {pressed} '#{{T:@now}}' ; if -F '{takes}' {{ send-keys -t {cockpit}.0 -H {sent} {stay} }} {{ if -F '{is_held}' {{ {waits} {stay} }} {{ {other} }} }} }}
"""
JUST_PRESSED = f"#{{e|<:#{{T:@now}},#{{e|+:0#{{{PRESSED}}},{LET_GO_FOR}}}}}"
JUST_WENT = f"#{{&&:#{{e|<:#{{e|+:#{{T:@now}},1}},#{{{LET_GO}}}}},#{{!=:{OWN},1}}}}"
CLICKS = "".join(f"bind -n {click}Pane {{ if -F '{JUST_WENT}' {{ }} {{ send-keys -M }} }}\n" for click in ("MouseDown1", "MouseUp1", "SecondClick1", "DoubleClick1", "TripleClick1"))
OPENED, SAME, ROOT = "opened", "same", "root"
PASSED = {"-n": "send-keys", "-T opened": "switch-client -T opened", "-T same": f"if -F '#{{{LEFT}}}' {{ switch-client -T root ; send-keys }} {{ set -gF @again '#{{e|+:#{{@again}},1}}' ; switch-client -T same }}"}
ALL_KEYS_FOR = 0.3
RELEASED_AFTER = 1.1
TRIES = 30
WINDOW_ID = re.compile(r"@[0-9]+")
PANE_ID = re.compile(r"%[0-9]+")
LEFT_ALONE = re.compile(r"left [0-9]+")
OPENED_SO_FAR = re.compile(r"@[0-9]+:[0-9]*:[0-9]*")
KEY = re.compile(r"[A-Za-z0-9._:-]{1,120}")
ROW = re.compile(r"(@[0-9]+)\t([01])\t([0-9]*)\t([0-9]*)\t([A-Za-z0-9._:-]*)\t([0-9]*)\t([^\t]*)\t(.*)")
SESSION_ID = re.compile(r"[0-9a-fA-F-]{8,64}")
DRAWING = re.compile(r"([0-9]+) ([0-9]+) ([01]) ([0-9]*) ?(.*)")


class EngineError(Exception):
    pass


class NotJudged(EngineError):
    def __init__(self) -> None:
        super().__init__("tmux does not say who sees a tab")


class Crashed(EngineError):
    def __init__(self, signed: str, trace: list[str], private: bool) -> None:
        super().__init__("the cockpit stopped with an error that no terminal showed")
        self.signed, self.trace, self.private = signed, trace, private


@dataclass(frozen=True)
class Window:
    handle: Handle
    name: str
    ended: bool
    exit_code: int | None
    signal: int | None
    key: str = ""
    pane_pid: int | None = None
    by: str = ""


@dataclass(frozen=True)
class Drawing:
    title: str
    across: int
    down: int
    types: bool
    lines: list[str]


@dataclass(frozen=True)
class Pane:
    id: str
    window: Handle
    pid: int | None
    mark: str


@dataclass(frozen=True)
class Ended:
    handle: Handle
    exit_code: int | None
    signal: int | None


@dataclass(frozen=True)
class Place:
    shown: Handle | None
    docked: Handle | None
    above: bool
    typing: bool
    guess: bool = False


@dataclass(frozen=True)
class Cockpit:
    pid: int
    version: str


@dataclass(frozen=True)
class Behind:
    pane: str
    pid: int
    process: str


@dataclass(frozen=True)
class Taken:
    pane: str
    signed: str


class Engine(Protocol):
    def start(self, cockpit: list[str], version: str = "") -> None: ...
    def attach(self, outside: bool = False) -> int: ...
    def shows_text(self) -> bool: ...
    def text_gone(self) -> None: ...
    def detach(self) -> None: ...
    def running(self) -> bool: ...
    def cockpit_alive(self) -> bool: ...
    def cockpit(self) -> Cockpit | None: ...
    def turn(self) -> contextlib.AbstractContextManager[None]: ...
    def end_cockpit(self, cockpit: Cockpit) -> bool: ...
    def hand_over(self, name: str, text: str) -> Path: ...
    def start_behind(self, cockpit: list[str]) -> Behind: ...
    def lives_behind(self, behind: Behind) -> bool: ...
    def tail_behind(self, behind: Behind) -> list[str]: ...
    def take_over(self, behind: Behind, version: str) -> Taken | None: ...
    def proves(self, behind: Behind, taken: Taken) -> bool: ...
    def end_behind(self, behind: Behind | None = None) -> None: ...
    def lay_keys(self) -> None: ...
    def attached(self) -> bool: ...
    def viewers(self) -> list[int]: ...
    def looks(self) -> list[tuple[int, str]]: ...
    def cockpit_tail(self, outside: bool = False) -> list[str]: ...
    def signed(self) -> str: ...
    def crash(self) -> tuple[str, list[str], bool]: ...
    def told_crash(self, signed: str) -> None: ...
    def server(self) -> int: ...
    def given(self, name: str) -> str: ...
    def stop(self) -> None: ...
    def open(self, name: str, argv: list[str], env: dict[str, str], key: str = "", place: Path | None = None) -> Handle: ...
    def close(self, handle: Handle) -> None: ...
    def show(self, handle: Handle) -> None: ...
    def show_cockpit(self) -> None: ...
    def mark_waiting(self, handle: Handle, waiting: bool) -> None: ...
    def note(self, handle: Handle, words: str) -> None: ...
    def rename(self, handle: Handle, name: str) -> None: ...
    def opened_by(self, handle: Handle, session: str) -> None: ...
    def count_waiting(self, count: int) -> None: ...
    def say(self, words: str) -> None: ...
    def shown(self) -> Handle | None: ...
    def last_key(self) -> float: ...
    def windows(self) -> list[Window]: ...
    def capture(self, handle: Handle, columns: int, rows: int) -> list[str]: ...
    def look(self, handle: Handle) -> tuple[str, list[str]]: ...
    def events(self) -> Iterator[Ended]: ...
    def dock(self, handle: Handle, typing: bool = True, share: int = 0) -> None: ...
    def fit(self, share: int) -> None: ...
    def height(self) -> int: ...
    def undock(self) -> None: ...
    def place(self) -> Place: ...
    def stand_above(self, handle: Handle, share: int, coming: bool = True, guess: bool = False) -> bool: ...
    def becomes(self, guess: bool) -> None: ...
    def not_above(self) -> None: ...
    def lower(self) -> None: ...
    def free_keys(self) -> None: ...
    def just_pressed(self) -> bool: ...
    def tell(self, words: str) -> None: ...
    def docked(self) -> Handle | None: ...
    def typing(self) -> bool: ...
    def focus_cockpit(self) -> None: ...


type Runner = Callable[..., subprocess.CompletedProcess[str]]


def folder() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) if runtime else _private(Path(tempfile.gettempdir()) / f"steer-it-{os.getuid()}")
    return beside.own(base / "steer-it") / "host"


def alt(number: int) -> str:
    return f"\x1b[{ord(str(number))};3u"


def leave_hosted() -> bool:
    return os.environ.pop(HOSTED, "") == "1"


def leave_cockpit() -> bool:
    return os.environ.pop(FROM_COCKPIT, "") == "1"


def bare_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name not in ("TMUX", "TMUX_PANE")}


def printable(text: str) -> str:
    return "".join(letter for letter in text if letter.isprintable())[:LONGEST_NAME]


def parse_version(text: str) -> tuple[int, int] | None:
    found = re.search(r"(\d+)\.(\d+)", text)
    return (int(found[1]), int(found[2])) if found else None


def _moved_to(place: Path) -> list[str]:
    return ["env", "-C", os.path.join(os.fspath(place.absolute()), "")]


def _launched(argv: list[str], place: Path | None) -> list[str]:
    folder = _moved_to(place) if place is not None else []
    known = environment() if argv[0] == "claude" else None
    first = ["-u", beside.VARIABLE, f"PATH={known['PATH']}"] if known else []
    return own_scope.start([*folder, *LAUNCHER, *first, *argv])


def _kind(guess: bool) -> str:
    return BECOMES_A_GUESS if guess else f"set -gu {GUESS}"


def _literal(name: str) -> str:
    return name.replace("#", "##")


def _shows(seen: str) -> str:
    if not SEEN_SIGNS.fullmatch(seen):
        raise EngineError(f"{seen!r} is not a mark that STEER-IT looks for")
    return f"#{{!=:#{{C:{seen}}},0}}"


def _stands(across: int, down: int) -> str:
    return f"#{{==:#{{pane_in_mode}} #{{cursor_x}} #{{cursor_y}},0 {int(across)} {int(down)}}}"


def _one_word(word: str) -> str:
    return f"{word[:-1]}\\;" if word.endswith(";") else word


def _number(text: str) -> int | None:
    return int(text) if text.isdigit() else None


def _process(pid: int) -> str:
    try:
        return f"{pid}:{Path(f'/proc/{pid}/stat').read_text(encoding='utf-8', errors='replace').rsplit(')', 1)[1].split()[19]}"
    except (OSError, IndexError):
        return f"{pid}:0"


def _lives(process: str) -> bool:
    found = PROCESS.fullmatch(process)
    return found is not None and Path(f"/proc/{found[1]}").exists() and _process(int(found[1])) == process


def for_terminal(lines: list[str], private: bool, outside: bool) -> list[str]:
    return [HELD_BACK] if private and not outside else lines


def _started_outside(pid: str) -> bool:
    try:
        return pid.isdigit() and f"{OUTSIDE}=1".encode() in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return False


def _private(place: Path) -> Path:
    try:
        place.mkdir(mode=0o700, parents=True)
        place.chmod(0o700)
    except FileExistsError:
        pass
    found = place.lstat()
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
        raise EngineError(f"{place} is not a folder of this user, so STEER-IT does not use it")
    if stat.S_IMODE(found.st_mode) != 0o700:
        raise EngineError(f"{place} has mode {stat.S_IMODE(found.st_mode):o}, so other users can reach it. Run: chmod 700 {place}")
    return place


def _in_cockpit(lines: list[str]) -> list[str]:
    parts = next((line.split()[1:] for line in lines if line.startswith("docked")), [])
    return parts if len(parts) == 4 and WINDOW_ID.fullmatch(parts[0]) else []


def _named(text: str, bound: keys.Keys) -> str:
    for name, action in (("WAITING_KEY", keys.WAITING), ("COCKPIT_KEY", keys.COCKPIT), ("PREVIOUS_KEY", keys.PREVIOUS), ("NEXT_KEY", keys.NEXT)):
        text = text.replace(name, bound.short(action))
    return text


def _tab_keys(bound: keys.Keys) -> str:
    return "".join(TAB_KEY.format(table=table, key=keys.in_tmux(key), moves=moves, stay=stay, gone=GONE) for table, stay in TABLES.items() for action, moves in MOVES.items() for key in (keys.ALWAYS[action], *bound.own[action]))


def _view_keys(bound: keys.Keys, cockpit: Handle, before: list[str]) -> str:
    goes = CHANGES_VIEW.format(cockpit=cockpit, left=LEFT)
    lines = [f'set -g {GOES} "{goes}"\n']
    taken = [keys.in_tmux(key) for own in bound.own.values() for key in own]
    known = [keys.in_tmux(key) for own in keys.DEFAULTS.values() for key in own] + [key for key in before if keys.BOUND.fullmatch(key)]
    for table, stay in TABLES.items():
        lines.append(TOGGLE.format(table=table, cockpit=cockpit, goes=goes))
        lines += [NEXT_WAITING.format(table=table, key=keys.in_tmux(key), cockpit=cockpit, stay=stay) for key in (keys.ALWAYS[keys.WAITING], *bound.own[keys.WAITING])]
        lines += [HOLDABLE.format(table=table, key=keys.in_tmux(key), goes=goes, option=GOES, soon=GOES_BACK_AFTER, later=NOT_HELD_AFTER) for key in bound.own[keys.COCKPIT]]
        lines += [LET_THROUGH.format(table=table, key=key, own=OWN, stay=stay) for key in dict.fromkeys(known) if key not in taken]
    return "".join([*lines, f'set -g {KEPT_KEYS} "{" ".join(taken)}"\n'])


class TmuxEngine:
    def __init__(self, place: Path, run: Runner = subprocess.run, line: str = "") -> None:
        self.folder = place
        self.line = line
        self.socket = place / "engine"
        self.config = place / "engine.conf"
        self._run = run
        self._seen = 0
        self.holds = 0
        self.turning = threading.Lock()
        self.shows = False

    def tmux(self, *args: str, attached: bool = False, outside: bool = False) -> subprocess.CompletedProcess[str]:
        argv = ["tmux", "-S", str(self.socket), "-f", str(self.config), *args]
        if attached:
            return self._run(argv, env={name: value for name, value in bare_environment().items() if name != OUTSIDE} | ({OUTSIDE: "1"} if outside else {}), check=False)
        return self._run(argv, env=bare_environment(), check=False, capture_output=True, text=True, timeout=WAIT)

    def version(self) -> tuple[int, int] | None:
        try:
            said = self.tmux("-V")
        except OSError, subprocess.SubprocessError:
            return None
        return parse_version(said.stdout) if said.returncode == 0 else None

    def start(self, cockpit: list[str], version: str = "") -> None:
        self._prepare()
        if self.running():
            self.undock()
            self.tmux("set", "-gq", "remain-on-exit-format", "")
            window, started = self._revive(cockpit)
            self._toggle(window)
            self._must("move-window", "-r", "-t", f"={SESSION}")
            if started:
                self._must("set", "-gu", ENDS)
                self._sign(version)
            return
        made = self._must("new-session", "-d", "-s", SESSION, "-n", COCKPIT, "-P", "-F", "#{window_id}", "--", *_moved_to(Path.cwd()), *cockpit)
        self._toggle(self._window_id(made))
        self._sign(version)

    def attach(self, outside: bool = False) -> int:
        if not outside:
            self._wait_until_hidden()
        return self.tmux("attach-session", "-t", f"={SESSION}", attached=True, outside=outside).returncode

    def _wait_until_hidden(self) -> None:
        if not self.running():
            return
        self._must("set", "-ag", INSIDE, f" {_process(os.getpid())}")
        until = time.monotonic() + HIDES_WITHIN
        while self._still_shown():
            if time.monotonic() > until:
                raise EngineError(STILL_SHOWS)
            time.sleep(LOOK_EVERY)

    def _still_shown(self) -> bool:
        said = self._must("display-message", "-p", "-t", f"{self._cockpit()}.0", f"#{{pane_dead}} #{{pane_pid}} #{{{SHOWS}}}")
        dead, _, rest = said.partition(" ")
        pid, _, mark = rest.partition(" ")
        if dead != "0":
            raise EngineError(DIED_WAITING)
        return _lives(mark) or mark.partition(":")[0] == pid

    def shows_text(self) -> bool:
        if os.environ.get("TMUX", "").split(",")[0] != str(self.socket) or self._in_another() or not self._seen_outside_only():
            return False
        if self.shows:
            return True
        self.shows = True
        self._must("set", "-g", SHOWS, _process(os.getpid()))
        return self._seen_outside_only()

    def text_gone(self) -> None:
        if self.shows:
            self._must("set", "-gu", SHOWS)
            self.shows = False

    def _in_another(self) -> bool:
        own = [f"{name}={os.environ[name]}" for name in privacy.MULTIPLEXER_VARIABLES if name in os.environ and name not in privacy.OF_THE_ENGINE]
        return bool(own) and not set(own) <= set(self._must("show-environment", "-g").splitlines())

    def given(self, name: str) -> str:
        said = self.tmux("show-environment", "-g", name)
        if said.returncode != 0 and "unknown variable" not in said.stderr:
            raise EngineError(f"tmux show-environment failed: {said.stderr.strip()}")
        known, _, value = said.stdout.removesuffix("\n").partition("=")
        return value if said.returncode == 0 and known == name else ""

    def _seen_outside_only(self) -> bool:
        said = self._must("display-message", "-p", "-t", f"={SESSION}:", f"inside #{{{INSIDE}}}", ";", "list-clients", "-F", "#{client_pid}")
        inside, *clients = said.splitlines()
        return bool(clients) and not any(map(_lives, inside.split()[1:])) and all(map(_started_outside, clients))

    def detach(self) -> None:
        self.tmux("detach-client", "-s", f"={SESSION}")

    def running(self) -> bool:
        return self.tmux("has-session", "-t", f"={SESSION}").returncode == 0

    def cockpit_alive(self) -> bool:
        return self._must("display-message", "-p", "-t", f"{self._cockpit()}.0", "#{pane_dead}") == "0"

    def cockpit(self) -> Cockpit | None:
        return self._read_cockpit("#{pane_dead}")

    def _read_cockpit(self, gone: str) -> Cockpit | None:
        self._own_folder()
        window = self._option("@cockpit") if self.running() else ""
        if not WINDOW_ID.fullmatch(window):
            return None
        said = self.tmux("display-message", "-p", "-t", f"{window}.0", f"{gone} #{{pane_pid}}")
        dead, _, pid = said.stdout.strip().partition(" ")
        if said.returncode != 0 or dead != "0" or not PROCESS_ID.fullmatch(pid):
            return None
        signed, _, version = self._option(RUNS).partition(" ")
        return Cockpit(int(pid), printable(version) if signed == pid else "")

    @contextlib.contextmanager
    def turn(self) -> Iterator[None]:
        self._own_folder()
        held = os.open(self.folder / "turn", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            until = time.monotonic() + TURN_WITHIN
            while True:
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > until:
                        raise EngineError("another steer starts the cockpit now. Run steer again in a moment") from None
                    time.sleep(LOOK_EVERY)
            yield
        finally:
            os.close(held)

    def end_cockpit(self, cockpit: Cockpit) -> bool:
        if self._option(ENDS) != str(cockpit.pid):
            self._must("set", "-g", ENDS, str(cockpit.pid))
            try:
                os.kill(cockpit.pid, signal.SIGTERM)
            except ProcessLookupError:
                self._must("set", "-gu", ENDS)
        until = time.monotonic() + ENDS_WITHIN
        while (found := self.cockpit()) and found.pid == cockpit.pid:
            if time.monotonic() > until:
                return False
            time.sleep(LOOK_EVERY)
        return True

    def hand_over(self, name: str, text: str) -> Path:
        place = self.folder / name
        self._write(place, text)
        return place

    def start_behind(self, cockpit: list[str]) -> Behind:
        self.end_behind()
        wide, high = self.whole()
        made = self._must("new-session", "-d", "-s", BEHIND, "-x", str(wide), "-y", str(high), "-P", "-F", "#{pane_id} #{pane_pid}", "--", *_moved_to(Path.cwd()), *cockpit)
        pane, _, pid = made.partition(" ")
        if not PANE_ID.fullmatch(pane) or not PROCESS_ID.fullmatch(pid):
            raise EngineError(f"tmux gave no pane id: {made}")
        return Behind(pane, int(pid), _process(int(pid)))

    def lives_behind(self, behind: Behind) -> bool:
        said = self.tmux("display-message", "-p", "-t", behind.pane, "#{pane_dead} #{pane_pid}")
        return said.returncode == 0 and said.stdout.strip() == f"0 {behind.pid}"

    def tail_behind(self, behind: Behind) -> list[str]:
        try:
            lines, private = self._tail(behind.pane)
        except EngineError:
            return []
        return [] if private else lines

    def take_over(self, behind: Behind, version: str) -> Taken | None:
        place, signed = f"{self._cockpit()}.0", self._option(RUNS)
        old = self._must("display-message", "-p", "-t", place, "#{pane_id}")
        swaps = f"swap-pane -d -s {behind.pane} -t {place} ; set -gF {RUNS} '#{{{LOADS}}}' ; set -gu {LOADS}"
        taken = Taken(old, signed)
        rests = f"if-shell -F '##{{==:##{{{PROVES}}},{behind.pid}}}' 'set -gu {PROVES}'"
        self._must("set", "-g", PROVES, str(behind.pid), ";", "run-shell", "-b", "-d", str(PROVES_AT_MOST), "-C", rests, ";", "set", "-g", LOADS, f"{behind.pid} {version}", ";", "if-shell", "-F", "-t", behind.pane, "#{==:#{pane_dead},0}", swaps)
        found = self.cockpit()
        if found is not None and found.pid == behind.pid:
            return taken
        if self._must("display-message", "-p", "-t", place, "#{pane_id}") == behind.pane:
            self._give_back(behind, taken)
        self._must("set", "-gu", PROVES)
        return None

    def proves(self, behind: Behind, taken: Taken) -> bool:
        until = time.monotonic() + PROVES_FOR
        try:
            while not (ended := self._end_of(behind)) and time.monotonic() < until:
                time.sleep(LOOK_EVERY)
        finally:
            self.tmux("set", "-gu", PROVES)
        ended = ended or self._end_of(behind)
        if ended == "1:0":
            self.tmux("detach-client", "-s", f"={SESSION}")
        elif ended:
            self._give_back(behind, taken)
        return ended in ("", "1:0")

    def proven(self) -> Cockpit | None:
        return self._read_cockpit(f"#{{?{PROVES},1,#{{pane_dead}}}}")

    def took_over(self, behind: Behind) -> bool:
        with contextlib.suppress(EngineError):
            return (found := self.cockpit()) is not None and found.pid == behind.pid
        return False

    def _end_of(self, behind: Behind) -> str:
        said = self._must("display-message", "-p", "-t", behind.pane, "#{pane_dead}:#{pane_dead_status}")
        return said if said.startswith("1") else ""

    def _give_back(self, behind: Behind, taken: Taken) -> None:
        self._must("swap-pane", "-d", "-s", taken.pane, "-t", behind.pane, ";", "set", "-g", RUNS, taken.signed)

    def end_behind(self, behind: Behind | None = None) -> None:
        self.tmux("kill-session", "-t", f"={BEHIND}")
        until = time.monotonic() + ENDS_WITHIN
        while behind is not None and _lives(behind.process):
            if time.monotonic() > until:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(behind.pid, signal.SIGKILL)
                return
            time.sleep(LOOK_EVERY)

    def lay_keys(self) -> None:
        self._toggle(self._cockpit())

    def attached(self) -> bool:
        return bool(self._must("list-clients", "-t", f"={SESSION}", "-F", "#{client_name}"))

    def last_key(self) -> float:
        return max((float(at) for at in self._must("list-clients", "-t", f"={SESSION}", "-F", "#{client_activity}").splitlines()), default=0.0)

    def viewers(self) -> list[int]:
        return [int(pid) for pid in self._must("list-clients", "-t", f"={SESSION}", "-F", "#{client_pid}").splitlines()]

    def looks(self) -> list[tuple[int, str]]:
        rows = self._must("list-clients", "-t", f"={SESSION}", "-F", "#{client_pid} #{client_flags}").splitlines()
        return [(int(pid), flags) for pid, _, flags in (row.partition(" ") for row in rows)]

    def cockpit_tail(self, outside: bool = False) -> list[str]:
        return for_terminal(*self._tail(), outside)

    def _tail(self, pane: str = "") -> tuple[list[str], bool]:
        pane = pane or f"{self._cockpit()}.0"
        said = self.tmux("display-message", "-p", "-t", pane, f"#{{alternate_on}} text #{{{SHOWS}}}", ";", "capture-pane", "-p", "-J", "-S", "-", "-t", pane)
        if said.returncode != 0:
            raise EngineError(f"tmux capture-pane failed: {said.stderr.strip()}")
        mark, _, text = said.stdout.partition("\n")
        lines = text.splitlines()
        shown = [line.rstrip() for line in lines]
        while shown and not shown[-1]:
            shown.pop()
        if shown and shown[-1].startswith(DEAD_LINE):
            shown.pop()
        while shown and not shown[-1]:
            shown.pop()
        return shown[-TAIL:], mark.strip() != "0 text"

    def signed(self) -> str:
        with contextlib.suppress(EngineError):
            return self._ended()[0]
        return ""

    def _ended(self) -> tuple[str, bool]:
        window = self._option("@cockpit")
        if not WINDOW_ID.fullmatch(window):
            return "", False
        said = self._must("display-message", "-p", "-t", f"{window}.0", "#{pane_dead}:#{pane_dead_status} #{pane_pid}:#{pane_dead_time}")
        state, _, name = said.partition(" ")
        by_the_signal = state == "1:" and name.partition(":")[0] == self._option(ENDS)
        return (name, state != "1:0" and not by_the_signal) if state.startswith("1:") else ("", False)

    def crash(self) -> tuple[str, list[str], bool]:
        self._own_folder()
        if not self.running():
            return "", [], False
        signed, crashed = self._ended()
        return signed, *(self._tail() if crashed and signed != self._option(TOLD) else ([], False))

    def told_crash(self, signed: str) -> None:
        if signed:
            self._must("set", "-g", TOLD, signed)

    def server(self) -> int:
        return int(self._must("display-message", "-p", "-t", f"={SESSION}:", "#{pid}"))

    def stop(self) -> None:
        self.tmux("kill-server")

    def open(self, name: str, argv: list[str], env: dict[str, str], key: str = "", place: Path | None = None) -> Handle:
        if key and not KEY.fullmatch(key):
            raise EngineError(f"the window key {key!r} needs 1 to 120 letters, digits, dots, colons, dashes or underscores")
        values = [part for variable, value in env.items() for part in ("-e", f"{variable}={value}")]
        words = [_literal(printable(name) or NO_NAME), *values, "--", *_launched(argv, place)]
        made = self._must("new-window", "-d", "-P", "-F", "#{window_id} #{pane_id}", "-t", f"={SESSION}:", "-n", *map(_one_word, words))
        window, _, pane = made.partition(" ")
        handle = self._window_id(window)
        if not PANE_ID.fullmatch(pane):
            raise EngineError(f"tmux gave no pane id: {made}")
        self._must("set", "-ag", "@panes", f" {pane}={handle}")
        if key:
            self._must("set", "-w", "-t", handle, KEY_OPTION, key)
        if terminal.has(key):
            self._must("set", "-w", "-t", handle, "remain-on-exit", "off")
        return handle

    def opened_by(self, handle: Handle, session: str) -> None:
        if not WINDOW_ID.fullmatch(handle) or not SESSION_ID.fullmatch(session):
            raise EngineError("a tab is opened by one session with an id")
        self._must("set", "-w", "-t", handle, OPENED_BY, session)

    def drawing(self, pane: str) -> Drawing:
        if not PANE_ID.fullmatch(pane):
            raise EngineError(f"{pane!r} is not a pane id")
        about = "#{cursor_x} #{cursor_y} #{cursor_flag} #{pane_in_mode} #{pane_title}"
        first, *lines = self._must("display-message", "-p", "-t", pane, about, ";", "capture-pane", "-e", "-p", "-t", pane).split("\n")
        if not (found := DRAWING.fullmatch(first)):
            raise EngineError("tmux does not say where the cursor of the tab stands")
        return Drawing(found[5], int(found[1]), int(found[2]), found[3] == "1" and found[4] in ("", "0"), lines)

    def close(self, handle: Handle) -> None:
        if self.docked() == handle:
            self.undock()
        self._must("kill-window", "-t", handle)

    def close_unseen(self, handle: Handle, pane: str, opened: str) -> bool:
        if not WINDOW_ID.fullmatch(handle):
            raise EngineError(f"{handle!r} is not a window id")
        if self._option(DOCKED).split()[:2] != [handle, pane]:
            return self._if_unseen(pane, opened, f"kill-window -t {handle}", f"#{{==:#{{window_id}},{handle}}}")
        closed = self._if_unseen(pane, opened, f"set -gu {DOCKED} ; kill-pane -t {pane} ; kill-window -t {handle}")
        if closed and self._option(ABOVE):
            self.tmux(*self._no_question())
        return closed

    def opened(self, pane: str) -> str:
        counted = [word for event in OPENS_A_TAB for word in ("set-hook", "-g", event, COUNTS_AN_OPENING, ";")]
        said = self._must(*counted, "display-message", "-p", "-t", pane, AS_OPENED)
        if not OPENED_SO_FAR.fullmatch(said):
            raise NotJudged
        return said

    def _if_unseen(self, pane: str, opened: str, act: str, also: str = "1") -> bool:
        if not PANE_ID.fullmatch(pane) or not OPENED_SO_FAR.fullmatch(opened):
            raise EngineError(f"{pane!r} is not a pane id, or {opened!r} counts no openings")
        unseen = f"#{{&&:#{{==:#{{pane_id}} {VIEWERS} {AS_OPENED},{pane} 0 {opened}}},{also}}}"
        answer = self._must("if-shell", "-F", "-t", pane, unseen, f"{act} ; display-message -p did", f"display-message -p -t {pane} 'left {VIEWERS}'")
        if answer != "did" and not LEFT_ALONE.fullmatch(answer):
            raise NotJudged
        return answer == "did"

    def show(self, handle: Handle) -> None:
        self.undock()
        self._hold_keys()
        self._leave_scrolling(self._pane_of(handle))
        self._must("select-window", "-t", handle)

    def _leave_scrolling(self, pane: str) -> None:
        self.tmux("if-shell", "-F", "-t", pane, "#{pane_in_mode}", f"send-keys -X -t {pane} cancel")

    def free_keys(self) -> None:
        self.holds += 1
        for table in (OPENED, SAME):
            self._turn_keys(table, ROOT)

    def just_pressed(self) -> bool:
        return self._must("display-message", "-p", "-t", f"={SESSION}:", JUST_PRESSED) == "1"

    def _hold_keys(self) -> None:
        self.holds += 1
        self._turn_keys(ROOT, OPENED)
        threading.Thread(target=self._release_keys, args=(self.holds,), daemon=True).start()

    def _release_keys(self, hold: int) -> None:
        time.sleep(ALL_KEYS_FOR)
        steps = iter((lambda: self._turn_keys(OPENED, SAME, hold), self._wait_for_the_release, lambda: self._turn_keys(SAME, ROOT, hold), lambda: self._turn_keys(OPENED, ROOT, hold)))
        step, tries = next(steps), 0
        while hold == self.holds and tries < TRIES:
            try:
                step()
            except (EngineError, OSError, subprocess.SubprocessError):
                tries += 1
                time.sleep(ALL_KEYS_FOR)
                continue
            if (step := next(steps, None)) is None:
                return

    def _wait_for_the_release(self) -> None:
        hold, pressed = self.holds, None
        while hold == self.holds and (now := self._option("@again")) != pressed:
            pressed = now
            time.sleep(RELEASED_AFTER)

    def _turn_keys(self, before: str, after: str, hold: int = 0) -> None:
        with self.turning:
            if hold not in (0, self.holds):
                return
            for line in self._must("list-clients", "-F", "#{client_key_table}\t#{client_name}").splitlines():
                table, _, client = line.partition("\t")
                if table == before or after == OPENED:
                    self.tmux(*(("set", "-gu", LEFT, ";") if after == OPENED else ()), "switch-client", "-c", client, "-T", after)

    def dock(self, handle: Handle, typing: bool = True, share: int = 0) -> None:
        if not WINDOW_ID.fullmatch(handle):
            raise EngineError(f"{handle!r} is not a window id")
        if typing:
            self._hold_keys()
        if self.docked() == handle:
            if typing:
                self._leave_scrolling(self._docked_pane())
                self._must("select-pane", "-t", self._docked_pane())
            return
        self.undock()
        pane, holder = self._with_holder(handle, share)
        swapped = self.tmux("set", "-pF", "-t", pane, DOCKINGS, COUNTS_A_DOCKING, ";", "swap-pane", "-d", "-s", pane, "-t", holder, ";", "set", "-g", DOCKED, self._docking(handle, pane, holder))
        if swapped.returncode != 0:
            self.tmux("kill-pane", "-t", holder)
            raise EngineError(f"tmux swap-pane failed: {swapped.stderr.strip() or swapped.stdout.strip()}")
        self._must("select-window", "-t", self._cockpit())
        self._leave_scrolling(pane)
        if typing:
            self._must("select-pane", "-t", pane)

    def _with_holder(self, handle: Handle, share: int) -> tuple[str, str]:
        pane = self._must("display-message", "-p", "-t", handle, "#{pane_id}")
        if not PANE_ID.fullmatch(pane):
            raise EngineError(f"tmux gave no pane id: {pane}")
        holder = self._must("split-window", "-v", "-d", "-l", str(share) if share > 0 else DOCK_SHARE, "-P", "-F", "#{pane_id}", "-t", f"{self._cockpit()}.0", "--", *HOLDER)
        if not PANE_ID.fullmatch(holder):
            raise EngineError(f"tmux gave no pane id: {holder}")
        return pane, holder

    def _docking(self, handle: Handle, pane: str, holder: str) -> str:
        key = self._must("show-options", "-wqv", "-t", handle, KEY_OPTION)
        return f"{handle} {pane} {holder} {key if KEY.fullmatch(key) else '-'}"

    def place(self) -> Place:
        window, pane, cockpit, docked, above, guess = (self._must("display-message", "-p", "-t", f"={SESSION}:", f"#{{window_id}} #{{pane_id}} #{{@cockpit}} #{{s/ /,/:@docked}} #{{@above}} #{{{GUESS}}} .").split(" ") + [""] * 6)[:6]
        parts = docked.split(",")
        known = len(parts) == 4 and WINDOW_ID.fullmatch(parts[0]) is not None
        here = window == cockpit
        return Place(None if here else self._window_id(window), Handle(parts[0]) if known else None, WINDOW_ID.fullmatch(above) is not None, here and known and pane == parts[1], guess == "1")

    def stand_above(self, handle: Handle, share: int, coming: bool = True, guess: bool = False) -> bool:
        if not WINDOW_ID.fullmatch(handle):
            raise EngineError(f"{handle!r} is not a window id")
        cockpit = self._cockpit()
        kind = _kind(guess)
        here = f"#{{==:#{{window_id}},{handle if coming else cockpit}}}"
        if self.docked() == handle:
            pane = self._docked_pane()
            self._must("if-shell", "-F", "-t", f"={SESSION}:", here, f"{kind} ; set -g {ABOVE} {handle} ; select-pane -t {pane} ; select-window -t {cockpit}")
            return self._option(ABOVE) == handle
        self.undock()
        pane, holder = self._with_holder(handle, share)
        done = self.tmux("if-shell", "-F", "-t", f"={SESSION}:", here, f"swap-pane -d -s {pane} -t {holder} ; set -g {DOCKED} '{self._docking(handle, pane, holder)}' ; {kind} ; set -g {ABOVE} {handle} ; select-pane -t {pane} ; select-window -t {cockpit}")
        if done.returncode == 0 and self.docked() == handle:
            return True
        self.tmux("kill-pane", "-t", holder)
        return False

    def becomes(self, guess: bool) -> None:
        self._must("if-shell", "-F", f"#{{{ABOVE}}}", _kind(guess))

    def not_above(self) -> None:
        self._must(*self._no_question())

    def lower(self) -> None:
        parts = self._option(DOCKED).split()
        if len(parts) == 4:
            handle, pane, holder, _ = parts
            if not self._option(GUESS) and self.tmux("display-message", "-p", "-t", pane, "#{pane_dead}").stdout.strip() != "0":
                self._hold_keys()
            here = f"#{{&&:#{{==:#{{window_id}},{self._cockpit()}}},#{{==:#{{pane_id}},{holder}}}}}"
            self.tmux("swap-pane", "-d", "-s", holder, "-t", pane, ";", "set", "-gu", DOCKED, ";", *self._no_question(), ";", "if-shell", "-F", "-t", f"={SESSION}:", here, f"select-window -t {handle}", ";", "kill-pane", "-t", holder)
            if self.docked() is None:
                self._bury(pane)
        self.undock()

    def _no_question(self) -> tuple[str, ...]:
        return ("set", "-gu", ABOVE, ";", "set", "-gF", LET_GO, RELEASED_AFTER_A_TASK, ";", "set", "-gu", GUESS)

    def tell(self, words: str) -> None:
        plain = "".join(letter for letter in words if letter.isprintable() and letter != "#")
        self._must("set", "-gF", TOLD_COUNT, ONE_MORE, ";", "run-shell", "-b", "-d", str(TOLD_FOR), "-C", FORGETS, ";", "set", "-g", ANSWERED, plain)

    def fit(self, share: int) -> None:
        if pane := self._docked_pane():
            self._must("resize-pane", "-t", pane, "-y", str(share))

    def height(self) -> int:
        return int(self._must("display-message", "-p", "-t", f"={SESSION}:", "#{window_height}")) - bool(beside.name())

    def undock(self) -> None:
        parts = self._option(DOCKED).split()
        if len(parts) != 4:
            return
        if self._option(ABOVE):
            self._must(*self._no_question())
        _, pane, holder, key = parts
        self.tmux("swap-pane", "-d", "-s", holder, "-t", pane, ";", "set", "-gu", DOCKED, ";", "kill-pane", "-t", holder)
        if self._option(DOCKED) and self.tmux("display-message", "-p", "-t", pane, "#{pane_id}").returncode == 0:
            moved = self._window_id(self._must("break-pane", "-d", "-s", pane, "-P", "-F", "#{window_id}"))
            self._must("set", "-ag", "@panes", f" {pane}={moved}")
            if KEY.fullmatch(key):
                self._must("set", "-w", "-t", moved, KEY_OPTION, key)
        self._must("set", "-gu", DOCKED)
        self._bury(pane)

    def _bury(self, pane: str) -> None:
        dead = self.tmux("display-message", "-p", "-t", pane, PANE_FIELDS).stdout.strip().split("\t")
        if dead[:2] == ["1", "0"]:
            self.tmux("kill-pane", "-t", pane)

    def docked(self) -> Handle | None:
        parts = self._option(DOCKED).split()
        return Handle(parts[0]) if len(parts) == 4 and WINDOW_ID.fullmatch(parts[0]) else None

    def typing(self) -> bool:
        docked = self._docked_pane()
        return bool(docked) and docked == self._must("display-message", "-p", "-t", self._cockpit(), "#{pane_id}")

    def focus_cockpit(self) -> None:
        self._must("select-pane", "-t", f"{self._cockpit()}.0")

    def _docked_pane(self) -> str:
        parts = self._option(DOCKED).split()
        return parts[1] if len(parts) == 4 else ""

    def show_cockpit(self) -> None:
        self._must("select-window", "-t", self._cockpit())

    def mark_waiting(self, handle: Handle, waiting: bool) -> None:
        if waiting:
            self._must("set", "-w", "-t", handle, "window-status-style", WAITING_STYLE)
            self._must("set", "-w", "-t", handle, WAITS_HERE, "1")
        else:
            self._must("set", "-uw", "-t", handle, "window-status-style")
            self._must("set", "-uw", "-t", handle, WAITS_HERE)

    def note(self, handle: Handle, words: str) -> None:
        self._must("set", "-w", "-t", handle, "pane-border-format", " ".join(filter(None, (self.line, _literal(words)))))
        self._must("set", "-w", "-t", handle, "pane-border-status", "top")

    def rename(self, handle: Handle, name: str) -> None:
        self._must("rename-window", "-t", handle, "--", _one_word(_literal(printable(name) or NO_NAME)))

    def count_waiting(self, count: int) -> None:
        self._must("set", "-g", WAITS, str(count))

    def say(self, words: str) -> None:
        self._must("set", "-g", SAYS, "".join(letter for letter in words if letter.isprintable() and letter != "#"))

    def shown(self) -> Handle | None:
        window = self._window_id(self._must("display-message", "-p", "-t", f"={SESSION}:", "#{window_id}"))
        return None if window == self._cockpit() else window

    def windows(self) -> list[Window]:
        cockpit = self._option("@cockpit")
        return [window for window in self._rows() if window.handle != cockpit]

    def capture(self, handle: Handle, columns: int, rows: int) -> list[str]:
        if not WINDOW_ID.fullmatch(handle):
            raise EngineError(f"{handle!r} is not a window id")
        colour = cells.coloured()
        said = self.tmux("capture-pane", "-p", *(["-e"] if colour else []), "-t", handle)
        if said.returncode != 0:
            raise EngineError(f"tmux capture-pane failed: {said.stderr.strip()}")
        return cells.bottom(said.stdout.split("\n"), columns, rows, colour)

    def look(self, handle: Handle) -> tuple[str, list[str]]:
        pane = self._pane_of(handle)
        title, *lines = self._must("display-message", "-p", "-t", pane, "title #{pane_title}", ";", "capture-pane", "-p", "-t", pane).split("\n")
        return title.removeprefix("title").strip(), lines

    def _pane_of(self, handle: Handle) -> str:
        if not WINDOW_ID.fullmatch(handle):
            raise EngineError(f"{handle!r} is not a window id")
        parts = self._option(DOCKED).split()
        return parts[1] if len(parts) == 4 and parts[0] == handle else f"{handle}.0"

    def _rows(self) -> list[Window]:
        said = self.tmux("list-windows", "-t", f"={SESSION}", "-F", WINDOW_FIELDS, ";", "display-message", "-p", "-t", f"={SESSION}:", IN_COCKPIT, ";", "list-panes", "-s", "-t", f"={SESSION}", "-F", STATES)
        if said.returncode != 0:
            raise EngineError(f"tmux list-windows failed: {said.stderr.strip() or said.stdout.strip()}")
        lines = said.stdout.splitlines()
        rows = [ROW.fullmatch(line) for line in lines]
        found = [
            Window(Handle(row[1]), row[8], row[2] == "1", _number(row[3]), _number(row[4]), row[5], _number(row[6]) if row[2] == "0" else None, row[7] if SESSION_ID.fullmatch(row[7]) else "")
            for row in rows if row
        ]
        docked = _in_cockpit(lines)
        if not docked:
            return found
        states = {pane: values for pane, *values in (line.split("\t") for line in lines if line.startswith("%"))}
        dead, code, signal, pid = states.get(docked[1], ("1", "", "", ""))
        return [
            replace(window, ended=dead == "1", exit_code=_number(code), signal=_number(signal), pane_pid=_number(pid) if dead == "0" else None)
            if window.handle == docked[0] else window for window in found
        ]

    def events(self) -> Iterator[Ended]:
        panes = dict(pair.split("=", 1) for pair in self._option("@panes").split() if "=" in pair)
        ended = self._option("@ended").split()
        for token in ended[self._seen :]:
            pane, _, rest = token.partition(":")
            code, _, signal = rest.partition(":")
            if pane in panes:
                yield Ended(Handle(panes[pane]), _number(code), _number(signal))
        self._seen = len(ended)

    def panes(self) -> list[Pane]:
        first, *lines = self._must("display-message", "-p", "-t", f"={SESSION}:", IN_COCKPIT, ";", "list-panes", "-a", "-F", PANES).splitlines()
        docked = _in_cockpit([first])
        found = []
        for line in lines:
            pane, window, mark, dead, pid = line.split("\t")
            found.append(Pane(pane, Handle(docked[0]) if docked and pane == docked[1] else Handle(window), None if dead == "1" else _number(pid), mark))
        return found

    def screen(self, pane: str) -> str:
        return self._must("capture-pane", "-e", "-p", "-t", pane)

    def drawn(self, pane: str) -> tuple[str, int, int]:
        cursor, _, text = self._must("display-message", "-p", "-t", pane, "#{cursor_x} #{cursor_y}", ";", "capture-pane", "-e", "-p", "-t", pane).partition("\n")
        across, down = cursor.split()
        return text, int(across), int(down)

    def whole(self) -> tuple[int, int]:
        columns, rows = self._must("display-message", "-p", "-t", f"{self._cockpit()}.0", "#{window_width} #{window_height}").split()
        return int(columns), int(rows)

    def measured(self, pane: str) -> tuple[int, int]:
        columns, rows = self._must("display-message", "-p", "-t", pane, "#{pane_width} #{pane_height}").split()
        return int(columns), int(rows)

    def lock(self, pane: str, seconds: int) -> None:
        turn = secrets.token_hex(8)
        opens = f"if-shell -F -t {pane} '##{{==:##{{{LOCKS}}},{turn}}}' 'select-pane -e -t {pane}'"
        self._must("run-shell", "-b", "-d", str(seconds), "-C", opens, ";", "set", "-p", "-t", pane, LOCKS, turn, ";", "select-pane", "-d", "-t", pane)

    def unlock(self, pane: str) -> None:
        self._must("select-pane", "-e", "-t", pane, ";", "set", "-pu", "-t", pane, LOCKS, ";", "set", "-pu", "-t", pane, RESTARTS)

    def hold(self, pane: str, window: Handle, mark: str, key: str, argv: list[str]) -> None:
        if not KEY.fullmatch(mark) or not KEY.fullmatch(key):
            raise EngineError(f"{mark!r} or {key!r} is no window key")
        docked = self._option(DOCKED).split()
        again = [";", "set", "-g", DOCKED, " ".join([*docked[:3], key])] if len(docked) == 4 and docked[1] == pane else []
        self._must("set", "-p", "-t", pane, RESTARTS, mark, ";", "set", "-w", "-t", window, KEY_OPTION, key, *again, ";", "respawn-pane", "-k", "-t", pane, "--", *map(_one_word, _launched(argv, None)), ";", "select-pane", "-e", "-t", pane)

    def give_back(self, pane: str, mark: str, argv: list[str], place: Path) -> bool:
        if not any(each.id == pane and each.mark == mark for each in self.panes()):
            return False
        self._must("respawn-pane", "-k", "-t", pane, "--", *map(_one_word, _launched(argv, place)), ";", "set", "-pu", "-t", pane, RESTARTS)
        return True

    def interrupt(self, pane: str) -> None:
        self._must("copy-mode", "-q", "-t", pane, ";", "send-keys", "-t", pane, "C-c")

    def type_command(self, pane: str, words: list[str]) -> None:
        self._must("send-keys", "-l", "-t", pane, "--", _one_word(shlex.join(words)), ";", "send-keys", "-t", pane, "Enter")

    def type_text(self, pane: str, opened: str, across: int, down: int, text: str) -> bool:
        if not text.isprintable():
            raise EngineError("this text holds a sign that acts as a key")
        named = f"steer-{secrets.token_hex(8)}"
        self._must("set-buffer", "-b", named, "--", _one_word(text))
        try:
            return self._if_unseen(pane, opened, f"paste-buffer -d -r -b {named} -t {pane}", _stands(across, down))
        finally:
            self.tmux("delete-buffer", "-b", named)

    def press_enter(self, pane: str, opened: str, across: int, down: int, seen: str = "") -> bool:
        there = _stands(across, down)
        return self._if_unseen(pane, opened, f"send-keys -t {pane} Enter", f"#{{&&:{there},{_shows(seen)}}}" if seen else there)

    def type_at(self, pane: str, text: str, across: int, down: int, seen: str = "") -> bool:
        if not text.isprintable():
            raise EngineError("this text holds a sign that acts as a key")
        named = f"steer-{secrets.token_hex(8)}"
        self._must("set-buffer", "-b", named, "--", _one_word(text))
        return self._if_still(pane, across, down, seen, f"paste-buffer -d -r -b {named} -t {pane}", f"delete-buffer -b {named}")

    def _if_still(self, pane: str, across: int, down: int, seen: str, act: str, left: str = "") -> bool:
        if not PANE_ID.fullmatch(pane):
            raise EngineError(f"{pane!r} is not a pane id")
        there = _shows(seen) if seen else "1"
        still = f"#{{&&:#{{==:{STANDS},{pane} 0 {int(across)} {int(down)}}},{there}}}"
        answer = self._must("if-shell", "-F", "-t", pane, still, f"{act} ; display-message -p did", f"{left} ; display-message -p left" if left else "display-message -p left")
        if answer not in ("did", "left"):
            raise NotJudged
        return answer == "did"

    def _own_folder(self) -> None:
        for place in beside.steps(self.folder.parent):
            _private(place)
        _private(self.folder)
        if len(os.fsencode(self.socket)) > LONGEST_SOCKET:
            raise EngineError(f"the engine socket path is longer than {LONGEST_SOCKET} bytes: {self.socket}")

    def _prepare(self) -> None:
        self._own_folder()
        self._write(self.config, CONFIG)

    def _sign(self, version: str) -> None:
        pid = self._must("display-message", "-p", "-t", f"{self._cockpit()}.0", "#{pane_pid}")
        self._must("set", "-g", RUNS, f"{pid} {version}")

    def _revive(self, cockpit: list[str]) -> tuple[Handle, bool]:
        dead: dict[str, bool] = {}
        named: list[str] = []
        hosted = {pair.partition("=")[2] for pair in self._option("@panes").split()}
        for row in self._rows():
            dead[row.handle] = row.ended
            if row.name == COCKPIT and row.handle not in hosted:
                named.append(row.handle)
        marked = self._option("@cockpit")
        window = marked if marked in dead else next(iter(named), "")
        if not window:
            window = self._window_id(self._must("new-window", "-d", "-b", "-P", "-F", "#{window_id}", "-t", f"={SESSION}:^", "-n", COCKPIT, "--", *_moved_to(Path.cwd()), *cockpit))
            self._must("select-window", "-t", window)
            return window, True
        if dead[window]:
            self._must("set", "-g", "@cockpit", window)
            signed, trace, private = self.crash()
            if trace or private:
                raise Crashed(signed, trace, private)
            self._must("respawn-pane", "-k", "-t", f"{window}.0", "--", *_moved_to(Path.cwd()), *cockpit, ";", "clear-history", "-t", window, ";", "set", "-gu", SHOWS)
            self._must("select-window", "-t", window)
        return self._window_id(window), dead[window]

    def _toggle(self, cockpit: Handle) -> None:
        tabs, bound = self.folder / "tabs.conf", keys.now()
        self._write(tabs, _named(TABS, bound) + BAR + (LINE.format(line=self.line) if self.line else "") + HELD_KEYS + _tab_keys(bound) + "".join(KEY_TABLES.format(table=table, stay=stay, gone=GONE, own=OWN, fills=FILLS, nothing=NOTHING_EARLIER) for table, stay in TABLES.items()) + "".join(SCROLL_KEYS.format(table=table, stay=stay, passes=PASSES, wheel=WHEEL) for table, stay in TABLES.items() if table != "-T opened") + COPY_KEYS.replace("COPIED", COPIED))
        self._must("source-file", str(tabs))
        place = self.folder / "toggle.conf"
        self._write(place, MARKED.format(cockpit=cockpit, session=SESSION) + _view_keys(bound, cockpit, self._option(KEPT_KEYS).split()) + "".join(ALT_NUMBER.format(table=table, number=number, takes={0: TAKES_ALL, NOT_ASKED: TAKES_A_GUESS}.get(number, TAKES_A_NUMBER), cockpit=cockpit, sent=alt(number).encode().hex(" "), stay=stay, other=PASSED[table], is_held=IS_HELD, pressed=PRESSED, waits=WAITS_FOR_THE_RELEASE) for table, stay in TABLES.items() for number in range(NOT_ASKED + 1)) + CLICKS)
        self._must("source-file", str(place))

    def _cockpit(self) -> Handle:
        return self._window_id(self._option("@cockpit"))

    def _option(self, name: str) -> str:
        return self._must("show-options", "-gqv", name)

    def _window_id(self, text: str) -> Handle:
        if not WINDOW_ID.fullmatch(text):
            raise EngineError(f"tmux gave no window id: {text}")
        return Handle(text)

    def _must(self, *args: str) -> str:
        said = self.tmux(*args)
        if said.returncode != 0:
            raise EngineError(f"tmux {args[0]} failed: {said.stderr.strip() or said.stdout.strip()}")
        return said.stdout.strip()

    def _write(self, place: Path, text: str) -> None:
        handle, name = tempfile.mkstemp(dir=self.folder, prefix=f".{place.name}-", suffix=".part")
        try:
            with os.fdopen(handle, "w") as part:
                part.write(text)
            os.replace(name, place)
        finally:
            Path(name).unlink(missing_ok=True)
