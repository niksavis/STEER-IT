import os
import re
import subprocess
import time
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
NOT_THERE = "not there"
JOINED = re.compile(rb"([01])\0([0-9a-f]{40,64})\0(?:[0-7]{6} [0-9a-f]{40,64} [123]\t[^\0]+\0)*\0")
OFFLINE = dict(repository.QUIET)
ONLINE = {name: value for name, value in OFFLINE.items() if name != "GIT_ALLOW_PROTOCOL"} | {"GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never", "GCM_INTERACTIVE": "never"}
OPEN_STEPS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer", "BISECT_LOG", "BISECT_START")
NAMED_BY_A_STEP = ("rebase-merge/head-name", "rebase-apply/head-name", "BISECT_START")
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


@dataclass(frozen=True)
class Origin:
    default: str
    tip: str
    branches: dict[str, str]


@dataclass(frozen=True)
class Step:
    commit: str
    tree: str
    moment: int
    parent: str


@dataclass(frozen=True)
class Proof:
    merged: bool
    how: str


def run(place: Path, *words: str, given: bytes | None = None, good: tuple[int, ...] = (0,), online: bool = False, extra: dict[str, str] | None = None, seconds: int = SECONDS) -> subprocess.CompletedProcess[bytes]:
    kept = {name: value for name, value in os.environ.items() if not name.startswith("GIT_") and name != "SSH_ASKPASS"}
    source = {"input": given} if given is not None else {"stdin": subprocess.DEVNULL}
    try:
        done = subprocess.run(["git", "-c", "core.fsmonitor=false", *words], cwd=place, env=kept | (ONLINE if online else OFFLINE) | (extra or {}), capture_output=True, timeout=seconds, start_new_session=True, **source)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {words[0]} gave no answer in {seconds} seconds") from None
    except OSError as error:
        raise GitError(f"git did not start: {error.strerror}") from None
    if done.returncode not in good:
        raise GitError(f"git {words[0]} failed")
    return done


def text(place: Path, *words: str) -> str:
    return os.fsdecode(run(place, *words).stdout).strip()


