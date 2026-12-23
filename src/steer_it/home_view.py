import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from steer_it.session import SourceError, state_folder

SKILLS = ".agents/skills"
PROGRAMS = (".local/bin", ".local/lib", ".local/share/uv/python", ".local/share/uv/tools", ".rustup", ".cargo/bin", ".nvm", ".pyenv", "go/bin", ".volta", ".asdf", ".local/share/fnm", ".local/share/mise", ".local/share/pnpm", ".local/share/pipx", ".local/pipx", SKILLS)
SHARE = ".local/share"
LOOSE = (".asdf/installs/rust/*/*", ".local/share/mise/installs/rust/*/*")
NPM = (".nvm/versions/node/*/etc/npmrc", ".volta/tools/image/node/*/etc/npmrc", ".asdf/installs/nodejs/*/etc/npmrc", ".local/share/fnm/node-versions/*/installation/etc/npmrc", ".local/share/mise/installs/node/*/etc/npmrc")
PIPX = (".local/share/pipx/venvs/*/pipx_metadata.json", ".local/pipx/venvs/*/pipx_metadata.json", ".local/pipx/venvs/*/pip.conf")
RECEIPTS = (".local/share/uv/tools/*/uv-receipt.toml", ".local/share/steer-it/versions/*/*/uv-receipt.toml")
PIP = (".pyenv/versions/*/pip.conf", ".asdf/installs/python/*/pip.conf", ".local/share/mise/installs/python/*/pip.conf", ".local/share/uv/python/*/pip.conf", ".local/share/uv/tools/*/pip.conf", ".local/share/pipx/venvs/*/pip.conf")
CLOSED = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".claude", ".codex", ".copilot", ".cache", ".local/state", ".config/gh", ".config/gcloud", ".config/steer-it", ".config/herdr")
CACHES = (("UV_CACHE_DIR", ".cache/uv"), ("PIP_CACHE_DIR", ".cache/pip"), ("PRE_COMMIT_HOME", ".cache/pre-commit"), ("GOCACHE", ".cache/go-build"), ("npm_config_cache", ".npm"), ("GOMODCACHE", "go/pkg/mod"), ("", "go/pkg/sumdb"), ("CARGO_HOME", ".cargo"), ("GRADLE_USER_HOME", ".gradle"), ("NUGET_PACKAGES", ".nuget/packages"), ("npm_config_store_dir", ".local/share/pnpm/store"), ("", ".m2/repository"))
PARTS = {".cargo": ("registry", "git"), ".gradle": ("caches", "wrapper")}
CERTIFICATES = ("SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO", "PIP_CERT", "CARGO_HTTP_CAINFO")
CERTIFICATE = re.compile(r"-----BEGIN (?P<kind>(?:TRUSTED )?CERTIFICATE)-----[^-]*-----END (?P=kind)-----")
MOST_LINKS = 40
KEPT_FOR = 86400
SECRET = re.compile(r"://[^/\s]*@|token|pass|pwd|secret|bearer|basic |credential|api.?key|auth(?!or)|private", re.IGNORECASE)
TOKEN = re.compile(r"gh[pousr]_\w|github_pat_|glpat-|\bsk-[\w-]{16}|\bAKIA[0-9A-Z]|pypi-A|xox[abps]-|npm_\w{20}|\b[0-9a-fA-F]{32,}\b|eyJ[\w-]{10}")
GIT_KEYS = re.compile(
    "|".join(
        (
            r"user\.(name|email)",
            r"init\.defaultbranch",
            r"pull\.(rebase|ff)",
            r"fetch\.(prune|prunetags|parallel|writecommitgraph)",
            r"push\.(default|autosetupremote|followtags)",
            r"merge\.(conflictstyle|ff|renames|renamelimit|autostash|stat|directoryrenames)",
            r"rebase\.(autosquash|autostash|updaterefs|stat|missingcommitscheck)",
            r"commit\.(gpgsign|verbose|cleanup)",
            r"tag\.(gpgsign|forcesignannotated|sort)",
            r"log\.(date|decorate|follow|abbrevcommit)",
            r"diff\.(algorithm|renames|renamelimit|mnemonicprefix|noprefix|colormoved|colormovedws|context|interhunkcontext|submodule|indentheuristic|relative|ignoresubmodules)",
            r"(status|advice|column|rerere|index|feature)\.\w+",
            r"color\.[\w.-]+",
            r"gc\.(auto|autodetach|autopacklimit)",
            r"maintenance\.(auto|strategy)",
            r"pack\.(threads|windowmemory)",
            r"branch\.(autosetupmerge|autosetuprebase|sort)",
            r"core\.(autocrlf|eol|safecrlf|filemode|ignorecase|precomposeunicode|quotepath|symlinks|untrackedcache|whitespace|abbrev)",
            r"safe\.directory",
            r"http\.sslcainfo",
        )
    ),
    re.IGNORECASE,
)
PLAIN = ("user.name", "user.email", "safe.directory", "http.sslcainfo")
LFS = {("filter.lfs.clean", "git-lfs clean -- %f"), ("filter.lfs.smudge", "git-lfs smudge -- %f"), ("filter.lfs.smudge", "git-lfs smudge --skip -- %f"), ("filter.lfs.process", "git-lfs filter-process"), ("filter.lfs.process", "git-lfs filter-process --skip"), ("filter.lfs.required", "true")}
CARGO_KEYS = {"alias", "build", "profile", "term", "future-incompat-report", "cargo-new", "install"}
UV_KEYS = {"python-preference", "python-downloads", "link-mode", "compile-bytecode", "exclude-newer", "resolution", "prerelease", "native-tls", "offline", "preview", "required-version", "concurrent-builds", "concurrent-downloads", "concurrent-installs", "no-binary", "no-build", "upgrade"}
MODULES = re.compile(r"[\w.,*?/~-]*")
MODULE_KEYS = {"GOPRIVATE", "GONOPROXY", "GONOSUMDB"}
GO_KEYS = {"GOFLAGS", "GOTOOLCHAIN", "GOPRIVATE", "GONOPROXY", "GONOSUMDB", "GOSUMDB", "GO111MODULE", "GOOS", "GOARCH", "CGO_ENABLED"}
NO_PASSWORD = "STEER-IT: this session cannot read your passwords and keys. Do this step yourself, outside the session."
NO_SIGNING = "STEER-IT: this session cannot read your signing keys, so it cannot sign. Make this commit yourself, outside the session."


