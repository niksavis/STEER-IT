import contextlib
import fcntl
import json
import os
import re
import shlex
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TextIO

from steer_it import background_list, caller, claude, cockpit_log, codex, copilot, copilot_list, engine, half_way, herdr, json_answer, lifecycle, resolver, restart, rests, role, role_choice, role_holder, room, seen, start_values, still_runs, tracker, up_tab, wall
from steer_it.session import FULL_ACCESS, LOOK, NAMES, OnlyPerson, SourceError, WrongUse, check_state_folder, private, prompt_text, state_folder

DRIVERS = {"claude": claude, "codex": codex, "copilot": copilot}
SANDBOXES = ("read-only", "workspace-write")
NEED_WINDOW = ("codex", "copilot")
WINDOW_CLOSES_WITHIN = 5
FULL_ACCESS_SAID = "{tool} gets full access: it runs every tool and command without asking you."
SAVE_FOR_A_PERSON = "only a person saves the choices for a role. Start the session without --save, or ask the person to run the command"
SAVE_NEEDS_A_ROLE = "--save is for --role orchestrator and --role overseer"
FULL_ACCESS_FOR_A_PERSON = "only a person gives full access. An agent session cannot. Start the session without --full-access, or ask the person to start it"
OPENS = "opens in a tab of STEER-IT."
HAS_A_TAB = "has a tab of STEER-IT already."
FIRST_MESSAGES = "first-messages"
FIRST_MESSAGE_KEPT = 3600
NEEDS_A_TAB = "{tool} did not start: a session that an agent starts opens in a tab of STEER-IT. {why}"
OPENS_THE_COCKPIT = "CLAUDECODE"
NO_STEER_IT = "STEER-IT does not run with its tabs."
OPEN_STEER_IT = "The Orchestrator can open it with: steer cockpit open. Then run the same command again."
HERE_FOR_A_PERSON = "--here is for a person. While STEER-IT runs with its tabs, a session that an agent starts opens there. Run the same command without --here"
WHERE, IN_A_TAB = "where", "steer-it-tab"
ASK_THE_PERSON = "Ask the person to run in a terminal: {command}"
TAKEN = "Nothing was started. Give the new session another name"
LOOK_FIRST = "Look first if STEER-IT shows a new tab for it. Only when it does not, go on."
HERE_INSTEAD = "To open it in this window, run the same command again with --here"
CODEX_DROPS = "Codex drops the first message if you go back at its question about folder trust."
A_PERSON, REASON = "a person", 200
TRACKER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def start(
    name: str | None, tool: str | None, sandbox: str | None, here: bool = False, ends_worktree: bool = False, effort: str | None = None, save: bool = False,
    unsaved: bool = False, tabs: up_tab.Tabs | None = None, needs_herdr: bool = False, **task: str | None,
) -> int:
    hosted, in_cockpit = engine.leave_hosted(), engine.leave_cockpit()
    kept = began = None
    try:
        check_state_folder()
        if save:
            given, tool = None, tool or role_choice.TOOLS[0]
            began = _to_save(tool, {**task, "effort": effort})
        elif unsaved:
            given, tool = None, tool or role_choice.TOOLS[0]
        else:
            given, asked = tool, task.get("prompt")
            tool, task = filled(given, {**task, "effort": effort})
            effort = task.pop("effort")
            kept = None if task.get("prompt") == asked else task.get("prompt")
        if effort is not None:
            if tool == "claude" and effort not in claude.EFFORTS:
                raise json_answer.WrongUse(f"Invalid --effort for claude. Choose from {', '.join(claude.EFFORTS)}.")
            task["effort"] = effort
        _full_access(tool, sandbox)
        _check_tracker_session()
        resolver.workspace(Path.cwd())
        folder = _ending_worktree(tool) if ends_worktree else None
        if task.get("role"):
            role.check(tool, str(task["role"]), name, task.get("agent"), in_cockpit=in_cockpit)
        elif task.get("agent"):
            role.check_agent(str(task["agent"]), in_cockpit=in_cockpit)
        by_agent = tabs is None and not hosted and not needs_herdr and _by_an_agent()
        own_tabs = _tabs_for_an_agent(name, tool, sandbox, task, folder, here, unsaved) if by_agent else None
        if tabs is None and own_tabs is None and (hosted or (tool in NEED_WINDOW and (here or not herdr.inside()))):
            json_answer.opens_here()
    except SourceError as error:
        _end_kept(kept)
        return json_answer.tell(error)
    try:
        if tabs is not None:
            return _refusable(_start_in_own_tab, tabs, str(name), tool, sandbox, task)
        if own_tabs is not None:
            return _refusable(_start_for_an_agent, own_tabs, name, tool, sandbox, task, folder, in_cockpit=in_cockpit, unsaved=unsaved)
        if herdr.inside() and not here and not hosted:
            if needs_herdr:
                return _refusable(_start_in_tab, name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)
            return _refusable(_start_in_herdr, name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)
        own = None if given is None and tool == "codex" else name
        return _refusable(_start_hosted if hosted else _start, own, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)
    finally:
        _end_kept(kept)


