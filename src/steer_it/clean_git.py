import os
import re
import subprocess
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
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
    branches: dict[str, str]
    requests: dict[str, str]


@dataclass(frozen=True)
class Step:
    commit: str
    tree: str
    parent: str


@dataclass(frozen=True)
class Holder:
    name: str
    request: str = ""


@dataclass(frozen=True)
class Proof:
    merged: bool
    how: str


def run(place: Path, *words: str, given: bytes | None = None, good: tuple[int, ...] = (0,), online: bool = False, extra: dict[str, str] | None = None, silent: bool = False, seconds: int = SECONDS) -> subprocess.CompletedProcess[bytes]:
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
    if silent and done.stderr:
        raise GitError(f"git {verb} could not read everything ({visible(os.fsdecode(done.stderr.splitlines()[0]))}), so nothing is removed here")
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
    name = text(place, "rev-parse", "--symbolic-full-name", "HEAD")
    return text(place, "rev-parse", "HEAD"), "" if name == "HEAD" else name.removeprefix(HEADS)


def trees(place: Path) -> list[Tree]:
    found = []
    for block in os.fsdecode(run(place, "worktree", "list", "--porcelain", "-z", silent=True).stdout).split("\0\0"):
        facts = dict(part.partition(" ")[::2] for part in block.strip("\0").split("\0") if part)
        if "worktree" in facts:
            path = Path(facts["worktree"])
            found.append(Tree(path, facts.get("HEAD", ""), facts.get("branch", "").removeprefix(HEADS), facts.get("locked"), not path.is_dir(), "prunable" in facts or not (path / ".git").exists()))
    return found


def check_entries(place: Path, trees: list[Tree]) -> None:
    home = common(place)
    listed = Counter((tree.path.resolve(), tree.branch or tree.head) for tree in trees[1:])
    try:
        names = sorted(os.listdir(home / "worktrees"))
    except FileNotFoundError:
        names = []
    for name in names:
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
    lines = rows(run(place, "for-each-ref", "--format=%(objectname) %(refname)", HEADS, silent=True).stdout)
    return {name.removeprefix(HEADS): tip for tip, _, name in (line.partition(" ") for line in lines)}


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
    return Origin(named[0].removeprefix(HEADS), tips[named[0]], {name.removeprefix(HEADS): tip for name, tip in tips.items() if name.startswith(HEADS)}, requests)


def has(place: Path, commit: str) -> bool:
    return run(place, "cat-file", "-e", f"{commit}^{{commit}}", good=(0, 1, 128)).returncode == 0


def is_ancestor(place: Path, one: str, other: str) -> bool:
    return run(place, "merge-base", "--is-ancestor", one, other, good=(0, 1)).returncode == 0


def holders(place: Path, commit: str, origin: Origin, below: bool) -> list[Holder]:
    fetched = set(text(place, "for-each-ref", "--contains", commit, "--format=%(objectname)", f"refs/remotes/{ORIGIN}/").split())
    found = [Holder(name) for name in sorted(origin.branches) if origin.branches[name] in fetched]
    tips = [commit]
    if below and origin.requests:
        tips += os.fsdecode(run(place, "rev-list", "--ancestry-path", "--ignore-missing", "--stdin", given="\n".join([*origin.requests, f"^{commit}", ""]).encode()).stdout).split()
    return found + [Holder(name, f"refs/{'pull' if name.startswith('pull') else 'merge-requests'}/{name.rpartition(' ')[2]}/head") for tip in tips if (name := origin.requests.get(tip))]


def written(place: Path, commit: str) -> float:
    return float(text(place, "show", "--no-patch", "--format=%ct", commit))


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
    with TemporaryDirectory(prefix="steer-it-clean-") as folder:
        fresh = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        run(place, "read-tree", "HEAD", extra=fresh)
        found = run(place, "-c", "status.renames=false", "status", "--porcelain", "-z", "--untracked-files=no", "--ignore-submodules=none", extra=fresh).stdout
    return [os.fsdecode(entry[3:]) for entry in found.split(b"\0") if entry]