@dataclass(frozen=True)
class Shown:
    command: list[str]
    programs: dict[Path, tuple[int, int]]
    left_out: list[tuple[Path, Path]]


def changeable(folder: Path) -> bool:
    return os.access(folder, os.W_OK) or (folder.exists() and folder.stat().st_uid == os.getuid())


def identity(place: Path) -> tuple[int, int] | None:
    try:
        found = place.lstat()
    except OSError:
        return None
    return (found.st_dev, found.st_ino) if place.resolve() == place else None


def _followed(place: Path, home: Path, read: dict[Path, str | None] | None = None) -> tuple[Path | None, Path | None]:
    kept = {home, *(above for name in PROGRAMS for above in (home / name).parents if above.is_relative_to(home))}
    found, real = walk(place, read)
    link = next((link for link in found if link.parent not in kept and not is_shared(link.parent, home) and changeable(link.parent)), None)
    return real, link


def is_shared(place: Path, home: Path) -> bool:
    return any(place.is_relative_to(home / name) for name in PROGRAMS if name != SKILLS)


def refuse_shared(package: str, opened: list[Path], home: Path) -> None:
    names = [home / name for name in PROGRAMS]
    shared = [(place, name) for name in names for place in (name, name.resolve()) if place == name or may_open(place, home, True)]
    for each in opened:
        if not home.is_relative_to(each) and (wrong := next((name for place, name in shared if place.is_relative_to(each) or each.is_relative_to(place)), None)):
            raise SourceError(f"{package} cannot open {each}, because every session uses the programs or skills in {wrong}, and this session could change them for the others. Start it in another folder, or use Claude Code there.")


def links(place: Path, read: dict[Path, str | None] | None = None) -> list[Path]:
    return walk(place, read)[0]


def _target(step: Path) -> str | None:
    try:
        return os.readlink(step)
    except OSError:
        return None


