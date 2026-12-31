import json
import os
import shlex
import shutil
import socket
from pathlib import Path

from steer_it import gate, own_scope, passkey_notice, passkeys, shadow, tracker, verifier, visibility
from steer_it.session import installed_program

LINKS = 40
MANAGED = Path("/etc/claude-code/managed-settings.json")
FINE = "steer doctor: nothing found that turns the gate off."
SHADOW_FINE = "steer doctor: shadow mode: the gate blocks no call and only logs principal items; nothing found that turns the log off."
GATE_ARGUMENTS = ["-I", "-m", "steer_it.gate"]
SHADOW_ARGUMENTS = ["-I", "-m", "steer_it.shadow"]
ON_FAILURE = "block"
UNBLOCKED = (
    'warning: {path}: the gate hook {command!r} has no onFailure "block" in its hook object, so when a signal or a failed start ends the gate, '
    'Claude Code treats it as a failed hook and the call runs. Fix: add "onFailure": "block" next to "command" in that hook object; on the matcher it has no effect.'
)


def run(folders: list[str] | None = None) -> int:
    found = check([Path(folder) for folder in folders] if folders else [Path.cwd()])
    for line in found:
        print(line)
    if not any(line.startswith("warning:") for line in found):
        print(SHADOW_FINE if shadow_only(_config() / "settings.json") else FINE)
        return 0
    return 1


def _config() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def shadow_only(path: Path) -> bool:
    data, _ = _load(path)
    commands = _pre_tool_commands(data)
    return any(("steer_it.shadow" in command or "steerly.shadow" in command) for command in commands) and not _gate_commands(commands)


def _gate_commands(commands: list[str]) -> list[str]:
    return [command for command in commands if any(name in command for name in ("steer_it", "steer-it", "steerly")) and "gate" in command]


def check(folders: list[Path]) -> list[str]:
    config = _config()
    interpreter = installed_interpreter()
    found = []
    if interpreter is None:
        found.append("warning: steer is not on PATH, so doctor cannot name the installed tool. Fix: install steer-it with uv tool install.")
    found += _gate_entry(config / "settings.json", interpreter)
    for path in _settings_files(config, folders):
        found += _disabled(path)
    found += _server(interpreter, shadow_only(config / "settings.json"))
    found += _passkeys()
    found += own_scope.told()
    return found + [f"warning: {line}" for line in visibility.lines(tracker.vaults())]


def _passkeys() -> list[str]:
    try:
        known = passkeys.checked_store(passkeys.folder())
    except passkeys.Refused as refused:
        return [f"warning: {passkeys.folder()}: {refused}. A new passkey cannot be registered until this is fixed."]
    if not known:
        return [*_changed(), f"note: no passkey is registered in {passkeys.folder()}; register one on the page of the STEER-IT server at /register."]
    return _changed() + [
        f"note: passkey {entry['id'][:12]}... registered {entry.get('registered_at')}, attachment {entry.get('attachment') or 'not reported'}, "
        f"transports {' '.join(entry.get('transports') or []) or 'not reported'}, backed up {'yes' if entry.get('backup_state') else 'no'}."
        for entry in known
    ]


def _changed() -> list[str]:
    key = passkey_notice.KEY
    return [f"warning: {passkey_notice.told(one)}. If this was you, press {key} in steer watch. If not, do not trust an allowed call." for one in passkey_notice.unconfirmed()]


def installed_script() -> str | None:
    folders = _path_outside_virtual_environment()
    name = installed_program(folders)
    return shutil.which(name, path=folders) if name else None


def installed_interpreter() -> str | None:
    script = installed_script()
    if script is None:
        return None
    if beside := _beside(script):
        return beside
    try:
        with open(script, "rb") as opened:
            first = opened.readline(1024).decode("utf-8", "replace").strip()
    except OSError:
        return None
    if not first.startswith("#!"):
        return None
    try:
        words = shlex.split(first[2:])
    except ValueError:
        return None
    return words[0] if words and os.path.isabs(words[0]) else None


def _beside(script: str) -> str | None:
    for _ in range(LINKS):
        if not os.path.islink(script):
            return None
        script = os.path.join(os.path.dirname(script), os.readlink(script))
        folder = os.path.dirname(script)
        if os.path.isfile(os.path.join(os.path.dirname(folder), "pyvenv.cfg")):
            return os.path.join(folder, "python")
    return None


def _same(one: str, other: str) -> bool:
    return os.path.basename(one) == os.path.basename(other) and os.path.realpath(os.path.dirname(one)) == os.path.realpath(os.path.dirname(other))


def _path_outside_virtual_environment() -> str:
    folders = os.environ.get("PATH", os.defpath).split(os.pathsep)
    active = os.environ.get("VIRTUAL_ENV")
    if not active:
        return os.pathsep.join(folders)
    skipped = os.path.realpath(Path(active) / "bin")
    return os.pathsep.join(folder for folder in folders if folder and os.path.realpath(folder) != skipped)