def common(place: Path) -> Path:
    return Path(text(place, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()


def own(place: Path) -> Path:
    return Path(text(place, "rev-parse", "--absolute-git-dir")).resolve()


def trees(place: Path) -> list[Tree]:
    found = []
    for block in os.fsdecode(run(place, "worktree", "list", "--porcelain", "-z").stdout).split("\0\0"):
        facts = dict(part.partition(" ")[::2] for part in block.strip("\0").split("\0") if part)
        if "worktree" in facts:
            path = Path(facts["worktree"])
            found.append(Tree(path, facts.get("HEAD", ""), facts.get("branch", "").removeprefix(HEADS), facts.get("locked"), "prunable" in facts or not path.is_dir()))
    return found


def branches(place: Path) -> dict[str, str]:
    lines = text(place, "for-each-ref", "--format=%(objectname) %(refname)", HEADS).splitlines()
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
        lines = os.fsdecode(run(place, "ls-remote", "--symref", ORIGIN, "HEAD", HEADS + "*", online=True).stdout).splitlines()
    except GitError as error:
        raise GitError(f"{ORIGIN} gave no answer ({error}), so nothing proves that work is saved") from None
    named = [line.split("\t")[0].removeprefix("ref: ") for line in lines if line.startswith("ref: ") and line.endswith("\tHEAD")]
    tips = {name: tip for tip, _, name in (line.partition("\t") for line in lines if not line.startswith("ref: "))}
    if len(named) != 1 or not named[0].startswith(HEADS) or named[0] not in tips:
        raise GitError(f"{ORIGIN} names no default branch, so nothing proves that work is saved")
    return Origin(named[0].removeprefix(HEADS), tips[named[0]], {name.removeprefix(HEADS): tip for name, tip in tips.items() if name.startswith(HEADS)})


def has(place: Path, commit: str) -> bool:
    return run(place, "cat-file", "-e", f"{commit}^{{commit}}", good=(0, 1, 128)).returncode == 0


def is_ancestor(place: Path, one: str, other: str) -> bool:
    return run(place, "merge-base", "--is-ancestor", one, other, good=(0, 1)).returncode == 0


def holders(place: Path, commit: str, origin: Origin) -> list[str]:
    fetched = set(text(place, "for-each-ref", "--contains", commit, "--format=%(objectname)", f"refs/remotes/{ORIGIN}/").split())
    return sorted(name for name, tip in origin.branches.items() if tip in fetched)


def written(place: Path, commit: str) -> float:
    return float(text(place, "show", "--no-patch", "--format=%ct", commit))


def merged(place: Path, tip: str, default: str, name: str) -> Proof:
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
    own = [line.split() for line in text(place, "rev-list", "--parents", tip, f"^{default}").splitlines()]
    touched = set().union(*_changes(place, [commit for commit, *_ in own]).values())
    if _special(place, b"\0".join([*touched, b""]), tip, default):
        return Proof(False, f"{unmerged}, and a merge rule of Git for one of its files makes a comparison unsafe")
    lacks = _landed(place, own, touched, base, tip, default, name)
    if not lacks:
        return Proof(True, f"its changes are on {name} by a squash or a rebase")
    return Proof(False, unmerged if lacks == NOT_THERE else f"{unmerged}, {lacks}")


def _special(place: Path, paths: bytes, *commits: str) -> bool:
    if run(place, "config", "--get", "merge.default", good=(0, 1)).stdout:
        return True
    return any(attribute(place, "merge", paths, *source) for source in ((), *((f"--source={commit}",) for commit in commits)))


def attribute(place: Path, name: str, paths: bytes, *source: str) -> list[str]:
    found = run(place, "check-attr", *source, "-z", "--stdin", name, given=paths).stdout.split(b"\0")
    return [os.fsdecode(path) for path, value in zip(found[::3], found[2::3], strict=False) if value not in (b"unspecified", b"unset")]


def _landed(place: Path, own: list[list[str]], touched: set[bytes], base: str, tip: str, default: str, name: str) -> str:
    states = list(dict.fromkeys([base, *(parent for _, *parents in own for parent in parents)]))
    history = _history(place, base, default)
    changed = _changes(place, [f"{each.commit} {each.parent}" for each in history])
    steps = [at for at, each in enumerate(history) if (paths := changed.get(each.commit)) and paths <= touched]
    if len(steps) * len(own) + len(states) > MOST_COMPARED:
        return f"and there are too many commits to compare them with {name}"
    with objects_aside(place) as aside:
        lands = _landings(place, aside, history, steps, [tip], len(own))
        if not lands:
            return NOT_THERE
        if _when(place, tip) >= history[min(lands)].moment:
            return f"and its last commit is not older than the squash or rebase that {name} has"
        others = [commit for commit, *_ in own if commit != tip]
        newer = _landings(place, aside, history, [at for at in steps if at < min(lands)], others, len(own))
        last = history[min(lands | newer)]
        if any(tree != last.tree for tree in _joins(place, aside, [f"{state} -- {last.commit} {tip}" for state in states])):
            return f"and it took back or changed something that {name} still has"
    return ""


def _history(place: Path, base: str, default: str) -> list[Step]:
    lines = text(place, "rev-list", "--first-parent", "--format=%H %T %ct %P", "--no-commit-header", default, f"^{base}").splitlines()
    return [Step(commit, tree, int(moment), parents[0]) for commit, tree, moment, *parents in (line.split() for line in lines) if parents]


def _changes(place: Path, commits: list[str]) -> dict[str, set[bytes]]:
    names = {line.split()[0].encode() for line in commits}
    found: dict[str, set[bytes]] = {}
    paths: set[bytes] = set()
    for word in run(place, "diff-tree", "--stdin", "--root", "-m", "-r", "-z", "--name-only", "--no-renames", "--no-ext-diff", given="\n".join([*commits, ""]).encode()).stdout.split(b"\0"):
        if word in names:
            paths = found.setdefault(word.decode(), set())
        elif word:
            paths.add(word)
    return found


def _landings(place: Path, aside: dict[str, str], history: list[Step], steps: list[int], tips: list[str], most: int) -> set[int]:
    asked = [(at, tip) for at in steps for tip in tips]
    trees = _joins(place, aside, [f"{history[at].parent} {tip}" for at, tip in asked])
    return {then for (at, _), tree in zip(asked, trees, strict=True) for then in range(max(0, at + 1 - most), at + 1) if tree == history[then].tree}


def _joins(place: Path, aside: dict[str, str], asked: list[str]) -> list[str]:
    if not asked:
        return []
    out = run(place, "-c", "merge.renormalize=false", "merge-tree", "--stdin", "--no-messages", given="\n".join([*asked, ""]).encode(), extra=aside).stdout
    found = [tree.decode() if clean == b"1" else "" for clean, tree in JOINED.findall(out)]
    if len(found) != len(asked) or JOINED.sub(b"", out):
        raise GitError("git merge-tree gave an answer that STEER-IT cannot read")
    return found


def _when(place: Path, commit: str) -> int:
    return int(text(place, "show", "--no-patch", "--format=%ct", commit))


@contextmanager
def objects_aside(place: Path) -> Iterator[dict[str, str]]:
    objects = str(common(place) / "objects")
    if os.pathsep in objects or objects.startswith('"'):
        raise GitError("the folder name of the repository has a character that Git needs for itself")
    with TemporaryDirectory(prefix="steer-it-clean-") as folder:
        yield {"GIT_OBJECT_DIRECTORY": folder, "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}


def open_step(admin: Path) -> str:
    return next((name for name in OPEN_STEPS if (admin / name).exists()), "")


def named_by_a_step(place: Path) -> set[str]:
    home = common(place)
    found = set()
    for admin in (home, *(home / "worktrees").glob("*")):
        for name in NAMED_BY_A_STEP:
            try:
                found.add((admin / name).read_text(encoding="utf-8").strip().removeprefix(HEADS))
            except (FileNotFoundError, NotADirectoryError):
                continue
    return found


def log_of(place: Path, ref: str) -> list[tuple[str, float, str]]:
    return _log(common(place) / "logs" / ref)


def commits_of(admin: Path) -> list[str]:
    found = []
    for path in (admin / "ORIG_HEAD", admin / "FETCH_HEAD", *_files(admin / "refs")):
        try:
            found += [line.split()[0] for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if COMMIT.match(line)]
        except FileNotFoundError:
            continue
    return found + [commit for path in _files(admin / "logs") for commit, _, _ in _log(path)]


def _files(top: Path) -> list[Path]:
    return [Path(folder, name) for folder, _, names in os.walk(top) for name in names]


def _log(path: Path) -> list[tuple[str, float, str]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    return [_entry(line) for line in lines if line]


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
