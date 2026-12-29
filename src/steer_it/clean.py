import json
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from steer_it import caller, clean_files, clean_git, clean_judge, clean_log, clean_remove, clean_saved, clean_use, resolver
from steer_it.clean_files import Taken, Unproved
from steer_it.clean_git import GitError, Tree
from steer_it.clean_judge import Repository, Verdict, shown_size
from steer_it.session import SourceError, visible

JSON_VERSION = 1
REMOVE, REMOVED, KEEP = "remove", "removed", "keep"
WORKTREE, BRANCH, ON_ORIGIN = "worktree", "branch", "branch on origin"
DAY = 86400
ONLY_A_PERSON = "only a person at a terminal, or the cockpit that a person started, may remove worktrees and branches. An agent can list them. Run: steer clean --dry-run"
ASKS = "Only a person can decide about these, because nobody worked on them for 3 days or more and STEER-IT may not remove them:"
OPEN = "a rebase or a bisect that is open in this repository uses it"
NOWHERE = "this folder is in no workspace and in no Git repository. Go to one of them, then run: steer clean --dry-run"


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
    saved: str = ""
    until: str = ""
    again: str = ""
    untouched_days: int | None = None
    needs_a_person: bool = False


@dataclass(frozen=True)
class Candidate:
    item: Item
    repository: Repository | None = None
    tree: Tree | None = None


