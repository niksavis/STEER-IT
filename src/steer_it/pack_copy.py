import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from steer_it.session import SourceError

SOURCE = Path(__file__).with_name("pack")
CHECKOUT = Path(__file__).resolve().parents[2]
MANIFEST = "manifest.json"
LICENCES = ("LICENSE", "THIRD_PARTY_NOTICES.md")
SKILL = "SKILL.md"
LARGEST = 200_000
LONGEST = 500
ABOUT = {"name": "steer-it", "description": "Skills and agents that STEER-IT brings to a session", "author": {"name": "STEER-IT"}}
VARIABLE = re.escape("$" + "{CLAUDE_SKILL_DIR}")
PLACE = r"((?:/+(?:\.\.|\.(?=/)|[\w.-]*\w))*)"
FILLED = re.compile(VARIABLE + PLACE)
UNFILLED = re.compile(r"\$(?:env:)?\{?!?\w*_(?:DIR|ROOT)\w*\}?|\$?\{?\b(?:CLAUDE|COPILOT)_(?:SKILL|PLUGIN|PROJECT)_\w+\}?")
BASICLY = re.compile(r"\$\(\s*basicly\b|\.basicly\b|\bbasicly(?:\s+[\w\"'$<>\[{\\|&;-]|[`;|&-])|(?:-m|\buvx|\buv\s+run)\b[^\n]{0,200}?\bbasicly\b|[\[(,=]\s*[\"']basicly[\"']")
LINK = re.compile(r"\]\(\s*<?([^)\s>]+)|^[ \t>]*\[(?!\^)[^\]\n]+\]:\s*<?([^\s>]+)|\b(?:href|src)\s*=\s*[\"']([^\"'\s>]+)|<\w[^>]*?\s(?:href|src)=([^\"'\s>]+)", re.MULTILINE)
GOES_ON = re.compile(r"(?!/*[\"'`]*\]?[.,:]?[\"'`]*(?:[\s)|&;<>]|\Z))|(?:<[^>\n]*>|[^\s<)`])*/[\"']*\.[\"']*\.(?![\w.])")
ELSEWHERE = re.compile(r"[a-z][a-z0-9+.-]*:|#", re.IGNORECASE)
HEAD = re.compile(r"\A[^\w\n-]?---[ \t]*\n(.*?)^---[ \t]*$", re.DOTALL | re.MULTILINE)
NEEDS = re.compile(r"^[\"']?skills[\"']?[ \t]*:(.*(?:\n(?![^\s#-]).*)*)", re.MULTILINE)
REMARK = re.compile(r"(?:^|\s)#.*")
UNNAMED = re.compile(r"[^\w@%+=:,./-]")
BROKEN = "this copy of STEER-IT holds no complete set of its skills. Install STEER-IT again"


@dataclass(frozen=True)
class Tool:
    plugin: str
    agents: str
    fills_in: bool
    head: Mapping[str, str] = field(default_factory=dict[str, str])


TOOLS = {
    "claude": Tool(".claude-plugin/plugin.json", "agents", True),
    "copilot": Tool("plugin.json", "com.github.copilot/agents", False, {"$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"}),
}


def make(tool: str, folder: Path, skills_out: Collection[str] = (), agents_out: Collection[str] = (), source: Path = SOURCE) -> str:
    if not folder.is_absolute() or os.path.normpath(folder) != str(folder) or UNNAMED.search(str(folder)):
        raise SourceError(f"the skills of STEER-IT need a full path without a space, a quote mark or another sign that a shell reads, not {str(folder)!r}")
    files = _contents(tool, folder, set(skills_out), set(agents_out), source)
    if found := _rules(files):
        raise SourceError(f"the skills of STEER-IT break a rule: {'; '.join(found)}")
    digest = _sum(files[MANIFEST])
    if not os.path.lexists(folder):
        _write(folder, files)
    if found := faults(folder, digest):
        raise SourceError(f"{folder} is not the copy that STEER-IT makes there: {'; '.join(found)}")
    return digest


def faults(folder: Path, digest: str) -> list[str]:
    return [line if line.isprintable() else ascii(line) for line in _faults(folder, digest)]