def filled(tool: str | None, given: dict[str, str | None]) -> tuple[str, dict[str, str | None]]:
    chosen, task, message = role_choice.fill(tool, given)
    if message:
        task = {**task, "prompt": _keep(message)}
    if used := [*(["tool"] if tool is None and chosen != role_choice.TOOLS[0] else []), *(option for option in task if task[option] and not given.get(option))]:
        print(f"steer: from your saved choices for the role {given['role']}: {', '.join('first message' if one == 'prompt' else one for one in used)}", file=sys.stderr)
    return chosen, task


def _to_save(tool: str, given: dict[str, str | None]) -> Callable[[], None]:
    if str(given.get("role") or "").casefold() not in role_choice.KINDS:
        raise WrongUse(SAVE_NEEDS_A_ROLE)
    if any(variable in os.environ for variable in tracker.AGENTS):
        raise OnlyPerson(SAVE_FOR_A_PERSON)
    message = prompt_text(str(given["prompt"])) if given.get("prompt") else ""
    chosen = {"tool": tool, "message": message, **{option: given.get(option) or "" for option in role_choice.OF_THE_TOOL}}
    kind = str(given["role"])
    role_choice.checked(kind, chosen)

    def began() -> None:
        try:
            role_choice.save(kind, chosen)
            print(f"Saved for the next start of the role {kind}.", flush=True)
        except SourceError as error:
            print(f"steer: {error}", file=sys.stderr, flush=True)

    return began


def _nothing() -> None:
    pass


def _full_access(tool: str, sandbox: str | None) -> None:
    if sandbox != FULL_ACCESS:
        return
    if tool == "claude":
        raise WrongUse("--full-access is for Codex and Copilot. Claude Code uses its own permission settings.")
    if any(variable in os.environ for variable in tracker.AGENTS):
        raise OnlyPerson(FULL_ACCESS_FOR_A_PERSON)
    print(f"steer: {FULL_ACCESS_SAID.format(tool=tool)}", file=sys.stderr)


def _check_tracker_session() -> None:
    value = os.environ.get(claude.TRACKER_SESSION)
    if value is not None and not TRACKER_NAME.fullmatch(value):
        raise SourceError(
            f"{claude.TRACKER_SESSION} must be 1 to 128 letters, digits, dots, underscores or hyphens, "
            f"starting with a letter or digit. Run: {claude.TRACKER_SESSION}=NAME steer start NAME",
            next_step=f"{claude.TRACKER_SESSION}=NAME steer start NAME",
        )


def _ending_worktree(tool: str) -> str:
    if tool not in ("claude", "codex"):
        raise WrongUse("--ends-worktree is for Claude Code and Codex. Start Copilot without it.")
    return str(lifecycle.linked_worktree(os.getcwd()))


def attach(name: str, tool: str, sandbox: str | None) -> int:
    return _refusable(_attach, name, tool, sandbox)


