import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path

from steer_it.session import SourceError, state_folder

PROGRAMS = (".local/bin", ".local/lib", ".local/share/uv/python", ".local/share/uv/tools", ".rustup", ".cargo/bin", ".nvm", ".pyenv", "go/bin", ".agents/skills")
CLOSED = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".claude", ".codex", ".copilot", ".cache", ".local/state", ".config/gh", ".config/gcloud", ".config/steer-it", ".config/herdr", ".local/share/keyrings", ".local/share/uv/credentials")
CACHES = (("UV_CACHE_DIR", ".cache/uv"), ("PIP_CACHE_DIR", ".cache/pip"), ("PRE_COMMIT_HOME", ".cache/pre-commit"), ("GOCACHE", ".cache/go-build"), ("npm_config_cache", ".npm"), ("GOMODCACHE", "go/pkg/mod"), ("CARGO_HOME", ".cargo"))
SECRET = re.compile(r"://[^/\s]*@|token|passw|secret|bearer|basic |credential|api.?key", re.IGNORECASE)
GIT_KEYS = re.compile(r"(user\.(name|email)|init\.defaultbranch|(pull|fetch|merge|rebase|commit|tag|log|status|advice|diff|color|column|rerere|index|feature|gc|maintenance|pack|safe|branch|filter)\..+|push\.(default|autosetupremote|followtags)|core\.(autocrlf|eol|safecrlf|filemode|ignorecase|precomposeunicode|quotepath|symlinks|untrackedcache|whitespace|abbrev))", re.IGNORECASE)
CARGO_KEYS = {"alias", "build", "profile", "term", "future-incompat-report", "cargo-new", "install"}
UV_KEYS = {"python-preference", "python-downloads", "link-mode", "compile-bytecode", "exclude-newer", "resolution", "prerelease", "native-tls", "offline", "preview", "required-version", "concurrent-builds", "concurrent-downloads", "concurrent-installs", "no-binary", "no-build", "upgrade"}
GO_KEYS = {"GOFLAGS", "GOTOOLCHAIN", "GOPRIVATE", "GONOPROXY", "GONOSUMDB", "GOSUMDB", "GO111MODULE", "GOOS", "GOARCH", "CGO_ENABLED"}
NO_PASSWORD = "STEER-IT: this session cannot read your passwords and keys. Do this step yourself, outside the session."
NO_SIGNING = "STEER-IT: this session cannot read your signing keys, so it cannot sign. Make this commit yourself, outside the session."

def caches(tool: str, home: Path, cache: Path) -> list[str]:
    command = []
    for variable, usual in CACHES:
        given = os.environ.get(variable) or os.environ.get(variable.upper()) or ""
        inner = cache / usual.removeprefix(".cache/") if usual.startswith(".cache/") else home / usual
        place = (Path(given) if given.startswith("/") else inner).resolve()
        if place.is_relative_to(home) or place.is_relative_to(cache) or place.is_dir():
            own = _own(tool) / "caches" / usual.rpartition("/")[2].lstrip(".")
            own.mkdir(mode=0o700, parents=True, exist_ok=True)
            command += ["--bind", str(own.resolve()), str(place)]
    return command


def shown(program: str, tool: str, own_home: Path, workspace: Path | None) -> list[str]:
    home = Path.home().resolve()
    command = [part for place in _programs(program, home, own_home, workspace) for part in ("--ro-bind", str(place.resolve()), str(place))]
    if own_home.resolve().is_relative_to(home):
        command += ["--bind", str(own_home.resolve()), str(own_home.resolve())]
    return [*command, *_files(home, tool)]


def closed_files() -> list[Path]:
    return [place for place, is_safe in _checked(Path.home().resolve()) if (text := _text(place)) is not None and not is_safe(text)]


def _own(tool: str) -> Path:
    return state_folder() / "sessions" / tool


def _programs(program: str, home: Path, own_home: Path, workspace: Path | None) -> list[Path]:
    real = Path(shutil.which(program) or "/").resolve()
    named = [home / name for name in PROGRAMS]
    named += [Path(entry) for entry in os.environ.get("PATH", "").split(":") if entry.startswith("/")]
    named += [Path(sys.prefix), Path(__file__).parent]
    found = []
    for place in dict.fromkeys(named):
        folder = place.parent.resolve() / place.name
        if folder.is_relative_to(home) and folder.is_dir() and may_open(folder, home) and may_open(place.resolve(), home) and not _touches(folder, workspace):
            found.append(folder)
    if real.is_relative_to(home) and not any(real.is_relative_to(place.resolve()) for place in (*found, own_home)) and not _touches(real, workspace):
        folder = next((above for above in reversed(real.parents) if above.name == "node_modules"), real.parent)
        if not may_open(folder, home):
            raise SourceError(f"{program} is in {folder}, a folder that STEER-IT does not show to a session. Install it in another folder, for example ~/.local/bin, then start again.")
        found.append(folder)
    return sorted(place for place in found if not any(place != other and place.is_relative_to(other) for other in found))