def _load(path: Path) -> tuple[object, str | None]:
    try:
        return json.loads(path.read_text()), None
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError, RecursionError) as error:
        return None, type(error).__name__


def _gate_entry(path: Path, interpreter: str | None) -> list[str]:
    data, error = _load(path)
    if error:
        return [f"warning: {path}: cannot read it ({error}), so the gate entry is unknown. Fix: make it valid JSON."]
    commands = _gate_commands(_pre_tool_commands(data))
    wanted = shlex.join([interpreter or "INSTALLED-STEER-IT-PYTHON", *GATE_ARGUMENTS])
    shadowed = [command for command in _pre_tool_commands(data) if ("steer_it.shadow" in command or "steerly.shadow" in command)]
    if shadowed and not commands:
        return [_shadow_line(path, command, interpreter) for command in shadowed]
    if not commands:
        return [f"warning: {path}: no PreToolUse hook runs steer-it-gate, so tool calls do not wait for your signature. Fix: add a PreToolUse entry with the command {wanted}."]
    found = []
    for command in commands:
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        if interpreter is None or words[:4] not in ([interpreter, *GATE_ARGUMENTS], [interpreter, "-I", "-m", "steerly.gate"]):
            found.append(f"warning: {path}: the gate hook runs {command!r}, not the installed STEER-IT tool with -I. Fix: set the command to {wanted}.")
    for hook in _pre_tool_hooks(data):
        if hook["command"] in commands and hook.get("onFailure") != ON_FAILURE:
            found.append(UNBLOCKED.format(path=path, command=hook["command"]))
    return found


def _shadow_line(path: Path, command: str, interpreter: str | None) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        words = []
    if interpreter is None or words[:4] not in ([interpreter, *SHADOW_ARGUMENTS], [interpreter, "-I", "-m", "steerly.shadow"]):
        wanted = shlex.join([interpreter or "INSTALLED-STEER-IT-PYTHON", *SHADOW_ARGUMENTS])
        return f"warning: {path}: the shadow hook runs {command!r}, not the installed STEER-IT tool with -I. Fix: set the command to {wanted}."
    return f"note: {path}: shadow mode: the gate only logs principal items to {shadow.log_path()} and blocks nothing. steer gate report counts them."


def _pre_tool_commands(data: object) -> list[str]:
    return [hook["command"] for hook in _pre_tool_hooks(data)]


def _pre_tool_hooks(data: object) -> list[dict]:
    hooks = data.get("hooks") if isinstance(data, dict) else None
    entries = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
    found = []
    for entry in entries if isinstance(entries, list) else []:
        for hook in entry.get("hooks", []) if isinstance(entry, dict) and isinstance(entry.get("hooks"), list) else []:
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                found.append(hook)
    return found


def _settings_files(config: Path, folders: list[Path]) -> list[Path]:
    paths = [config / "settings.json", config / "settings.local.json", MANAGED]
    for folder in folders:
        for place in [folder.resolve(), *folder.resolve().parents]:
            paths += [place / ".claude" / "settings.json", place / ".claude" / "settings.local.json"]
            if (place / ".git").exists() or place == Path.home():
                break
    unique: dict[str, Path] = {}
    for path in paths:
        unique.setdefault(os.path.realpath(path), path)
    return list(unique.values())


def _disabled(path: Path) -> list[str]:
    data, error = _load(path)
    if error:
        return [f"warning: {path}: cannot read it ({error}); Claude Code may read a setting there that STEER-IT cannot see. Fix: make it valid JSON."]
    if isinstance(data, dict) and data.get("disableAllHooks"):
        return [f"warning: {path}: sets disableAllHooks, so Claude Code runs no hook there, also not the gate. Fix: remove disableAllHooks from this file by hand."]
    return []


def _started(pid: int) -> str:
    return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace")


def _server(interpreter: str | None, shadow_mode: bool = False) -> list[str]:
    path = gate.FOLDER / "socket"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(str(path))
            pid, uid, _ = verifier.PEER.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, verifier.PEER.size))
    except OSError:
        if shadow_mode:
            return [f"note: no STEER-IT server answers at {path}; shadow mode needs none. Real gating needs it: steer server start."]
        return [f"note: no STEER-IT server answers at {path}; every gated call is denied until it runs. Start it with: steer server start."]
    if uid != os.getuid():
        return [f"note: the STEER-IT server at {path} runs as another user, so the gate denies every call."]
    try:
        started = _started(pid)
    except OSError:
        return [f"note: cannot read the command line of the STEER-IT server (pid {pid}), so doctor cannot check where it runs from."]
    if interpreter is None or not _same(started, interpreter):
        return [f"warning: the STEER-IT server (pid {pid}) runs from {started}, not from the installed STEER-IT tool. Fix: steer server stop, then start it again with the installed STEER-IT."]
    return []