def walk(place: Path, read: dict[Path, str | None] | None = None) -> tuple[list[Path], Path | None]:
    found, rest, reached = [], [*reversed(place.absolute().parts[1:])], Path("/")
    read = {} if read is None else read
    while rest:
        part = rest.pop()
        step = reached / part
        if part == "..":
            reached = reached.parent
            continue
        if step not in read:
            read[step] = _target(step)
        if (named := read[step]) is not None:
            if len(found) == MOST_LINKS:
                return found, None
            found.append(step)
            target = Path(named)
            reached = Path("/") if target.is_absolute() else reached
            rest += reversed(target.parts[1:] if target.is_absolute() else target.parts)
        else:
            reached = step
    return found, reached


def caches(tool: str, home: Path, cache: Path) -> tuple[list[str], dict[Path, tuple[int, int]]]:
    command, seen = [], {}
    for usual, given in _cache_places(home, cache):
        place = given.resolve()
        is_inside = (place.is_relative_to(home) or place.is_relative_to(cache)) and not any(place.is_relative_to((home / name).resolve()) for name in PROGRAMS)
        if not is_inside:
            with contextlib.suppress(OSError):
                place.mkdir(mode=0o700, parents=True, exist_ok=True)
        if is_inside or place.is_dir():
            own = _own(tool) / "caches" / usual.rpartition("/")[2].lstrip(".")
            parts = PARTS.get(usual, ())
            command += ["--perms", "0700", "--tmpfs", str(place)] if parts else []
            for part in parts or ("",):
                (own / part).mkdir(mode=0o700, parents=True, exist_ok=True)
                command += ["--bind", str((own / part).resolve()), str(place / part)]
            programs, link = _followed(given / "bin", home) if usual == ".cargo" else (None, None)
            if programs and not link and programs.is_dir() and may_open(programs, home) and (mark := identity(programs)):
                command += ["--ro-bind", str(programs), str(place / "bin")]
                seen[programs] = mark
    return command, seen


def _cache_places(home: Path, cache: Path) -> list[tuple[str, Path]]:
    found = []
    for variable, usual in CACHES:
        given = os.environ.get(variable) or os.environ.get(variable.upper()) or "" if variable else ""
        found.append((usual, Path(given) if given.startswith("/") else _usual(usual, home, cache)))
    return found


def _usual(usual: str, home: Path, cache: Path) -> Path:
    if usual.startswith(".cache/"):
        return cache / usual.removeprefix(".cache/")
    packages = os.environ.get("GOPATH", "").partition(":")[0]
    return Path(packages) / usual.removeprefix("go/") if usual.startswith("go/pkg/") and packages.startswith("/") else home / usual


def refuse_private(name: str, place: Path, usual: Path, home: Path) -> None:
    real = place.resolve()
    if not real.is_relative_to(usual.resolve()) and not may_open(real, home, usual.name.lstrip(".") in real.name.lower()):
        raise SourceError(f"{name} names {place}, which is your home folder, or it holds or belongs to private data in it. The tool would see all of it. Set {name} to a folder that holds nothing else, then start again.")


def shown(program: str, tool: str, own_home: Path, open_already: list[Path], cached: list[str], cache: Path) -> Shown:
    home, real = Path.home().resolve(), own_home.resolve()
    named = _named(home)
    read: dict[Path, str | None] = {}
    programs, left_out = _programs(program, named, home, [real, *open_already], open_already, read)
    certificates = _certificates(home, open_already)
    command = [part for place in programs for part in ("--ro-bind", str(place), str(place))]
    covered = [place for pattern in (*NPM, *PIP, *PIPX, *RECEIPTS) for place in home.glob(pattern)] + [place for pattern in LOOSE for place in home.glob(pattern) if place.is_file() and not place.name.startswith("env") and place.name != "settings.toml"]
    command += [part for place in covered if any(place.resolve().is_relative_to(folder) for folder in programs) for part in ("--ro-bind", os.devnull, str(place.resolve()))]
    if real.is_relative_to(home):
        command += ["--bind", str(real), str(real)]
    seen = [*programs, real, *open_already]
    shell = Path(os.environ.get("PWD", ""))
    reached = [own_home, state_folder(), *(place for _, place in _cache_places(home, cache)), *([shell] if shell.is_absolute() and shell.resolve() == Path.cwd() else [])]
    reached += [place for place in named if not (at := walk(place, read)[1] or place.resolve()).is_relative_to(home) or any(at.is_relative_to(folder) for folder in programs)]
    reached += [*(place.parent for place, _ in certificates), *(place.parent for place, _ in _checked(home)), _settings(home) / "git", Path(os.environ.get("GIT_CONFIG_GLOBAL") or home).parent]
    steps = [link for link in dict.fromkeys(link for place in reached for link in links(place, read)) if link.is_relative_to(home) and cache not in link.parents and not any(link.is_relative_to(folder) for folder in seen)]
    command += [part for link in steps for part in ("--symlink", str(read[link]), str(link))]
    return Shown([*command, *cached, *_files(home, tool, certificates, open_already)], programs, left_out)