def _touches(place: Path, workspace: Path | None) -> bool:
    return workspace is not None and (place.is_relative_to(workspace) or workspace.is_relative_to(place))


def may_open(folder: Path, home: Path) -> bool:
    if not folder.is_relative_to(home):
        return not home.is_relative_to(folder)
    return folder != home and not any((home / name).is_relative_to(folder) or folder.is_relative_to(home / name) for name in CLOSED)


def _settings(home: Path) -> Path:
    given = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config").resolve()
    return given if given.is_relative_to(home) else home / ".config"


def _checked(home: Path) -> list[tuple[Path, Callable[[str], bool]]]:
    settings, cargo = _settings(home), Path(os.environ.get("CARGO_HOME") or home / ".cargo").resolve()
    return [(settings / "uv" / "uv.toml", _is_safe_uv), (settings / "go" / "env", _is_safe_go), (cargo / "config.toml", _is_safe_cargo), (cargo / "config", _is_safe_cargo)]


def _files(home: Path, tool: str) -> list[str]:
    git, listed = _settings(home) / "git", _git_list(home)
    signing = git / "steer-it-signing"
    files = [(signing, f"#!/bin/sh\necho '{NO_SIGNING}' >&2\nexit 1\n", 0o755), (home / ".gitconfig", _git_config(listed, signing), 0o644), (git / "config", "", 0o644)]
    named = Path(os.environ.get("GIT_CONFIG_GLOBAL") or home / ".gitconfig")
    if named.is_file() and named.resolve() != home / ".gitconfig":
        files.append((named.resolve(), _git_config(listed, signing), 0o644))
    for key, name in (("core.excludesfile", "ignore"), ("core.attributesfile", "attributes")):
        named = next((value for found, value in reversed(listed) if found == key), "")
        files.append((git / name, _text(Path(named).expanduser() if named else git / name) or "", 0o644))
    for place, is_safe in _checked(home):
        if (text := _text(place)) is not None:
            files.append((place, text if is_safe(text) else f"# STEER-IT does not show {place.name} to this session, because it can hold a password or a token.\n", 0o644))
    return [part for place, text, mode in files for part in ("--ro-bind", str(_kept(tool, place, text, mode)), str(place))]


def _kept(tool: str, place: Path, text: str, mode: int) -> Path:
    folder = _own(tool) / "files"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle, made = tempfile.mkstemp(dir=folder)
    with os.fdopen(handle, "w", encoding="utf-8") as store:
        store.write(text)
    os.chmod(made, mode)
    return Path(made).replace(folder / f"{place.parent.name}-{place.name}").resolve()


def _text(place: Path) -> str | None:
    try:
        return place.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _keys(text: str) -> dict[str, object] | None:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def _is_safe_uv(text: str) -> bool:
    keys = _keys(text)
    return keys is not None and {*keys} <= UV_KEYS and not SECRET.search(text)


def _is_safe_cargo(text: str) -> bool:
    keys = _keys(text)
    return keys is not None and {*keys} <= CARGO_KEYS and not SECRET.search(text)


def _is_safe_go(text: str) -> bool:
    rows = [row for row in text.splitlines() if row.strip()]
    return all(row.partition("=")[0] in GO_KEYS for row in rows) and not SECRET.search(text)


def _git_list(home: Path) -> list[tuple[str, str]]:
    given = os.environ.get("GIT_CONFIG_GLOBAL")
    places = [Path(given)] if given else [_settings(home) / "git" / "config", home / ".gitconfig"]
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    listed = []
    for place in places:
        if not place.is_file():
            continue
        try:
            done = subprocess.run(["git", "config", "--file", str(place), "--includes", "--list", "-z"], env=clean, capture_output=True, check=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            raise SourceError(f"Git cannot read {place}, so STEER-IT cannot take the passwords out of it for the tool. Look at it with git config --file {place} --list, then start again.") from None
        listed += [(row.partition("\n")[0], row.partition("\n")[2] if "\n" in row else "true") for row in done.stdout.decode(errors="replace").split("\0")[:-1]]
    return listed


def _git_config(listed: list[tuple[str, str]], signing: Path) -> str:
    own = [("credential.helper", ""), ("credential.helper", f"!echo '{NO_PASSWORD}' >&2; false"), ("core.sshcommand", f"echo '{NO_PASSWORD}' >&2; false"), ("gpg.program", str(signing)), ("gpg.ssh.program", str(signing)), ("gpg.x509.program", str(signing))]
    kept = [(key, value) for key, value in listed if GIT_KEYS.fullmatch(key) and not SECRET.search(f"{key}={value}")]
    return "".join(_row(key, value) for key, value in (*kept, *own))


def _row(key: str, value: str) -> str:
    section, _, rest = key.partition(".")
    middle, _, name = rest.rpartition(".")
    inner = middle.replace("\\", "\\\\").replace('"', '\\"')
    text = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'[{section}{f' "{inner}"' if middle else ""}]\n\t{name} = "{text}"\n'