def _attach(name: str, tool: str, sandbox: str | None) -> None:
    if tool != "claude":
        check_state_folder()
    _full_access(tool, sandbox)
    json_answer.opens_here(f"steer cockpit open {shlex.quote(name)}" if tool == "claude" else "")
    attach = _action(tool, "attach")
    if tool == "codex" and (first := role.first_start(name)):
        with _event_log() as log:
            _write(log, "start", tool, first["id"], first["role"], folder=first["folder"])
    attach(name, sandbox, **({"opens": copilot_list.again(name)} if tool == "copilot" else {}))


def stop(name: str, tool: str, reason: str | None = None, tab: int | None = None) -> int:
    reap()
    return _refusable(_stop, name, tool, reason, tab)


def reap() -> None:
    _end_old_messages()
    with contextlib.suppress(SourceError, OSError):
        copilot_list.close_ended()
    try:
        with lifecycle.book() as book, still_runs.by_conversation() as now:
            for record in book.reap(lifecycle.UNDO, now=now):
                left = "; ".join(record["left"])
                if record["state"] == "unreadable":
                    print(f"steer: skipped {record['session']}: {left}", file=sys.stderr)
                    continue
                print(f"steer: ended {record['session']}, whose process no longer runs." + (f" Left: {left}" if left else ""))
    except (SourceError, OSError) as error:
        print(f"steer: could not end the sessions of stopped parents: {error}", file=sys.stderr)


def open_again(name: str, tool: str, sandbox: str | None = None, tabs: up_tab.Tabs | None = None) -> int:
    return _refusable(_tab_for, name, tool, sandbox, tabs)


def show(name: str, tool: str, tabs: up_tab.Tabs | None = None) -> int:
    if tabs is not None:
        return _refusable(_show_in_own_tab, tabs, name)
    return _refusable(lambda: None if not herdr.inside() or herdr.find(name, tool, {}) else _tab_for(name, tool))


def _show_in_own_tab(tabs: up_tab.Tabs, name: str) -> None:
    if tabs.show(name):
        print(f"{name} {OPENS}")


def _tab_for(name: str, tool: str, sandbox: str | None = None, tabs: up_tab.Tabs | None = None) -> None:
    _full_access(tool, sandbox)
    if tool != "claude":
        wall.refuse_linked_start()
    argv = [_program(), "attach", name, "--tool", tool, *_access_options(sandbox)]
    if tabs is None:
        herdr.open_tab(name, tool, *argv)
    elif tabs.attach(name, tool, argv):
        print(f"{name} {OPENS}")


def _access_options(sandbox: str | None) -> list[str]:
    return ["--full-access"] if sandbox == FULL_ACCESS else [f"--sandbox={sandbox}"] if sandbox else []


def _program() -> str:
    return os.path.abspath(sys.argv[0]) if os.path.basename(sys.argv[0]) in NAMES else "steer-it"


def _refusable(action, *arguments, **named) -> int:
    try:
        action(*arguments, **named)
    except SourceError as error:
        return json_answer.tell(error)
    return 0


def _start(
    name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None,
    *, in_cockpit: bool = False, began: Callable[[], None] | None = None,
) -> None:
    with role.one_start(task.get("role"), in_cockpit, task.get("agent")):
        _start_one(name, tool, sandbox, task, folder, began=began or _nothing)