def closed_files() -> list[Path]:
    home = Path.home().resolve()
    lists = [place for place, _, text in _lists(home, _git_list(home)) if text is None and place.is_file()]
    return [*lists, *(place for place, clean in _checked(home) if (text := _text(place)) is not None and clean(text) is None)]


def _named(home: Path) -> list[Path]:
    path = [Path(entry) for entry in os.environ.get("PATH", "").split(":") if entry.startswith("/")]
    return list(dict.fromkeys([*(home / name for name in PROGRAMS), *path, *_itself()]))


def _itself() -> tuple[Path, Path]:
    return Path(sys.prefix), Path(__file__).parent


def loses_itself(home: Path, cache: Path, opened: list[Path]) -> bool:
    empty = [place.resolve() for _, place in _cache_places(home, cache)]
    return any(any(place.is_relative_to(each) for each in empty) or place.is_relative_to(home) and not any(place.is_relative_to(each) for each in opened) for place in map(Path.resolve, _itself()))


def _own(tool: str) -> Path:
    return state_folder() / "sessions" / tool


def _programs(program: str, named: list[Path], home: Path, visible: list[Path], open_already: list[Path], read: dict[Path, str | None]) -> tuple[dict[Path, tuple[int, int]], list[tuple[Path, Path]]]:
    found: dict[Path, tuple[int, int]] = {}
    left_out = []
    rest = [(place, place in _itself()) for place in named]
    for place, is_known in rest:
        real, link = _followed(place, home, read)
        if real is None or not real.is_relative_to(home) or not real.is_dir() or _touches(real, open_already):
            continue
        if link:
            left_out.append((place, link))
        elif may_open(real, home, is_known or _has_programs(real)) and (mark := identity(real)):
            found[real] = mark
            packages = real.parent / "lib" / "node_modules"
            rest += [(packages, True)] if real.name == "bin" and packages.is_dir() else []
    real, link = _followed(Path(shutil.which(program) or "/"), home, read)
    if real is None or real.is_relative_to(home) and not any(real.is_relative_to(place) for place in (*found, *visible)):
        folder = next((above for above in reversed(real.parents) if above.name == "node_modules"), real.parent) if real else home
        mark = identity(folder)
        if mark is None or link or not may_open(folder, home, True) or _touches(folder, open_already):
            raise SourceError(f"{program} is in {folder}, a folder that STEER-IT does not show to a session. Install it in another folder, for example ~/.local/bin, then start again.")
        found[folder] = mark
    left_out = [(place, link) for place, link in left_out if not any(place.resolve().is_relative_to(folder) for folder in found)]
    return {place: found[place] for place in sorted(found) if not any(place != other and place.is_relative_to(other) for other in found)}, left_out


def _has_programs(folder: Path) -> bool:
    try:
        return any(each.is_file() and os.access(each, os.X_OK) for each in folder.iterdir())
    except OSError:
        return False


def _touches(place: Path, others: list[Path]) -> bool:
    return any(place.is_relative_to(other) or other.is_relative_to(place) for other in others)