def run(dry_run: bool = False, as_json: bool = False, log: bool = False) -> int:
    if log:
        return _tell_log(as_json)
    if not dry_run and not caller.find().person:
        print(f"steer: {ONLY_A_PERSON}", file=sys.stderr)
        return 2
    try:
        items, problems = listed(Path.cwd()) if dry_run else cleaned(Path.cwd())
    except (SourceError, OSError) as error:
        print(f"steer: {visible(_why(error))}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"version": JSON_VERSION, "dry_run": dry_run, "items": [asdict(item) for item in items], "problems": problems}))
    else:
        print(report(items, dry_run))
        for problem in problems:
            print(f"steer: {problem}", file=sys.stderr)
    return 1 if problems and not items else 0


def listed(start: Path) -> tuple[list[Item], list[str]]:
    found, problems = _candidates(start)
    return [each.item for each in found], problems


def cleaned(start: Path) -> tuple[list[Item], list[str]]:
    with clean_saved.alone():
        place = root(start)
        problems = clean_remove.recover()
        clean_saved.expire(time.time())
        found, more = _candidates(start, clean_git.fetch)
        problems += more
        items = []
        for each in found:
            item = _removed(each) if each.item.action == REMOVE else each.item
            items.append(item)
            if item.action == REMOVED:
                _logged(problems, clean_log.removed, place, item)
        _logged(problems, clean_log.ran, place, [item for item in items if item.action == KEEP], problems)
        return items, problems


def _logged(problems: list[str], write: Callable[..., None], *facts: object) -> None:
    try:
        write(*facts)
    except OSError as error:
        problems.append(f"the log of removals could not be written: {visible(str(error))}")


def root(start: Path) -> Path:
    try:
        return resolver.workspace(start)
    except resolver.NoWorkspace:
        try:
            return Path(clean_git.text(start, "rev-parse", "--show-toplevel"))
        except GitError:
            raise SourceError(NOWHERE) from None


def _removed(each: Candidate) -> Item:
    item, repository = each.item, each.repository
    if repository is None:
        return item
    done = clean_remove.worktree(repository, each.tree) if each.tree else clean_remove.branch(repository, item.branch, item.tip)
    if not done.removed:
        return replace(item, action=KEEP, reason=done.text, saves="", again="")
    return replace(item, action=REMOVED, reason=done.text, saves=item.saves if done.saved else "", saved=done.saved, until=clean_saved.day(done.until) if done.saved else "", again=done.again)


def _candidates(start: Path, prepare: Callable[[Path], None] = lambda place: None) -> tuple[list[Candidate], list[str]]:
    found: list[Candidate] = []
    places, problems = _places(start)
    users = clean_use.users()
    for name, place in places:
        try:
            found += _in(name, place, users, prepare)
        except (SourceError, OSError) as error:
            problems.append(f"{visible(name)}: {visible(_why(error))}")
        except Exception as error:
            problems.append(f"{visible(name)}: it has a form that STEER-IT does not know ({type(error).__name__}), so nothing is removed here")
    return found, problems


def _places(start: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    top = root(start)
    try:
        below = resolver.projects(resolver.workspace(start))
    except resolver.NoWorkspace:
        below = []
    folders = [(top.name, top), *((path, top / path) for path in below)]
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


def _in(name: str, place: Path, users: clean_use.Users, prepare: Callable[[Path], None]) -> list[Candidate]:
    trees = clean_git.trees(place)
    branches = clean_git.branches(place)
    taken, busy = {tree.branch for tree in trees}, clean_git.named_by_a_step(place)
    try:
        clean_git.check_entries(place, trees)
        prepare(place)
        repository = _repository(name, place, trees)
    except GitError as error:
        loose = [branch for branch in branches if branch not in taken]
        stuck = [_item(name, WORKTREE, tree.path.name, tree.branch, tree.head, str(tree.path), _why(error)) for tree in trees[1:]]
        items = [*stuck, *(_item(name, BRANCH, branch, branch, branches[branch], "", _why(error)) for branch in loose)]
        return [Candidate(replace(item, size=_size(item, place, trees[0].head))) for item in items]
    found = [_judged(Candidate(_item(name, WORKTREE, tree.path.name, tree.branch, tree.head, str(tree.path)), repository, tree), lambda tree=tree: clean_judge.worktree(repository, tree, users)) for tree in trees[1:]]
    for branch, tip in branches.items():
        if branch in busy - taken:
            item = _item(name, BRANCH, branch, branch, tip, "", OPEN)
            found.append(Candidate(replace(item, size=_size(item, place, repository.known))))
        elif branch not in taken and branch != repository.origin.default:
            found.append(_judged(Candidate(_item(name, BRANCH, branch, branch, tip, ""), repository), lambda branch=branch, tip=tip: clean_judge.branch(repository, branch, tip)))
    for branch in sorted(repository.origin.branches.keys() - branches.keys() - {repository.origin.default}):
        if left := clean_judge.on_origin(repository, branch):
            item = _item(name, ON_ORIGIN, branch, branch, repository.origin.branches[branch], "", left[0])
            found.append(Candidate(replace(item, size=0, untouched_days=_days(left[1]), needs_a_person=True)))
    return found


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


def _judged(each: Candidate, judge: Callable[[], Verdict]) -> Candidate:
    try:
        verdict = judge()
    except (Unproved, SourceError, OSError) as error:
        days = _untouched(each)
        old = days is not None and days * DAY >= clean_judge.UNTOUCHED_SECONDS
        alone = old and isinstance(error, Unproved) and not isinstance(error, Taken)
        return replace(each, item=replace(each.item, reason=_why(error), size=_size(each.item, each.repository.place, each.repository.known), untouched_days=days, needs_a_person=alone))
    return replace(each, item=replace(each.item, size=verdict.size, action=REMOVE, reason=verdict.reason, saves=clean_judge.saves(each.repository, verdict), again=verdict.again, untouched_days=_untouched(each)))


def _untouched(each: Candidate) -> int | None:
    try:
        return _days(clean_judge.touched(each.repository, each.tree, each.item.branch, each.item.tip))
    except (SourceError, OSError):
        return None


def _days(moment: float) -> int:
    return max(0, int((time.time() - moment) // DAY))


def _size(item: Item, place: Path, known: str) -> int | None:
    try:
        if item.kind == BRANCH:
            return clean_git.weight(place, item.tip, known)
        return clean_files.size(Path(item.path)) if Path(item.path).is_dir() else None
    except (SourceError, OSError):
        return None


def _tell_log(as_json: bool) -> int:
    try:
        found = clean_log.read(root(Path.cwd()))
    except (SourceError, OSError) as error:
        print(f"steer: {visible(str(error))}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"version": JSON_VERSION, **asdict(found)}))
        return 0
    if not found.removed:
        print(f"STEER-IT removed nothing here in the last {clean_saved.DAYS} days.")
    for entry in found.removed:
        saved = f"; saved until {visible(entry['until'])} in {visible(entry['saved'])}" if entry["saved"] else ""
        again = f"; to open it again, run: {visible(entry['again'])}" if entry["again"] else ""
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(entry["at"]))
        print(f"{when}  {visible(entry['repository'])}: {entry['kind']} {visible(entry['name'])}, {shown_size(entry['size'])}, last commit {visible(entry['tip'])}: {visible(entry['reason'])}{saved}{again}")
    return 0


def report(items: list[Item], dry_run: bool = True) -> str:
    if not items:
        return "Nothing is left over beside the main folder and its branch."
    lines = []
    for repository in dict.fromkeys(item.repository for item in items):
        lines += [visible(repository), *(_line(item) for item in items if item.repository == repository and not item.needs_a_person), ""]
    if asks := [item for item in items if item.needs_a_person]:
        lines += [ASKS, *(f"  {visible(item.repository)}: {_facts(item)}" for item in asks), ""]
    kept = [item for item in items if item.action == KEEP]
    gone = [item for item in items if item.action != KEEP]
    freed, held = (shown_size(sum(item.size or 0 for item in some)) for some in (gone, kept))
    if dry_run:
        return "\n".join([*lines, f"Would remove {len(gone)} and free {freed}. Keeps {len(kept)} with {held}. This run changed nothing."])
    return "\n".join([*lines, f"Removed {len(gone)} and freed {freed}. Kept {len(kept)} with {held}."])


def _line(item: Item) -> str:
    saves = f"; saves first {item.saves}" if item.saves else ""
    if item.saved:
        saves = f"; saved {item.saves} until {item.until} in {visible(item.saved)}"
    again = f"; to open it again, run: {visible(item.again)}" if item.again else ""
    return f"  {item.action:<7} {_facts(item)}{saves}{again}"


def _facts(item: Item) -> str:
    size = f", {shown_size(item.size)}" if item.size is not None else ""
    age = f", untouched for {item.untouched_days} days" if item.needs_a_person else ""
    return f"{item.kind} {visible(item.name)}{size}{age}: {visible(item.reason)}"