def _start_one(name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None, *, began: Callable[[], None]) -> None:
    begin = _action(tool, "start")
    given = task.get("role")
    kind = given or task.get("agent")
    task, reached = role.task(tool, task), tool == "claude" and bool(name) and str(kind or "").casefold() in (role.ORCHESTRATOR, role.WORKER)
    if tool == "claude":
        task = role.takes_messages(task) if reached else role.hears_answers(task)
    prompt = task.get("prompt")
    if tool == "claude" and name:
        _clear(tool, name)
    if tool == "codex":
        _start_codex(begin, name, sandbox, task, folder, kind, began)
        return
    conversation = ""
    with _event_log() as log:

        def started(session: str) -> tuple[str, int] | None:
            nonlocal conversation
            conversation = session
            json_answer.found(name, session)
            listed = copilot_list.begin(name, session) if tool == "copilot" and name else None
            _write(log, "start", tool, session, kind, name)
            if tool == "claude":
                role_holder.begins(kind, session)
            if reached and name:
                background_list.begin(name, session)
            if tool == "claude" and name:
                start_values.started(name, session, given, task)
            _end_kept(prompt)
            began()
            return listed

        begin(name, sandbox, started, **task)
    if tool == "claude" and name:
        _book(tool, name, folder, conversation)


def _start_codex(
    begin, name: str | None, sandbox: str | None, task: dict[str, str | None], folder: str | None, kind: str | None, began: Callable[[], None]
) -> None:
    session = lifecycle.key("codex", f"p{os.getpid()}")

    def started(thread: str) -> None:
        with _event_log() as log:
            _write(log, "start", "codex", thread, kind)
        _book_codex(session, folder)
        _end_kept(task.get("prompt"))
        began()

    try:
        begin(name, sandbox, started, **task)
    except SourceError:
        _drop(session)
        raise


def _book_codex(session: str, folder: str | None) -> None:
    try:
        with lifecycle.book() as book:
            old = book.read(session)
            if old and old["state"] != "ended":
                book.end(session, {**lifecycle.UNDO, "worktree": lambda target: None})
            book.create(session, pid=os.getpid())
            book.start(session, [("worktree", folder, lambda: None)] if folder else [], {})
    except (SourceError, OSError) as error:
        print(f"steer: Codex starts, but STEER-IT keeps no record of it: {error}", file=sys.stderr)


def _drop(session: str) -> None:
    try:
        with lifecycle.book() as book:
            if (record := book.read(session)) and record["state"] != "ended":
                book.end(session, {**lifecycle.UNDO, "worktree": lambda target: None})
    except (SourceError, OSError) as error:
        print(f"steer: Codex did not start, and its record was not ended: {error}", file=sys.stderr)


def _clear(tool: str, name: str) -> None:
    session = lifecycle.key(tool, name)
    with lifecycle.book() as book:
        record = book.read(session)
        if record is None or record["state"] == "ended":
            return
        if claude.pid(name) is not None:
            raise SourceError(f"{name} is {record['state']}. Stop it first: {lifecycle.stop_command(session)}", next_step=LOOK)
        here = _worktree_here() if any(effect["kind"] == "worktree" for effect in record["effects"]) else None
        stays = ""
        with still_runs.by_conversation() as now:
            try:
                if runs := now(record):
                    raise SourceError(f"{name} is {record['state']}, and its conversation runs in process {runs['pid']}. End it first: claude agents", next_step=LOOK)
            except still_runs.Unsure as error:
                stays = f" {error}"
            kept = {**lifecycle.UNDO, "worktree": lambda target: None if target == here or stays else lifecycle.end_worktree(target)}
            ended = book.end(session, kept)
    print(f"steer: ended {'the record of ' if stays else ''}{session}, whose process no longer runs.{stays}" + (f" Left: {'; '.join(ended['left'])}" if ended["left"] else ""))


def _worktree_here() -> str | None:
    try:
        return str(lifecycle.linked_worktree(os.getcwd()))
    except lifecycle.GitNotStarted:
        raise
    except SourceError:
        return None


def _book(tool: str, name: str, folder: str | None, conversation: str = "") -> None:
    try:
        session = lifecycle.key(tool, name)
        pid = claude.pid(name)
        if pid is None:
            raise SourceError(f"claude agents lists no single session named {name}, so its process is unknown")
        with lifecycle.book() as book:
            book.create(session, pid=pid, conversation=conversation)
            book.start(session, [("worktree", folder, lambda: None)] if folder else [], {})
    except (SourceError, OSError) as error:
        print(f"steer: {name} runs, but STEER-IT keeps no record of it: {error}", file=sys.stderr)


