import json
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from steer_it import clean_files, clean_git, clean_github, clean_use, resolver
from steer_it.clean_files import Files, Unproved
from steer_it.clean_git import GitError, Origin, Tree
from steer_it.session import SourceError, visible

JSON_VERSION = 1
QUIET_SECONDS = 300
UNKNOWN = "it has a form that STEER-IT does not know"
UNUSED_SECONDS = 86400
REMOVE, KEEP = "remove", "keep"
WORKTREE, BRANCH = "worktree", "branch"
ONLY_LISTS = "this version of steer clean only lists what it would remove. Run: steer clean --dry-run"
NOWHERE = "this folder is in no workspace and in no Git repository. Go to one of them, then run: steer clean --dry-run"
OPEN = "a rebase or a bisect that is open in this repository uses this branch"
KILOBYTE = 1000
MEGABYTE, GIGABYTE = 1_000_000, 1_000_000_000


@dataclass(frozen=True)
class Item:
    repository: str
    kind: str
    name: str
    path: str
    branch: str
    tip: str
    size: int | None
    action: str
    reason: str
    saves: str = ""


@dataclass(frozen=True)
class Repository:
    name: str
    place: Path
    trees: tuple[Tree, ...]
    origin: Origin
    known: str
    older: bool


def run(dry_run: bool = False, as_json: bool = False) -> int:
    if not dry_run:
        print(f"steer: {ONLY_LISTS}", file=sys.stderr)
        return 2
    try:
        items, problems = listed(Path.cwd())
    except (SourceError, OSError) as error:
        print(f"steer: {visible(_why(error))}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"version": JSON_VERSION, "dry_run": True, "items": [asdict(item) for item in items], "problems": problems}))
    else:
        print(report(items))
        for problem in problems:
            print(f"steer: {problem}", file=sys.stderr)
    return 1 if problems and not items else 0


def listed(start: Path) -> tuple[list[Item], list[str]]:
    items: list[Item] = []
    places, problems = _places(start)
    users = clean_use.users()
    for name, place in places:
        try:
            items += _in(name, place, users)
        except (SourceError, OSError) as error:
            problems.append(f"{visible(name)}: {visible(_why(error))}")
        except Exception as error:
            problems.append(f"{visible(name)}: it has a form that STEER-IT does not know ({type(error).__name__}), so nothing is removed here")
    return items, problems


def _places(start: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    try:
        root = resolver.workspace(start)
        folders = [(root.name, root), *((path, root / path) for path in resolver.projects(root))]
    except resolver.NoWorkspace:
        try:
            top = Path(clean_git.text(start, "rev-parse", "--show-toplevel"))
        except GitError:
            raise SourceError(NOWHERE) from None
        folders = [(top.name, top)]
    found: dict[Path, tuple[str, Path]] = {}
    problems = []
    for name, folder in folders:
        try:
            (folder / ".git").lstat()
            found.setdefault(clean_git.here(folder), (name, folder))
        except (FileNotFoundError, NotADirectoryError):
            if folder.is_symlink() and not folder.exists():
                problems.append(f"{visible(name)}: its folder is a link to a place that is not there")
        except (SourceError, OSError) as error:
            problems.append(f"{visible(name)}: Git cannot read this repository ({visible(_why(error))})")
    return list(found.values()), problems


def _in(name: str, place: Path, users: clean_use.Users) -> list[Item]:
    trees = clean_git.trees(place)
    items, known = _items(name, place, trees, users)
    return [item if item.size is not None else replace(item, size=_size(item, place, known)) for item in items]


def _items(name: str, place: Path, trees: list[Tree], users: clean_use.Users) -> tuple[list[Item], str]:
    branches = clean_git.branches(place)
    taken, busy = {tree.branch for tree in trees}, clean_git.named_by_a_step(place)
    try:
        clean_git.check_entries(place, trees)
        clean_git.check_health(place)
        repository = _repository(name, place, trees)
    except GitError as error:
        return [_item(name, WORKTREE, tree.path.name, tree.branch, tree.head, str(tree.path), _why(error)) for tree in trees[1:]] + [_item(name, BRANCH, branch, branch, tip, "", _why(error)) for branch, tip in branches.items() if branch not in taken], trees[0].head
    found = [_judged(_item(name, WORKTREE, tree.path.name, tree.branch, tree.head, str(tree.path)), lambda tree=tree: _worktree(repository, tree, users, busy)) for tree in trees[1:]]
    for branch, tip in branches.items():
        if branch in busy - taken:
            found.append(_item(name, BRANCH, branch, branch, tip, "", OPEN))
        elif branch == repository.origin.default and branch not in taken:
            if not clean_git.is_ancestor(place, tip, repository.known):
                found.append(_item(name, BRANCH, branch, branch, tip, "", f"it is the default branch, and {clean_git.ORIGIN} does not have all of its commits"))
        elif branch not in taken:
            found.append(_judged(_item(name, BRANCH, branch, branch, tip, ""), lambda branch=branch, tip=tip: _branch(repository, branch, tip)))
    return found, repository.known


def _repository(name: str, place: Path, trees: list[Tree]) -> Repository:
    origin = clean_git.origin(place)
    if clean_git.has(place, origin.tip):
        return Repository(name, place, tuple(trees), origin, origin.tip, False)
    own = f"refs/remotes/{clean_git.ORIGIN}/{origin.default}"
    if not clean_git.has(place, own):
        raise GitError(f"this copy has never fetched {origin.default} of {clean_git.ORIGIN}, so nothing is proved here")
    return Repository(name, place, tuple(trees), origin, clean_git.text(place, "rev-parse", own), True)


def _item(repository: str, kind: str, name: str, branch: str, tip: str, path: str, reason: str = "") -> Item:
    return Item(repository, kind, name, path, branch, tip, None, KEEP, reason)


def _why(error: Exception) -> str:
    if not isinstance(error, OSError):
        return str(error)
    return f"{error.filename or 'a file'} cannot be read: {error.strerror or type(error).__name__}"


def _judged(item: Item, judge: Callable[[], tuple[int | None, str, str]]) -> Item:
    try:
        size, reason, saves = judge()
    except (Unproved, SourceError, OSError) as error:
        return replace(item, reason=_why(error))
    return replace(item, size=size, action=REMOVE, reason=reason, saves=saves)


def _size(item: Item, place: Path, known: str) -> int | None:
    try:
        if item.kind == BRANCH:
            return clean_git.weight(place, item.tip, known)
        return clean_files.size(Path(item.path)) if Path(item.path).is_dir() else None
    except (SourceError, OSError):
        return None


def _worktree(repository: Repository, tree: Tree, users: clean_use.Users, busy: set[str]) -> tuple[int, str, str]:
    if tree.gone:
        raise Unproved("its folder is gone from this place, or closed for you")
    if tree.lost or not tree.head.strip("0"):
        raise Unproved(f"{UNKNOWN}: {'the link between Git and its folder is broken' if tree.lost else 'its branch has no commit'}")
    if not tree.branch:
        raise Unproved("it is on no branch, so nothing names its commits")
    if tree.branch == repository.origin.default:
        raise Unproved(f"it is on {tree.branch}, the default branch")
    if sum(tree.branch == other.branch for other in repository.trees) > 1:
        raise Unproved(f"another worktree is on {visible(tree.branch)} too")
    admin = clean_git.own(tree.path)
    if admin.parent != clean_git.common(repository.place) / "worktrees":
        raise Unproved("its folder now belongs to another repository, so this entry says nothing about the work in it")
    if sum(tree.path.resolve() == other.path.resolve() for other in repository.trees) > 1 or clean_git.stands_on(tree.path) != (tree.head, tree.branch):
        raise Unproved("another worktree entry has its folder too, so Git does not know whose work is in it")
    if step := clean_git.open_step(admin):
        raise Unproved(f"a merge, rebase or bisect is open in it ({step})")
    if tree.branch in busy:
        raise Unproved(OPEN)
    if other := clean_git.unknown(admin) or clean_git.strange(repository.place, admin):
        raise Unproved(f"{UNKNOWN}: {visible(other)} lies in its Git folder")
    clean_use.check_lock(tree)
    users.check(tree.path)
    moment = clean_git.last_touch(admin)
    if time.time() - moment < QUIET_SECONDS:
        raise Unproved(f"Git worked in it {clean_git.ago(moment)} ago; it stays for {QUIET_SECONDS // 60} min after that")
    how = _merged(repository, tree.branch, tree.head)
    clean_use.check_lane(tree, repository.place, users.resting)
    files = clean_files.check(tree, repository.trees[0].path)
    logged = clean_git.commits_of(admin) + clean_git.commits_in(repository.place, clean_git.HEADS + tree.branch)
    return files.size, how, _saves(repository, [tree.head, *logged], files)


def _branch(repository: Repository, branch: str, tip: str) -> tuple[int, str, str]:
    if branch in repository.origin.branches:
        raise Unproved(f"{clean_git.ORIGIN} still has a branch of this name")
    how = _merged(repository, branch, tip)
    return clean_git.weight(repository.place, tip, repository.known), how, _saves(repository, [tip, *clean_git.commits_in(repository.place, clean_git.HEADS + branch)], Files())


def _merged(repository: Repository, branch: str, tip: str) -> str:
    log = clean_git.log_of(repository.place, clean_git.HEADS + branch)
    if not log:
        raise Unproved("Git kept no history of its branch, so STEER-IT cannot see if work began on it")
    if log[-1][0] != tip:
        raise Unproved("the history of its branch does not end at its last commit, so a part of it is missing")
    since = time.time() - log[-1][1]
    if since < QUIET_SECONDS:
        raise Unproved(f"its branch changed {clean_git.ago(log[-1][1])} ago; it stays for {QUIET_SECONDS // 60} min after that")
    if repository.older:
        raise Unproved(f"{clean_git.ORIGIN} is newer than this copy, so nothing is proved here. Run: git fetch {clean_git.ORIGIN}")
    how = _proof(repository, tip)
    if since < UNUSED_SECONDS and not any(clean_git.is_own(message) for _, _, message in log):
        raise Unproved(f"it has no commit of its own yet and is new; it stays for {UNUSED_SECONDS // 3600} h")
    return how


def _proof(repository: Repository, tip: str) -> str:
    place, name = repository.place, repository.origin.default
    if clean_git.is_ancestor(place, tip, repository.known):
        return f"merged into {name}"
    unmerged = clean_git.ahead(place, tip, repository.known, name)
    if (request := repository.origin.requests.get(tip)) is None:
        raise Unproved(f"{unmerged}, and no pull request of {clean_git.ORIGIN} has its last commit as its head")
    kind, _, number = request.rpartition(" ")
    if kind != clean_git.PULL:
        raise Unproved(f"{unmerged}, and STEER-IT can ask only GitHub if {request} is merged")
    if (said := clean_github.request(place, number)) is None:
        raise Unproved(f"{unmerged}, and GitHub gave no answer about {request} (STEER-IT asks with gh)")
    if said != ("MERGED", tip, name):
        raise Unproved(f"{unmerged}, and GitHub does not say that {request} was merged into {name} with its last commit")
    return f"GitHub says that {request} was merged into {name} with its last commit"


def _saves(repository: Repository, commits: list[str], files: Files) -> str:
    count = len(clean_git.only_here(repository.place, commits, repository.known))
    parts = [f"{count} commit{'s' if count > 1 else ''} that {repository.origin.default} does not have"] if count else []
    if files.saved:
        parts.append(f"{len(files.saved)} ignored file{'s' if len(files.saved) > 1 else ''}, {shown_size(files.saved_size)}")
    return " and ".join(parts)


def report(items: list[Item]) -> str:
    if not items:
        return "Nothing is left over beside the main folder and its branch."
    lines = []
    for repository in dict.fromkeys(item.repository for item in items):
        lines += [visible(repository), *(_line(item) for item in items if item.repository == repository), ""]
    gone = [item for item in items if item.action == REMOVE]
    kept = [item for item in items if item.action == KEEP]
    freed, held = (sum(item.size or 0 for item in some) for some in (gone, kept))
    return "\n".join([*lines, f"Would remove {len(gone)} and free {shown_size(freed)}. Keeps {len(kept)} with {shown_size(held)}. This run changed nothing."])


def _line(item: Item) -> str:
    size = "size unknown" if item.size is None else shown_size(item.size)
    saves = f"; saves first {item.saves}" if item.saves else ""
    return f"  {item.action:<6}  {item.kind} {visible(item.name)}, {size}: {visible(item.reason)}{saves}"


def shown_size(size: int) -> str:
    if size >= GIGABYTE:
        return f"{size / GIGABYTE:.1f} GB"
    if size >= MEGABYTE:
        return f"{size / MEGABYTE:.0f} MB"
    return f"{size / KILOBYTE:.0f} kB" if size >= KILOBYTE else f"{size} bytes"
