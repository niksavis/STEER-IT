import hashlib
import os
import re
import stat
import subprocess
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from steer_it import repository
from steer_it.session import SourceError, visible

ORIGIN = "origin"
COMMIT = re.compile(r"[0-9a-f]{40,64}\b")
HEADS = "refs/heads/"
SECONDS, LONG = 60, 600
MOST_COMPARED = 5000
REQUEST = re.compile(r"refs/(?P<kind>pull|merge-requests)/(?P<number>[0-9]+)/head")
REQUESTS = ("refs/pull/*/head", "refs/merge-requests/*/head")
JOINED = re.compile(rb"([01])\0([0-9a-f]{40,64})\0(?:[0-7]{6} [0-9a-f]{40,64} [123]\t[^\0]+\0)*\0")
OFFLINE = repository.QUIET | {"GIT_GRAFT_FILE": os.devnull}
STRICT = [word for name in ("core.fsmonitor=false", "core.ignoreCase=false", "core.fileMode=true", "core.symlinks=true", "core.trustctime=true", "core.checkStat=default") for word in ("-c", name)]
ONLINE = {name: value for name, value in OFFLINE.items() if name != "GIT_ALLOW_PROTOCOL"} | {"GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never", "GCM_INTERACTIVE": "never"}
OPEN_STEPS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer", "BISECT_LOG", "BISECT_START")
NAMED_BY_A_STEP = ("rebase-merge/head-name", "rebase-apply/head-name", "BISECT_START")
KNOWN = frozenset({"HEAD", "ORIG_HEAD", "FETCH_HEAD", "REBASE_HEAD", "AUTO_MERGE", "COMMIT_EDITMSG", "MERGE_RR", "index", "logs", "refs", "commondir", "gitdir", "locked"})
FILES = {b"100644": False, b"100755": True}
SYMBOLIC, SHORT = b"120000", 40
STEP_MOVES = "rebase-merge/update-refs"
ENDS = re.compile(r"ref: refs/heads/(?P<branch>\S+)|(?P<commit>[0-9a-f]{40}|[0-9a-f]{64})")
OWN_STEPS = ("commit", "cherry-pick", "revert", "am")
OWN_MERGE = "Merge made by"


class GitError(SourceError):
    pass


@dataclass(frozen=True)
class Tree:
    path: Path
    head: str
    branch: str
    locked: str | None
    gone: bool
    lost: bool = False


@dataclass(frozen=True)
class Origin:
    default: str
    tip: str
    branches: frozenset[str]
    requests: dict[str, str]


@dataclass(frozen=True)
class Step:
    commit: str
    tree: str
    parent: str


@dataclass(frozen=True)
class Proof:
    merged: bool
    how: str


def run(place: Path, *words: str, given: bytes | None = None, good: tuple[int, ...] = (0,), online: bool = False, extra: dict[str, str] | None = None, seconds: int = SECONDS) -> subprocess.CompletedProcess[bytes]:
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_") and name != "SSH_ASKPASS"}
    source = {"input": given} if given is not None else {"stdin": subprocess.DEVNULL}
    try:
        done = subprocess.run(["git", *STRICT, *words], cwd=place, env=kept | (ONLINE if online else OFFLINE) | (extra or {}), capture_output=True, timeout=seconds, start_new_session=True, **source)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {words[0]} gave no answer in {seconds} seconds") from None
    except OSError as error:
        raise GitError(f"git did not start: {error.strerror}") from None
    verb = next(word for word in words if word[0] != "-" and "=" not in word)
    if done.returncode not in good:
        raise GitError(f"git {verb} failed")
    said = [row for row in rows(done.stderr) if not row.startswith("hint:")]
    if not online and not done.returncode and said:
        raise GitError(f"git {verb} could not read everything ({visible(said[0])}), so nothing is removed here")
    return done


def text(place: Path, *words: str) -> str:
    return os.fsdecode(run(place, *words).stdout.removesuffix(b"\n"))


def rows(data: bytes) -> list[str]:
    return [os.fsdecode(row) for row in data.split(b"\n") if row]