def _start_hosted(
    name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None,
    *, in_cockpit: bool = False, began: Callable[[], None] | None = None,
) -> None:
    _start(name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)
    if tool not in NEED_WINDOW:
        sys.stdout.flush()
        _action(tool, "attach")(str(name), sandbox)


def _start_in_herdr(
    name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None,
    *, in_cockpit: bool = False, began: Callable[[], None] | None = None,
) -> None:
    try:
        _start_in_tab(name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began, instead=HERE_INSTEAD)
    except herdr.Closed:
        json_answer.opens_here()
        _start(None if tool == "codex" else name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)


def _start_in_tab(
    name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None,
    *, in_cockpit: bool = False, began: Callable[[], None] | None = None, instead: str = "",
) -> None:
    if tool not in NEED_WINDOW:
        _start(name, tool, sandbox, task, folder, in_cockpit=in_cockpit, began=began)
        try:
            herdr.open_tab(str(name), tool, _program(), "attach", str(name))
        except herdr.Closed:
            return
        except SourceError as error:
            print(f"steer: {name} runs, but its Herdr tab did not open: {str(error).rstrip('.')}. Open it: steer attach {shlex.quote(str(name))}", file=sys.stderr)
        return
    given, argv = _for_a_tab(name, tool, sandbox, task, "--here")
    argv += [*(["--ends-worktree"] if folder else []), *(["--save"] if began else _unsaved(given))]
    mark = ["env", f"{engine.FROM_COCKPIT}=1"] if in_cockpit else []
    try:
        herdr.open_tab(name or tool, tool, *mark, *argv)
    except BaseException as error:
        _end_kept(given.get("prompt"))
        if instead and isinstance(error, SourceError) and not isinstance(error, herdr.Closed):
            raise SourceError(f"{str(error).rstrip('.')}. {instead}") from None
        raise
    json_answer.found(name, None)
    print(" ".join([f"{name or tool} opens in a new Herdr tab.", *(["It saves the choices when the session begins."] if began else []), *_hints(tool, given)]))


def _by_an_agent() -> bool:
    given = [variable for variable in tracker.AGENTS if variable in os.environ]
    return bool(given) and (given != [OPENS_THE_COCKPIT] or not _typed_by_a_person())


def _typed_by_a_person() -> bool:
    return sys.stdin is not None and sys.stdin.isatty() and not any(map(seen.vendor, lifecycle.ancestors(os.getpid())))


def _tabs_for_an_agent(
    name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None, here: bool, unsaved: bool,
) -> up_tab.Tabs | None:
    tabs, why = up_tab.of_steer_it(without_herdr=True, others_say=up_tab.OTHERS_OF_AN_AGENT)
    if tabs is not None and here:
        raise WrongUse(HERE_FOR_A_PERSON)
    if tabs is None and tool in NEED_WINDOW:
        ask = _ask_the_person(name, tool, sandbox, task, folder, unsaved)
        raise SourceError(f"{NEEDS_A_TAB.format(tool=tool, why=why or f'{NO_STEER_IT} {OPEN_STEER_IT}')} {ask}", next_step=OnlyPerson.next_step if why else "steer cockpit open")
    return tabs


def _start_for_an_agent(
    tabs: up_tab.Tabs, name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None,
    *, in_cockpit: bool = False, unsaved: bool = False,
) -> None:
    if tool in NEED_WINDOW:
        opened = _start_in_own_tab(tabs, name or "", tool, sandbox, task, folder, instead=_ask_the_person(name, tool, sandbox, task, folder, unsaved))
        json_answer.found(opened, None)
        json_answer.also(WHERE, IN_A_TAB)
        return
    _start(name, tool, sandbox, task, folder, in_cockpit=in_cockpit)
    try:
        opened = tabs.show(str(name), began=True)
        if not opened and claude.in_background(str(name)) is None:
            raise SourceError("claude agents does not list it as one background session")
    except SourceError as error:
        print(f"steer: {name} runs, but its tab of STEER-IT did not open: {str(error).rstrip('.')}. Open it: steer attach {shlex.quote(str(name))}", file=sys.stderr)
        return
    json_answer.also(WHERE, IN_A_TAB)
    print(f"{name} {OPENS if opened else HAS_A_TAB}")