def may_open(folder: Path, home: Path, is_known: bool = False) -> bool:
    if not folder.is_relative_to(home):
        return not home.is_relative_to(folder)
    closed = {place for name in CLOSED for place in (home / name, (home / name).resolve())}
    shared = {home / SHARE, (home / SHARE).resolve()}
    if folder == home or _touches(folder, [*closed]) or any(place.is_relative_to(folder) for place in shared):
        return False
    above = [each for each in (folder, *folder.parents) if any(each != place and each.is_relative_to(place) for place in shared)]
    return is_known or not above or any(folder.is_relative_to(home / name) for name in PROGRAMS) or any((each / ".git").exists() for each in above)


def _settings(home: Path) -> Path:
    given = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return given if given.resolve().is_relative_to(home) else home / ".config"


def _checked(home: Path) -> list[tuple[Path, Callable[[str], str | None]]]:
    settings, cargo = _settings(home), Path(os.environ.get("CARGO_HOME") or home / ".cargo")
    return [(settings / "uv" / "uv.toml", _clean_uv), (settings / "go" / "env", _clean_go), (cargo / "config.toml", _clean_cargo), (cargo / "config", _clean_cargo)]


def _lists(home: Path, listed: list[tuple[str, str]]) -> list[tuple[Path, str, str | None]]:
    found = []
    for key, name in (("core.excludesfile", "ignore"), ("core.attributesfile", "attributes")):
        given = next((value for each, value in reversed(listed) if each == key), "")
        place = Path(given).expanduser() if given else _settings(home) / "git" / name
        real = place.resolve()
        is_list = place.is_absolute() and name in real.name.lower() and may_open(real, home)
        found.append((place, name, _text(real) if is_list else None))
    return found


def _certificates(home: Path, open_already: list[Path]) -> list[tuple[Path, str]]:
    named = [os.environ.get(name, "") for name in CERTIFICATES] + [value for key, value in _git_list(home) if key == "http.sslcainfo"]
    places = [place for given in dict.fromkeys(named) if given and (place := Path(given).expanduser()).is_absolute()]
    inner = [(place, real) for place in places if (real := place.resolve()).is_relative_to(home) and not any(real.is_relative_to(folder) for folder in open_already)]
    parts = [(place, [part.group(0) for part in CERTIFICATE.finditer(_text(real) or "")]) for place, real in inner]
    return [(place, "\n".join(blocks) + "\n") for place, blocks in parts if blocks]


def _files(home: Path, tool: str, certificates: list[tuple[Path, str]], open_already: list[Path]) -> list[str]:
    git, listed, system = _settings(home) / "git", _git_list(home), _system_settings()
    signing, asking = home / ".steer-it-signing", home / ".steer-it-asking"
    files = [(place, f"#!/bin/sh\necho '{said}' >&2\nexit 1\n", 0o755) for place, said in ((signing, NO_SIGNING), (asking, NO_PASSWORD))]
    settings = _git_config(listed, signing, asking)
    files += [(home / ".gitconfig", settings, 0o644), (git / "config", "", 0o644)]
    if system:
        files.append((system, _git_config(_rows(system), signing, asking), 0o644))
    named = Path(os.environ.get("GIT_CONFIG_GLOBAL") or home / ".gitconfig")
    if named.is_file() and named.resolve() != home / ".gitconfig":
        files.append((named, settings, 0o644))
    files += [(git / name, text or "", 0o644) for _, name, text in _lists(home, listed)]
    checked = [(place, _text(place), clean) for place, clean in _checked(home)]
    for place, text, clean in checked:
        if text is not None:
            files.append((place, clean(text) or f"# STEER-IT does not show {place.name} to this session, because it can hold a password or a token.\n", 0o644))
    if all(text is None for place, text, _ in checked if place.name.startswith("config")):
        files.append((checked[2][0], "", 0o644))
    files += [(place, text, 0o644) for place, text in certificates]
    command = []
    for place, text, mode in files:
        goal = place.parent.resolve() / place.name
        is_open = not goal.is_relative_to(home) or any(goal.is_relative_to(folder) for folder in open_already)
        goal = goal.resolve() if is_open and goal.is_symlink() else goal
        if goal.exists() or not is_open:
            command += ["--ro-bind", str(_kept(tool, place, text, mode)), str(goal)]
    return command