def _faults(folder: Path, digest: str) -> list[str]:
    if folder.is_symlink():
        return [f"{folder}: a link"]
    data, why = _file(folder / MANIFEST)
    if why or _sum(data) != digest:
        return [f"{MANIFEST}: {why or 'changed'}"]
    manifest = json.loads(data)
    if manifest["folder"] != str(folder):
        return [f"{folder}: this copy was made for {manifest['folder']}"]
    wanted = manifest["files"]
    files, found = _read(folder, wanted)
    found |= {name: f"{name}: missing" for name in wanted if name not in files and name not in found}
    found |= {name: f"{name}: changed" for name, held in files.items() if _sum(held) != wanted[name]}
    return [found[name] for name in sorted(found)] or _rules({**files, MANIFEST: data})


def inside(name: str) -> bool:
    return os.path.normpath(name) == name and not name.startswith(("/", ".."))


def _sum(data: bytes) -> str:
    return sha256(data).hexdigest()


def _json(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def _source(source: Path) -> tuple[str, dict[str, bytes]]:
    try:
        manifest = json.loads((source / MANIFEST).read_bytes())
        if not all(map(inside, manifest["files"])):
            raise SourceError(BROKEN)
        files = {name: _kept(source, name).read_bytes() for name in manifest["files"]}
        if any(_sum(data) != manifest["files"][name] for name, data in files.items()):
            raise SourceError(BROKEN)
        return manifest["basicly"], files
    except OSError, ValueError, KeyError, TypeError:
        raise SourceError(BROKEN) from None


def _kept(source: Path, name: str) -> Path:
    path = source / name
    return CHECKOUT / name if name == LICENCES[0] and not path.exists() else path


def _contents(tool: str, folder: Path, skills_out: set[str], agents_out: set[str], source: Path) -> dict[str, bytes]:
    shape, own = TOOLS[tool], f"agents/{tool}/"
    version, held = _source(source)
    agents = {name.removeprefix(own).removesuffix(".md"): data for name, data in held.items() if name.startswith(own)}
    if unknown := sorted(skills_out - _skills(held)) + sorted(agents_out - agents.keys()):
        raise SourceError(f"the skills of STEER-IT hold no {', '.join(unknown)}")
    left_out = {f"skills/{name}/{SKILL}" for name in skills_out}
    files = {name: _placed(name, data, folder, shape) for name, data in held.items() if name.startswith("skills/") and name not in left_out}
    files |= {f"{shape.agents}/{name}.md": data for name, data in agents.items() if name not in agents_out}
    files |= {name: held[name] for name in LICENCES if name in held}
    files[shape.plugin] = _json({**shape.head, **ABOUT, "version": version})
    without = {"skills": sorted(skills_out), "agents": sorted(agents_out)}
    sums = {name: _sum(files[name]) for name in sorted(files)}
    files[MANIFEST] = _json({"basicly": version, "tool": tool, "folder": str(folder), "without": without, "files": sums})
    return files


def _skills(names: Collection[str]) -> set[str]:
    return {name.split("/")[1] for name in names if name.startswith("skills/")}


def _skill_file(name: str) -> bool:
    return name.startswith("skills/") and name.count("/") == 2 and name.endswith(f"/{SKILL}")


def _placed(name: str, data: bytes, folder: Path, shape: Tool) -> bytes:
    if not name.endswith(".md") or (shape.fills_in and _skill_file(name)):
        return data
    home = "/".join(name.split("/")[:2])
    text = data.decode(errors="surrogateescape")

    def full(found: re.Match[str]) -> str:
        place = os.path.normpath(f"{home}{found[1]}")
        return f"{folder}/{place if inside(place) else home + found[1]}"

    return FILLED.sub(full, text).encode(errors="surrogateescape")


def _write(folder: Path, files: Mapping[str, bytes]) -> None:
    made = None
    try:
        folder.parent.mkdir(parents=True, exist_ok=True)
        made = Path(tempfile.mkdtemp(prefix=f".{folder.name}-", dir=folder.parent))
        for name, data in files.items():
            (made / name).parent.mkdir(parents=True, exist_ok=True)
            (made / name).write_bytes(data)
        made.rename(folder)
    except OSError as error:
        if not os.path.lexists(folder):
            raise SourceError(f"cannot write the skills of STEER-IT to {folder}: {error.strerror or type(error).__name__}") from None
    finally:
        if made:
            shutil.rmtree(made, ignore_errors=True)


def _file(path: Path) -> tuple[bytes, str]:
    try:
        about = path.lstat()
        if stat.S_ISLNK(about.st_mode):
            return b"", "a link"
        if not stat.S_ISREG(about.st_mode):
            return b"", "no file"
        return (b"", "changed") if about.st_size > LARGEST else (path.read_bytes(), "")
    except FileNotFoundError:
        return b"", "missing"
    except OSError as error:
        return b"", error.strerror or type(error).__name__


def _read(folder: Path, wanted: Collection[str]) -> tuple[dict[str, bytes], dict[str, str]]:
    files, strange = dict[str, bytes](), dict[str, str]()
    homes = {str(home) for name in wanted for home in [Path(name), *Path(name).parents]}

    def lost(error: OSError) -> None:
        name = Path(error.filename).relative_to(folder).as_posix()
        strange[name] = f"{name}: {error.strerror or type(error).__name__}"

    for place, folders, names in folder.walk(on_error=lost):
        home = place.relative_to(folder).as_posix()
        if not folders and not names and home not in homes:
            strange[home] = f"{home}: added"
        for path in (place / name for name in [*folders, *names]):
            name = path.relative_to(folder).as_posix()
            if name == MANIFEST or (path.is_dir() and not path.is_symlink()):
                continue
            data, why = _file(path) if name in wanted else (b"", "a link" if path.is_symlink() else "added")
            if why:
                strange[name] = f"{name}: {why}"
            else:
                files[name] = data
    return files, strange


def _rules(files: Mapping[str, bytes]) -> list[str]:
    manifest = json.loads(files[MANIFEST])
    shape, folder = TOOLS[manifest["tool"]], manifest["folder"]
    skills = _skills(files) | {*manifest["without"]["skills"]}
    found = [f"{name}: missing" for name in LICENCES if name not in files]
    if (size := sum(map(len, files.values()))) > LARGEST:
        found.append(f"{size} bytes in all files, and {LARGEST} are allowed")
    for name in sorted({*files} - {*LICENCES, MANIFEST}):
        try:
            text = files[name].decode()
        except UnicodeDecodeError:
            found.append(f"{name}: no text")
            continue
        if _skill_file(name) and (lines := len(text.splitlines())) > LONGEST:
            found.append(f"{name}: {lines} lines, and {LONGEST} are allowed")
        told = [*_words(name, text, folder, shape), *_paths(name, text, folder, shape, files)]
        if name.startswith(f"{shape.agents}/"):
            told += [(1, f"needs the skill {skill}, which is not here") for skill in _needed(text) if skill not in skills]
        found += [f"{name}:{line}: {why}" for line, why in sorted(told)]
    return found


def _words(name: str, text: str, folder: str, shape: Tool) -> Iterator[tuple[int, str]]:
    bare = text.replace(folder, "")
    for match in BASICLY.finditer(bare):
        yield _line(bare, match), f"needs basicly: {' '.join(match[0].split())}"
    if shape.fills_in and _skill_file(name):
        bare = FILLED.sub("", bare)
    for match in UNFILLED.finditer(bare):
        yield _line(bare, match), f"{match[0]} is a variable that nothing fills in"


def _paths(name: str, text: str, folder: str, shape: Tool, files: Collection[str]) -> Iterator[tuple[int, str]]:
    home = "/".join(name.split("/")[:2])
    named = [(match, match[1]) for match in re.finditer(re.escape(folder) + PLACE, text)]
    if shape.fills_in and _skill_file(name):
        named += [(match, f"/{home}{match[1]}") for match in FILLED.finditer(text)]
    places = [match for match, _ in named]
    if name.endswith(".md"):
        links = [(match, match[match.lastindex or 0]) for match in LINK.finditer(text)]
        named += [(match, f"/{os.path.dirname(name)}/{link.partition('#')[0]}") for match, link in links if not ELSEWHERE.match(link)]
    for match, place in named:
        target = os.path.normpath(place.lstrip("/") or ".")
        if target != "." and not inside(target):
            yield _line(text, match), f"{target} is outside the copy"
        elif target != "." and target not in files and not any(held.startswith(f"{target}/") for held in files):
            yield _line(text, match), f"no file {target}"
    for match in places:
        if GOES_ON.match(text, match.end()):
            yield _line(text, match), f"this check cannot check a path that goes on after {match[0]}"


def _line(text: str, match: re.Match[str]) -> int:
    return text.count("\n", 0, match.start() + len(match[0]) - len(match[0].lstrip())) + 1


def _needed(text: str) -> list[str]:
    head = HEAD.search(text.replace("\r\n", "\n"))
    named = NEEDS.search(head[1]) if head else None
    return re.findall(r"[\w:][\w:-]*", REMARK.sub("", named[1])) if named else []