def _ask_the_person(name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None, unsaved: bool) -> str:
    given = {option: value for option, value in task.items() if value}
    if "prompt" in given:
        given["prompt"] = os.path.abspath(given["prompt"])
        if os.path.dirname(given["prompt"]) == os.path.abspath(state_folder() / FIRST_MESSAGES):
            del given["prompt"]
    argv = _start_words("steer", name, tool, given, sandbox)
    return ASK_THE_PERSON.format(command=f"cd {shlex.quote(os.getcwd())} && {shlex.join([*argv, *(['--ends-worktree'] if folder else []), *(['--unsaved'] if unsaved else [])])}")


def _start_in_own_tab(
    tabs: up_tab.Tabs, name: str, tool: str, sandbox: str | None, task: dict[str, str | None], folder: str | None = None, *, instead: str = "",
) -> str:
    given, argv = _for_a_tab(name or tool, tool, sandbox, task)
    opened = ""
    try:
        opened = tabs.start(name, tool, [*argv, *(["--ends-worktree"] if folder else []), *_unsaved(given)], approves=tool == "codex" and sandbox != FULL_ACCESS, by_hand=bool(instead))
    except SourceError as error:
        if instead:
            raise SourceError(f"{str(error).rstrip('.')}. {LOOK_FIRST} {instead}") from None
        raise
    finally:
        if not opened:
            _end_kept(given.get("prompt"))
    if instead and not opened:
        raise SourceError(f"{name} {HAS_A_TAB} {TAKEN}")
    print(" ".join([f"{opened} {OPENS}", *_hints(tool, given)]) if opened else f"{name} {HAS_A_TAB}")
    return opened


def _for_a_tab(name: str | None, tool: str, sandbox: str | None, task: dict[str, str | None], *where: str) -> tuple[dict[str, str | None], list[str]]:
    if tool in NEED_WINDOW:
        DRIVERS[tool].check(name, sandbox, **{option: value for option, value in task.items() if option != "role"})
    if tool == "copilot" and name:
        copilot_list.check(name)
    given = dict(task)
    if given.get("prompt"):
        given["prompt"] = _keep_for_the_tab(str(given["prompt"]))
    return given, _start_words(_program(), name, tool, given, sandbox, *where)


def _start_words(program: str, name: str | None, tool: str, given: dict[str, str | None], sandbox: str | None, *where: str) -> list[str]:
    options = [f"--{option}={value}" for option, value in given.items() if value]
    named = [name] if name and tool != "codex" else []
    return [program, "start", *named, "--tool", tool, *where, *options, *_access_options(sandbox)]


def _unsaved(given: dict[str, str | None]) -> list[str]:
    return ["--unsaved"] if str(given.get("role")).casefold() in role_choice.KINDS else []


def _hints(tool: str, given: dict[str, str | None]) -> list[str]:
    if tool == "codex" and given.get("prompt"):
        return [CODEX_DROPS]
    return [copilot.DEFAULT_MODEL] if tool == "copilot" and not given.get("model") else []


def _keep_for_the_tab(prompt: str) -> str:
    return _keep(prompt_text(prompt))


def _keep(text: str) -> str:
    folder = state_folder() / FIRST_MESSAGES
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _end_old_messages()
        handle, path = tempfile.mkstemp(dir=folder, suffix=".txt")
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as kept:
            kept.write(text)
    except OSError as error:
        raise SourceError(f"cannot keep the first message for the start: {error.strerror}.") from None
    return os.path.abspath(path)


def _end_old_messages() -> None:
    for old in (state_folder() / FIRST_MESSAGES).glob("*.txt"):
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > FIRST_MESSAGE_KEPT:
                old.unlink()