def _kept(tool: str, place: Path, text: str, mode: int) -> Path:
    folder = _own(tool) / "files"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in folder.iterdir():
        with contextlib.suppress(OSError):
            if time.time() - old.lstat().st_mtime > KEPT_FOR:
                old.unlink()
    handle, made = tempfile.mkstemp(dir=folder)
    with os.fdopen(handle, "w", encoding="utf-8") as store:
        store.write(text)
    os.chmod(made, mode)
    name = hashlib.sha256(b"\0".join((os.fsencode(place), text.encode()))).hexdigest()[:16]
    return Path(made).replace(folder / f"{name}-{place.name}").resolve()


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


def _toml(value: object) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_quoted(key)} = {_toml(each)}" for key, each in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml, value)) + "]"
    return _quoted(value) if isinstance(value, bool | int | str) else str(value)


def _quoted(value: bool | int | str) -> str:
    return json.dumps(value, ensure_ascii=False).replace(chr(127), f"{chr(92)}u007F")


def _clean_toml(text: str, known: set[str]) -> str | None:
    keys = _keys(text)
    if keys is None or not {*keys} <= known:
        return None
    clean = "".join(f"{_quoted(key)} = {_toml(value)}\n" for key, value in keys.items())
    return None if SECRET.search(clean) or TOKEN.search(clean) else clean or "\n"


def _clean_uv(text: str) -> str | None:
    return _clean_toml(text, UV_KEYS)


def _clean_cargo(text: str) -> str | None:
    return _clean_toml(text, CARGO_KEYS)


def _clean_go(text: str) -> str | None:
    rows = [row.partition("=") for row in text.splitlines() if row.strip()]
    is_safe = all(key in GO_KEYS and not TOKEN.search(value) and (MODULES.fullmatch(value) if key in MODULE_KEYS else not SECRET.search(value)) for key, _, value in rows)
    return "".join(f"{key}={value}\n" for key, _, value in rows) or "\n" if is_safe else None


def _git_list(home: Path) -> list[tuple[str, str]]:
    given = os.environ.get("GIT_CONFIG_GLOBAL")
    places = [Path(given)] if given else [_settings(home) / "git" / "config", home / ".gitconfig"]
    return [row for place in places if place.is_file() for row in _rows(place)]


def _git(*words: str) -> str:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return subprocess.run(["git", *words], env=clean, capture_output=True, check=True, timeout=30).stdout.decode(errors="replace")


def _system_settings() -> Path | None:
    try:
        place = Path(_git("var", "GIT_CONFIG_SYSTEM").strip())
    except (OSError, subprocess.SubprocessError):
        place = Path("/etc/gitconfig")
    return place.resolve() if place.is_absolute() and place.is_file() else None


def _rows(place: Path) -> list[tuple[str, str]]:
    if not shutil.which("git"):
        return []
    try:
        said = _git("config", "--file", str(place), "--includes", "--list", "-z")
    except (OSError, subprocess.SubprocessError):
        raise SourceError(f"Git cannot read {place}, so STEER-IT cannot take the passwords out of it for the tool. Look at it with git config --file {place} --list, then start again.") from None
    return [(row.partition("\n")[0], row.partition("\n")[2] if "\n" in row else "true") for row in said.split("\0")[:-1]]


def _git_config(listed: list[tuple[str, str]], signing: Path, asking: Path) -> str:
    own = [("core.askpass", str(asking)), ("core.sshcommand", f"echo '{NO_PASSWORD}' >&2; false"), ("gpg.program", str(signing)), ("gpg.ssh.program", str(signing)), ("gpg.x509.program", str(signing))]
    kept = [(key, value) for key, value in listed if (key, value) in LFS or GIT_KEYS.fullmatch(key) and not TOKEN.search(value) and (key in PLAIN or not SECRET.search(f"{key}={value}"))]
    return "".join(_row(key, value) for key, value in (*kept, *own))


def _row(key: str, value: str) -> str:
    section, _, rest = key.partition(".")
    middle, _, name = rest.rpartition(".")
    inner = middle.replace("\\", "\\\\").replace('"', '\\"')
    text = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'[{section}{f' "{inner}"' if middle else ""}]\n\t{name} = "{text}"\n'