def common(place: Path) -> Path:
    return Path(text(place, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()


def here(place: Path) -> Path:
    top = place.resolve()
    if text(top, "rev-parse", "--show-cdup"):
        raise GitError("the folder has a .git, but Git answers for a folder above it")
    return Path(os.fsdecode(run(top, "rev-parse", "--path-format=absolute", "--git-common-dir", extra={"GIT_CEILING_DIRECTORIES": str(top.parent)}).stdout.removesuffix(b"\n"))).resolve()


def own(place: Path) -> Path:
    return Path(text(place, "rev-parse", "--absolute-git-dir")).resolve()


def stands_on(place: Path) -> tuple[str, str]:
    return text(place, "rev-parse", "HEAD"), text(place, "rev-parse", "--symbolic-full-name", "HEAD").removeprefix(HEADS)


def trees(place: Path) -> list[Tree]:
    found = []
    for block in os.fsdecode(run(place, "worktree", "list", "--porcelain", "-z").stdout).split("\0\0"):
        facts = dict(part.partition(" ")[::2] for part in block.strip("\0").split("\0") if part)
        if "worktree" in facts:
            path = Path(facts["worktree"])
            found.append(Tree(path, facts.get("HEAD", ""), facts.get("branch", "").removeprefix(HEADS), facts.get("locked"), not path.is_dir(), "prunable" in facts or not (path / ".git").exists()))
    return found


def absent(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def content(path: Path) -> bytes:
    return b"" if absent(path) else path.read_bytes()


def _entries(home: Path) -> list[str]:
    return [] if absent(home / "worktrees") else sorted(os.listdir(home / "worktrees"))


def check_health(place: Path) -> None:
    found = run(place, "fsck", "--connectivity-only", "--no-dangling", "--no-progress", good=tuple(range(256)))
    said = [row for row in rows(found.stderr) + rows(found.stdout) if not row.startswith("hint:")]
    if said or found.returncode:
        raise GitError(f"git fsck reports damage ({visible(said[0]) if said else f'exit code {found.returncode}'}), so nothing is removed here")


def check_entries(place: Path, trees: list[Tree]) -> None:
    home = common(place)
    if any(rows(run(place, "for-each-ref", "--format=%(symref)", HEADS).stdout)):
        raise GitError("one of its branches is only another name for a branch, so nothing is removed here")
    listed = Counter((tree.path.resolve(), tree.branch or tree.head) for tree in trees[1:])
    for name in _entries(home):
        entry = _named(home, home / "worktrees" / name)
        if not listed[entry]:
            raise GitError(f"the entry {visible(name)} in the worktrees folder of Git is broken or has a form that STEER-IT does not know, so nothing is removed here")
        listed[entry] -= 1
    if listed.total():
        raise GitError("Git lists a worktree that has no entry in its worktrees folder, so nothing is removed here")


def _named(home: Path, admin: Path) -> tuple[Path, str] | None:
    try:
        link, head, up = (os.fsdecode((admin / name).read_bytes()).removesuffix("\n") for name in ("gitdir", "HEAD", "commondir"))
        if not up or (admin / up).resolve() != home or Path(link).name != ".git" or (end := ENDS.fullmatch(head)) is None:
            return None
        return (admin / link).parent.resolve(), end["branch"] or end["commit"]
    except (OSError, ValueError):
        return None


def branches(place: Path) -> dict[str, str]:
    lines = rows(run(place, "for-each-ref", "--format=%(objectname) %(refname)", HEADS).stdout)
    listed = {name.removeprefix(HEADS): tip for tip, _, name in (line.partition(" ") for line in lines)}
    home = common(place) / HEADS
    if not stat.S_ISDIR(home.lstat().st_mode):
        raise GitError("the folder of its branches is a link or a file, so nothing is removed here")
    for path in _files(home):
        name = str(path.relative_to(home))
        if name.endswith(".lock"):
            continue
        said = "" if path.is_symlink() else os.fsdecode(path.read_bytes()).strip()
        if name not in listed or said != listed[name] and not said.startswith("ref: "):
            raise GitError(f"the file of its branch {visible(name)} does not say what Git lists, so nothing is removed here")
    return listed


def fetch(place: Path) -> None:
    if ORIGIN not in text(place, "remote").split("\n"):
        return
    try:
        run(place, "-c", "maintenance.auto=false", "fetch", "--quiet", "--no-write-fetch-head", "--no-recurse-submodules", ORIGIN, online=True, seconds=LONG)
    except GitError as error:
        raise GitError(f"{ORIGIN} gave no answer ({error}), so nothing proves that work is saved") from None


def origin(place: Path) -> Origin:
    if ORIGIN not in text(place, "remote").split("\n"):
        raise GitError(f"it has no remote named {ORIGIN}, so nothing proves that work is saved")
    try:
        lines = rows(run(place, "ls-remote", "--symref", ORIGIN, "HEAD", HEADS + "*", *REQUESTS, online=True).stdout)
    except GitError as error:
        raise GitError(f"{ORIGIN} gave no answer ({error}), so nothing proves that work is saved") from None
    named = [line.split("\t")[0].removeprefix("ref: ") for line in lines if line.startswith("ref: ") and line.endswith("\tHEAD")]
    tips = {name: tip for tip, _, name in (line.partition("\t") for line in lines if not line.startswith("ref: "))}
    if len(named) != 1 or not named[0].startswith(HEADS) or named[0] not in tips:
        raise GitError(f"{ORIGIN} names no default branch, so nothing proves that work is saved")
    requests = {tip: f"{'pull' if found['kind'] == 'pull' else 'merge'} request {found['number']}" for name, tip in tips.items() if (found := REQUEST.fullmatch(name))}
    return Origin(named[0].removeprefix(HEADS), tips[named[0]], frozenset(name.removeprefix(HEADS) for name in tips if name.startswith(HEADS)), requests)


def has(place: Path, commit: str) -> bool:
    return run(place, "cat-file", "-e", f"{commit}^{{commit}}", good=(0, 1, 128)).returncode == 0


def is_ancestor(place: Path, one: str, other: str) -> bool:
    return run(place, "merge-base", "--is-ancestor", one, other, good=(0, 1)).returncode == 0


def merged(place: Path, tip: str, default: str, origin: Origin) -> Proof:
    name = origin.default
    if is_ancestor(place, tip, default):
        return Proof(True, f"merged into {name}")
    base = os.fsdecode(run(place, "merge-base", tip, default, good=(0, 1)).stdout).strip()
    if not base:
        return Proof(False, f"it shares no commit with {name} of {ORIGIN}")
    paths = run(place, "diff", "--name-only", "--no-renames", "--no-ext-diff", "-z", base, tip).stdout
    ahead = text(place, "rev-list", "--count", f"{default}..{tip}")
    unmerged = f"{ahead} of its commits {'is' if ahead == '1' else 'are'} not on {name} of {ORIGIN}"
    if not paths:
        return Proof(False, f"{unmerged}, and together they change nothing, so no comparison can prove them")
    if _special(place, paths, tip, default):
        return Proof(False, f"{unmerged}, and a merge rule of Git for one of its files makes a comparison unsafe")
    steps = _steps(place, base, default, set(paths.split(b"\0")) - {b""})
    if len(steps) > MOST_COMPARED:
        return Proof(False, f"{unmerged}, and there are too many commits to compare them with {name}")
    if not _adds_nothing(place, tip, steps):
        return Proof(False, unmerged)
    if tip not in origin.requests:
        return Proof(False, f"{unmerged}. Its changes seem to be there by a squash or a rebase, but no pull request of {ORIGIN} has its last commit as its head")
    return Proof(True, f"its changes are on {name} by a squash or a rebase, and {origin.requests[tip]} of {ORIGIN} holds its last commit")


def _special(place: Path, paths: bytes, *commits: str) -> bool:
    if run(place, "config", "--get", "merge.default", good=(0, 1)).stdout:
        return True
    return any(attribute(place, "merge", paths, *source) for source in ((), *((f"--source={commit}",) for commit in commits)))


def attribute(place: Path, name: str, paths: bytes, *source: str) -> list[str]:
    found = run(place, "check-attr", *source, "-z", "--stdin", name, given=paths).stdout.split(b"\0")
    return [os.fsdecode(path) for path, value in zip(found[::3], found[2::3], strict=False) if value not in (b"unspecified", b"unset")]


def _steps(place: Path, base: str, default: str, paths: set[bytes]) -> list[Step]:
    lines = rows(run(place, "rev-list", "--first-parent", "--format=%H %T %P", "--no-commit-header", default, f"^{base}").stdout)
    steps = [Step(commit, tree, parents[0]) for commit, tree, *parents in (line.split() for line in lines) if parents]
    changed = _changes(place, [f"{each.commit} {each.parent}" for each in steps])
    return [each for each in steps if paths & changed.get(each.commit, set())]


def _changes(place: Path, commits: list[str]) -> dict[str, set[bytes]]:
    names = {line.split()[0].encode() for line in commits}
    found: dict[str, set[bytes]] = {}
    paths: set[bytes] = set()
    for word in run(place, "diff-tree", "--stdin", "-r", "-z", "--name-only", "--no-renames", "--no-ext-diff", given="\n".join([*commits, ""]).encode()).stdout.split(b"\0"):
        if word in names:
            paths = found.setdefault(word.decode(), set())
        elif word:
            paths.add(word)
    return found


def _adds_nothing(place: Path, tip: str, steps: list[Step]) -> bool:
    if not steps:
        return False
    with objects_aside(place) as aside:
        out = run(place, "-c", "merge.renormalize=false", "merge-tree", "--stdin", "--no-messages", given="".join(f"{each.commit} {tip}\n" for each in steps).encode(), extra=aside).stdout
    found = [tree.decode() if clean == b"1" else "" for clean, tree in JOINED.findall(out)]
    if len(found) != len(steps) or JOINED.sub(b"", out):
        raise GitError("git merge-tree gave an answer that STEER-IT cannot read")
    return any(tree == each.tree for tree, each in zip(found, steps, strict=True))


@contextmanager
def objects_aside(place: Path) -> Iterator[dict[str, str]]:
    objects = str(common(place) / "objects")
    if os.pathsep in objects or objects.startswith('"'):
        raise GitError("the folder name of the repository has a character that Git needs for itself")
    with TemporaryDirectory(prefix="steer-it-clean-") as folder:
        yield {"GIT_OBJECT_DIRECTORY": folder, "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}


def compared(place: Path) -> list[str]:
    files, changed = [], []
    for entry in run(place, "ls-tree", "-r", "-z", "--full-tree", "HEAD").stdout.split(b"\0"):
        if entry:
            facts, _, path = entry.partition(b"\t")
            mode, _, name = facts.split()
            whole = place / os.fsdecode(path)
            if mode in FILES and not absent(whole) and stat.S_ISREG(about := whole.lstat().st_mode) and bool(about & stat.S_IXUSR) == FILES[mode]:
                files.append((path, name))
            elif mode != SYMBOLIC or absent(whole) or not whole.is_symlink() or _blob(os.fsencode(whole.readlink()), len(name)) != name:
                changed.append(path)
    if hard := [path for path, _ in files if b"\n" in path or path.startswith(b'"') or path.endswith(b"\r")]:
        raise GitError(f"the name of {visible(os.fsdecode(hard[0]))} has a character that Git needs for itself")
    now = run(place, "hash-object", "--stdin-paths", given=b"".join(path + b"\n" for path, _ in files)).stdout.split() if files else []
    if len(now) != len(files):
        raise GitError("git hash-object gave an answer that STEER-IT cannot read")
    return [os.fsdecode(path) for path in [*changed, *(path for (path, name), found in zip(files, now, strict=True) if name != found)]]


def _blob(data: bytes, length: int) -> bytes:
    kind = hashlib.sha1 if length == SHORT else hashlib.sha256
    return kind(b"blob %d\0" % len(data) + data).hexdigest().encode()


def strange(place: Path, admin: Path) -> str:
    for path in _files(admin / "refs"):
        named = os.fsdecode(path.read_bytes()).strip()
        if not COMMIT.fullmatch(named) or run(place, "cat-file", "-t", named, good=(0, 128)).stdout != b"commit\n":
            return str(path.relative_to(admin))
    for path in _files(admin / "logs"):
        if not all(len(words := line.split()) > 1 and COMMIT.fullmatch(words[0]) and COMMIT.fullmatch(words[1]) for line in rows(path.read_bytes())):
            return str(path.relative_to(admin))
    return ""


def open_step(admin: Path) -> str:
    names = os.listdir(admin)
    return next((name for name in OPEN_STEPS if name in names), "")


def unknown(admin: Path) -> str:
    return next((name for name in sorted(os.listdir(admin)) if name not in KNOWN), "")


def named_by_a_step(place: Path) -> set[str]:
    home = common(place)
    found = set()
    for admin in (home, *(entry for name in _entries(home) if (entry := home / "worktrees" / name).is_dir())):
        found |= {os.fsdecode(content(admin / name).strip()).removeprefix(HEADS) for name in NAMED_BY_A_STEP if (admin / name).parent.is_dir()}
        found |= {line.removeprefix(HEADS) for line in (rows(content(admin / STEP_MOVES)) if (admin / STEP_MOVES).parent.is_dir() else []) if line.startswith(HEADS)}
    return found - {""}


def log_of(place: Path, ref: str) -> list[tuple[str, float, str]]:
    return _log(common(place) / "logs" / ref)


def commits_in(place: Path, ref: str) -> list[str]:
    return _both(common(place) / "logs" / ref)


def commits_of(admin: Path) -> list[str]:
    found = []
    for path in (admin / "ORIG_HEAD", admin / "FETCH_HEAD", admin / "REBASE_HEAD", *_files(admin / "refs")):
        lines = rows(content(path))
        if not all(COMMIT.match(line) for line in lines) or not lines and path.name != "FETCH_HEAD" and not absent(path):
            raise GitError(f"{path.name} in its Git folder cannot be read")
        found += [line.split()[0] for line in lines]
    if not _both(admin / "logs" / "HEAD"):
        raise GitError("Git kept no history of its folder, so STEER-IT cannot see if work was dropped there")
    return found + [commit for path in _files(admin / "logs") for commit in _both(path)]


def _files(top: Path) -> list[Path]:
    if absent(top):
        return []
    found = []
    for folder, below, names in os.walk(top, onerror=_not_read):
        if linked := next((name for name in below if Path(folder, name).is_symlink()), ""):
            raise GitError(f"{visible(linked)} in the Git folder is a link, and STEER-IT does not follow it")
        found += [Path(folder, name) for name in names]
    return found


def _not_read(error: OSError) -> None:
    raise error


def _log(path: Path) -> list[tuple[str, float, str]]:
    return [_entry(line) for line in rows(content(path))]


def _both(path: Path) -> list[str]:
    return [word for line in rows(content(path)) for word in _pair(line)]


def _pair(line: str) -> list[str]:
    words = line.split()[:2]
    if len(words) != 2 or not all(COMMIT.fullmatch(word) for word in words):
        raise GitError("the history of a branch in the Git folder cannot be read")
    return words


def _entry(line: str) -> tuple[str, float, str]:
    head, _, message = line.partition("\t")
    words = head.split()
    try:
        return _pair(line)[1], float(words[-2]), message
    except (IndexError, ValueError):
        raise GitError("the history of a branch in the Git folder cannot be read") from None


def is_own(message: str) -> bool:
    return message.partition(":")[0].split(" ")[0] in OWN_STEPS or OWN_MERGE in message


def last_touch(admin: Path) -> float:
    return max((path.stat().st_mtime for name in ("HEAD", "logs/HEAD", "index") if not absent(path := admin / name)), default=0.0)


def only_here(place: Path, tips: list[str], default: str) -> list[str]:
    known = [tip for tip in dict.fromkeys(tips) if tip.strip("0")]
    if lost := next((tip for tip in known if not has(place, tip)), ""):
        raise GitError(f"Git cannot read the commit {lost[:12]} in its history, so STEER-IT cannot save it")
    if not known:
        return []
    return os.fsdecode(run(place, "rev-list", "--stdin", given="\n".join([*known, f"^{default}", ""]).encode()).stdout).split()


def weight(place: Path, tip: str, default: str) -> int:
    return int(text(place, "rev-list", "--objects", "--disk-usage", tip, f"^{default}"))


def ago(moment: float, now: float | None = None) -> str:
    minutes = max(0, int(((now if now is not None else time.time()) - moment) // 60))
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


def shown(path: str) -> str:
    return visible(path)