def _end_kept(prompt: str | None) -> None:
    if prompt and Path(prompt).resolve().parent == (state_folder() / FIRST_MESSAGES).resolve():
        with contextlib.suppress(OSError):
            Path(prompt).unlink()


def _close_at_rest(name: str, tool: str, who: caller.Caller, why: str, tab: int | None) -> None:
    try:
        hosting = rests.tabs()
        one = rests.find(hosting, name, tool, tab)
    except rests.Stays as error:
        restart.may_close(name, tool, who, *error.by)
        raise _stays(name, tool, error) from None
    restart.may_close(name, tool, who, one.window.by)
    place = one.folder
    restart.may_end(name, tool, place)
    if not why:
        raise SourceError(f"{name} did not stop: an agent says why it closes a session. Run: steer stop {name} --tool {tool} --reason TEXT", next_step=f"steer stop {name} --tool {tool} --reason TEXT")
    own, by = role_holder.named(who.process, claude._entries())
    chosen = _codex_record(one.pid) if tool == "codex" else None
    home = rests.main_folder(place)
    runs = (lifecycle.would_end(chosen) if chosen else []) if tool == "codex" else lifecycle.stop_would_end(tool, name, one.session.id)
    if runs:
        raise _stays(name, tool, rests.Stays(f"it would end {', '.join(runs)}"))
    holder = room.before_a_stop()
    try:
        left = rests.close(hosting, one, lambda: restart.may_close(name, tool, who, one.window.by))
    except rests.Stays as error:
        raise _stays(name, tool, error) from None
    with _event_log() as log:
        _write(log, "stop", tool, one.session.id, said={"by": seen.clean(own or by, 64), "by_session": by, "reason": why, "name": name})
    _show_why(who, f"{tool} {one.window.handle.removeprefix('@')}", why)
    room.stopped(holder, name, one.session.id, tool)
    if tool == "codex":
        _end_codex_record(chosen)
    else:
        _end_record(tool, name, one.session.id)
    print(f"Closed {name}. {rests.way_back(one, place if place.is_dir() else home)}.")
    if left:
        print(f"{left}.")
    _tell_kept(tool, one.session.id, place, why)


def _show_why(who: caller.Caller, name: str, why: str) -> None:
    leads = who.process is not None and role_holder.leads(who.process, claude._entries())
    with contextlib.suppress(OSError):
        cockpit_log.keep({"action": "close", "who": cockpit_log.LEAD if leads else cockpit_log.AGENT, "name": name, "reason": why})


def _tell_kept(tool: str, conversation: str, place: Path, why: str) -> None:
    if changed := restart.uncommitted(place):
        print(f"{changed}.")
    taken, stay = rests.take_back(tool, conversation, why)
    if taken:
        print(f"{taken} {'question' if taken == 1 else 'questions'} to the person that had no answer {'is' if taken == 1 else 'are'} taken back.")
    if stay:
        print(f"{stay} {'question' if stay == 1 else 'questions'} to the person could not be taken back and {'stays' if stay == 1 else 'stay'} open.")


def _stays(name: str, tool: str, why: Exception) -> OnlyPerson:
    return OnlyPerson(f"{name} did not stop: {why}. A person can decide it in a terminal: steer stop {name} --tool {tool}")