def strange(place: Path, admin: Path) -> str:
    for path in _files(admin / "refs"):
        named = os.fsdecode(path.read_bytes()).strip()
        if not COMMIT.fullmatch(named) or text(place, "cat-file", "-t", named) != "commit":
            return str(path.relative_to(admin))
    for path in _files(admin / "logs"):
        if not all(len(words := line.split()) > 1 and COMMIT.fullmatch(words[0]) and COMMIT.fullmatch(words[1]) for line in rows(path.read_bytes())):
            return str(path.relative_to(admin))
    return ""


def open_step(admin: Path) -> str:
    return next((name for name in OPEN_STEPS if (admin / name).exists()), "")


def unknown(admin: Path) -> str:
    return next((name for name in sorted(os.listdir(admin)) if name not in KNOWN), "")


def named_by_a_step(place: Path) -> set[str]:
    home = common(place)
    found = set()
    for admin in (home, *(home / "worktrees").glob("*")):
        for name in NAMED_BY_A_STEP:
            try:
                found.add(os.fsdecode((admin / name).read_bytes().strip()).removeprefix(HEADS))
            except (FileNotFoundError, NotADirectoryError):
                continue
        with suppress(FileNotFoundError, NotADirectoryError):
            found |= {line.removeprefix(HEADS) for line in rows((admin / STEP_MOVES).read_bytes()) if line.startswith(HEADS)}
    return found


def log_of(place: Path, ref: str) -> list[tuple[str, float, str]]:
    return _log(common(place) / "logs" / ref)


def commits_in(place: Path, ref: str) -> list[str]:
    return _both(common(place) / "logs" / ref)


def commits_of(admin: Path) -> list[str]:
    found = []
    for path in (admin / "ORIG_HEAD", admin / "FETCH_HEAD", admin / "REBASE_HEAD", *_files(admin / "refs")):
        try:
            found += [line.split()[0] for line in rows(path.read_bytes()) if COMMIT.match(line)]
        except FileNotFoundError:
            continue
    return found + [commit for path in _files(admin / "logs") for commit in _both(path)]


def _files(top: Path) -> list[Path]:
    return [Path(folder, name) for folder, _, names in os.walk(top) for name in names]


def _log(path: Path) -> list[tuple[str, float, str]]:
    try:
        lines = rows(path.read_bytes())
    except FileNotFoundError:
        return []
    return [_entry(line) for line in lines]


def _both(path: Path) -> list[str]:
    try:
        lines = rows(path.read_bytes())
    except FileNotFoundError:
        return []
    return [word for line in lines for word in line.split()[:2] if COMMIT.fullmatch(word)]


def _entry(line: str) -> tuple[str, float, str]:
    head, _, message = line.partition("\t")
    words = head.split()
    try:
        return words[1], float(words[-2]), message
    except (IndexError, ValueError):
        raise GitError("the history of a branch in the Git folder cannot be read") from None


def is_own(message: str) -> bool:
    return message.partition(":")[0].split(" ")[0] in OWN_STEPS or OWN_MERGE in message


def last_touch(admin: Path) -> float:
    times = [0.0]
    for name in ("HEAD", "logs/HEAD", "index"):
        try:
            times.append((admin / name).stat().st_mtime)
        except FileNotFoundError:
            continue
    return max(times)


def only_here(place: Path, tips: list[str], *held: str) -> list[str]:
    known = [tip for tip in dict.fromkeys(tips) if tip.strip("0") and has(place, tip)]
    if not known:
        return []
    return os.fsdecode(run(place, "rev-list", "--stdin", given="\n".join([*known, *(f"^{commit}" for commit in held), ""]).encode()).stdout).split()


def weight(place: Path, tip: str, default: str) -> int:
    return int(text(place, "rev-list", "--objects", "--disk-usage", tip, f"^{default}"))


def ago(moment: float, now: float | None = None) -> str:
    minutes = max(0, int(((now if now is not None else time.time()) - moment) // 60))
    if minutes < 120:
        return f"{minutes} min"
    return f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"


def shown(path: str) -> str:
    return visible(path)
