import json
import os
import posixpath
import shlex
import signal
import sys
from pathlib import Path, PurePosixPath

from steer_it import migration, verifier

BLOCK = 2
WAIT = 300
MARGIN = 10
FOLDER = migration.verifier_folder(Path("/run/user") / str(os.getuid()))
EVENT = "PreToolUse"
ALLOWED = "the person signed this exact call"
DENIED = b"steer-it gate: denied; the person signed no answer for this exact call. Ask the person to answer it in the cockpit.\n"
REFUSED_SETTINGS = b"steer-it gate: refused; an agent may not write disableAllHooks or an allow rule into a Claude Code settings file, or run a shell command that names disableAllHooks or .claude/settings, and no signature can allow it. Make this change by hand.\n"
SETTINGS_MARKS = ("disableAllHooks", "allow")
READERS = frozenset({"cat", "head", "tail", "rg", "grep", "jq", "ls", "wc", "diff", "stat", "file", "sha256sum"})
GIT_READERS = frozenset({"diff", "show", "log", "status", "blame"})
JOINS = frozenset({";", "&&", "||", "|"})
CHUNK = 1 << 16
HANDLED = (
    signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGALRM, signal.SIGPIPE, signal.SIGQUIT,
    signal.SIGUSR1, signal.SIGUSR2, signal.SIGXCPU, signal.SIGXFSZ, signal.SIGVTALRM, signal.SIGPROF,
)


def _block(*_: object) -> None:
    try:
        os.write(2, DENIED)
    finally:
        os._exit(BLOCK)


def main(argv: list[str] | None = None) -> int:
    for number in HANDLED:
        signal.signal(number, _block)
    try:
        wait = _wait(sys.argv[1:] if argv is None else argv)
        signal.alarm(wait + MARGIN)
        run(wait, _allow_and_exit)
    except BaseException:
        _block()
    os._exit(BLOCK)


def _allow_and_exit(text: str) -> None:
    signal.pthread_sigmask(signal.SIG_BLOCK, HANDLED)
    signal.alarm(0)
    data = (text + "\n").encode()
    while data:
        data = data[os.write(1, data):]
    os._exit(0)


def _print(text: str) -> None:
    print(text, flush=True)


def _wait(arguments: list[str]) -> int:
    if not arguments:
        return WAIT
    if len(arguments) == 2 and arguments[0] == "--wait":
        return max(1, min(int(arguments[1]), verifier.MAX_WAIT))
    raise ValueError("usage: steer-it-gate [--wait SECONDS]")


def run(wait: int = WAIT, allow=_print) -> int:
    seconds = max(1, min(int(wait), verifier.MAX_WAIT))
    try:
        decision = _decide(_read(), seconds)
    except Exception:
        decision = "deny"
    if decision != "allow":
        try:
            sys.stderr.write((REFUSED_SETTINGS if decision == "refuse" else DENIED).decode())
            sys.stderr.flush()
        except Exception:
            pass
        return BLOCK
    allow(json.dumps({"hookSpecificOutput": {"hookEventName": EVENT, "permissionDecision": "allow", "permissionDecisionReason": ALLOWED}}))
    return 0


def _read() -> bytes:
    kept = b""
    while part := sys.stdin.buffer.read(CHUNK):
        if len(kept) <= verifier.REQUEST_LIMIT:
            kept += part
    return kept


def _decide(data: bytes, seconds: int) -> str:
    if len(data) > verifier.REQUEST_LIMIT:
        return "deny"
    event = json.loads(data)
    if not isinstance(event, dict) or event.get("hook_event_name") != EVENT or not isinstance(event.get("tool_name"), str):
        return "deny"
    if turns_gate_off(event["tool_name"], event.get("tool_input")):
        return "refuse"
    server = os.getuid()
    asked = {"op": "ask", "request": verifier.hashed_fields(event), "timeout": seconds}
    replies = verifier.exchange(FOLDER / "socket", asked, seconds + MARGIN // 2, server)
    return "allow" if replies == [{"decision": "allow"}] else "deny"


def turns_gate_off(tool: str, tool_input: object) -> bool:
    if not isinstance(tool_input, dict):
        return False
    if tool == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str) or not ("disableAllHooks" in command or ".claude/settings" in command.replace("\\", "/")):
            return False
        return not _read_only(command)
    path = tool_input.get("file_path")
    if tool not in ("Write", "Edit", "MultiEdit") or not isinstance(path, str):
        return False
    if not _settings_file(path):
        return False
    edits = tool_input.get("edits")
    if tool == "MultiEdit" and not isinstance(edits, list):
        return True
    texts = [tool_input.get("content")] if tool == "Write" else [tool_input.get("new_string")] if tool == "Edit" else [edit.get("new_string") if isinstance(edit, dict) else None for edit in edits]
    return any(not isinstance(text, str) or any(mark in text for mark in SETTINGS_MARKS) for text in texts)


def _read_only(command: str) -> bool:
    if "`" in command or "$(" in command or "\n" in command:
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False
    segments: list[list[str]] = [[]]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        following = tokens[index + 1] if index + 1 < len(tokens) else ""
        if token in JOINS:
            segments.append([])
        elif token in (">", "&>") and following == "/dev/null" or token == ">&" and following.isdigit():
            if segments[-1] and segments[-1][-1].isdigit():
                segments[-1].pop()
            index += 1
        elif set(token) & set("<>&|;()"):
            return False
        else:
            segments[-1].append(token)
        index += 1
    return all(_reads(segment) for segment in segments)


def _reads(words: list[str]) -> bool:
    if not words or words[0] not in READERS and words[0] != "git":
        return False
    if words[0] == "git":
        return len(words) > 1 and words[1] in GIT_READERS and not any(word.startswith("--output") for word in words)
    return not (words[0] == "rg" and any(word.startswith("--pre") for word in words))


def _settings_file(path: str) -> bool:
    place = PurePosixPath(posixpath.normpath(path.replace("\\", "/")))
    if place.parent.name == ".claude" and place.name.startswith("settings") and place.suffix == ".json":
        return True
    folders = [Path.home() / ".claude"]
    if named := os.environ.get("CLAUDE_CONFIG_DIR"):
        folders.append(Path(named))
    known = {os.path.realpath(folder / name) for folder in folders for name in ("settings.json", "settings.local.json")}
    return os.path.realpath(path) in known


if __name__ == "__main__":
    sys.exit(main())