def _stop(name: str, tool: str, reason: str | None = None, tab: int | None = None) -> None:
    end = _action(tool, "stop")
    who, why = caller.find(), seen.clean(reason or "", REASON)
    if tab is not None and tool not in rests.READERS:
        raise WrongUse("--tab is for a session of Codex or Copilot")
    if not who.person and tool in rests.READERS:
        _close_at_rest(name, tool, who, why, tab)
        return
    if tab is not None:
        try:
            name = rests.find(rests.tabs(), name, tool, tab).session.id
        except rests.Stays as error:
            raise SourceError(f"{name} did not stop: {error}") from None
    by, kept = ({"by": A_PERSON}, None) if who.person else _agent(name, tool, who, why)
    said = {**by, **({"reason": why} if why else {}), "name": name}
    tab, session = herdr.find(name, tool, codex.tabs() if tool == "codex" else {}) or (None, "")
    chosen = _codex_record(codex.process(session or name)) if tool == "codex" else None
    if tool == "codex" and tab:
        herdr.close(tab)
        tab, name = None, session or name
        end = _patient(end) if not session or codex.saved(session) else _ended
    holder = room.before_a_stop()
    with _event_log() as log:
        ended = end(name)
        _write(log, "stop", tool, ended, said=said)
    room.stopped(holder, name, ended, tool)
    if kept:
        _show_why(who, name, why)
        _tell_kept(tool, *kept, why)
    if tool == "claude":
        half_way.forget(ended)
        background_list.end(name)
    if tab:
        herdr.close(tab)
    if tool == "codex":
        _end_codex_record(chosen)
        return
    _end_record(tool, name, ended)


def _agent(name: str, tool: str, who: caller.Caller, why: str) -> tuple[dict[str, str], tuple[str, Path]]:
    kept = restart.may_stop(name, tool, who)
    if not why:
        raise SourceError(f"{name} did not stop: an agent says why it closes a session. Run: steer stop {name} --reason TEXT", next_step=f"steer stop {name} --reason TEXT")
    own, session = role_holder.named(who.process, claude._entries())
    return {"by": seen.clean(own or session, 64), "by_session": session}, kept


def _codex_record(process: int | None) -> str | None:
    if process is None:
        return None
    try:
        return lifecycle.of_codex(process)
    except (SourceError, OSError) as error:
        print(f"steer: the record of this Codex session could not be read: {error}", file=sys.stderr)
        return None


def _end_codex_record(session: str | None) -> None:
    if session is None:
        return
    try:
        with lifecycle.book() as book:
            ended = book.end(session, lifecycle.UNDO)
            if ended["left"]:
                print(f"steer: {session} left: {'; '.join(ended['left'])}", file=sys.stderr)
    except (SourceError, OSError) as error:
        print(f"steer: Codex stopped, but its record was not ended: {error}", file=sys.stderr)


def _end_record(tool: str, name: str, conversation: str) -> None:
    session = name
    try:
        with lifecycle.book() as book:
            try:
                session = book.booked(tool, name, conversation)
            except SourceError:
                return
            if (known := book.read(session)) and known["state"] != "ended":
                if tool == "claude":
                    still_runs.check_stopped(known, conversation)
                record = book.end(session, lifecycle.UNDO)
                if record["left"]:
                    print(f"steer: {session} left: {'; '.join(record['left'])}", file=sys.stderr)
    except (SourceError, OSError) as error:
        print(f"steer: {name} stopped, but the record of {session} and its worktree stay: {error}", file=sys.stderr)


def _ended(name: str) -> str:
    print("Stopped. The session had no conversation to archive.")
    return name


def _patient(end):
    def attempt(name: str) -> str:
        deadline = time.monotonic() + WINDOW_CLOSES_WITHIN
        while True:
            try:
                return end(name)
            except SourceError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    return attempt


def _action(tool: str, name: str):
    action = getattr(DRIVERS[tool], name, None)
    if action is None:
        raise SourceError(f"{tool} sessions have no {name} in STEER-IT. Only their state is shown.")
    return action


@contextlib.contextmanager
def _event_log() -> Iterator[TextIO]:
    folder = state_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder / role.EVENTS, "a", opener=private) as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        yield log


def _write(log: TextIO, event: str, tool: str, session: str, kind: str | None = None, name: str | None = None, folder: str | None = None, said: dict[str, str] | None = None) -> None:
    started = {"folder": folder or os.getcwd(), "pid": os.getpid()} if kind or tool == "codex" and event == "start" else {}
    if kind:
        started["role"] = kind
    named = {"name": name} if name else {}
    log.write(json.dumps({"time": time.time(), "event": event, "tool": tool, "id": session, **started, **named, **(said or {})}) + "\n")
    log.flush()
