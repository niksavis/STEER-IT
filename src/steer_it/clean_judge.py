import time
from dataclasses import dataclass
from pathlib import Path

from steer_it import clean_files, clean_git, clean_github, clean_use
from steer_it.clean_files import Files, Unproved
from steer_it.clean_git import Origin, Tree
from steer_it.session import visible

QUIET_SECONDS = 300
OPEN = "a rebase or a bisect that is open in this repository uses this branch"
UNKNOWN = "it has a form that STEER-IT does not know"
UNUSED_SECONDS = 86400
KILOBYTE, MEGABYTE, GIGABYTE = 1000, 1_000_000, 1_000_000_000


@dataclass(frozen=True)
class Repository:
    name: str
    place: Path
    trees: tuple[Tree, ...]
    origin: Origin
    known: str
    older: bool


@dataclass(frozen=True)
class Verdict:
    reason: str
    commits: tuple[str, ...]
    files: Files
    size: int


def worktree(repository: Repository, tree: Tree, users: clean_use.Users, *before: Path) -> Verdict:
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
    if tree.branch in clean_git.named_by_a_step(repository.place):
        raise Unproved(OPEN)
    if other := clean_git.unknown(admin) or clean_git.strange(repository.place, admin):
        raise Unproved(f"{UNKNOWN}: {visible(other)} lies in its Git folder")
    clean_use.check_lock(tree)
    users.check(tree.path, *before)
    moment = clean_git.last_touch(admin)
    if time.time() - moment < QUIET_SECONDS:
        raise Unproved(f"Git worked in it {clean_git.ago(moment)} ago; it stays for {QUIET_SECONDS // 60} min after that")
    how = _merged(repository, tree.branch, tree.head)
    clean_use.check_lane(tree, repository.place, users.resting)
    files = clean_files.check(tree, repository.trees[0].path)
    logged = clean_git.commits_of(admin) + clean_git.commits_in(repository.place, clean_git.HEADS + tree.branch)
    return Verdict(how, _only_here(repository, [tree.head, *logged]), files, files.size)


def branch(repository: Repository, branch: str, tip: str) -> Verdict:
    if branch in repository.origin.branches:
        raise Unproved(f"{clean_git.ORIGIN} still has a branch of this name")
    how = _merged(repository, branch, tip)
    return Verdict(how, _only_here(repository, [tip, *clean_git.commits_in(repository.place, clean_git.HEADS + branch)]), Files(), clean_git.weight(repository.place, tip, repository.known))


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


def _only_here(repository: Repository, commits: list[str]) -> tuple[str, ...]:
    return tuple(clean_git.only_here(repository.place, commits, repository.known))


def saves(repository: Repository, verdict: Verdict) -> str:
    count, files = len(verdict.commits), verdict.files
    parts = [f"{count} commit{'s' if count > 1 else ''} that {repository.origin.default} does not have"] if count else []
    if files.saved:
        parts.append(f"{len(files.saved)} ignored file{'s' if len(files.saved) > 1 else ''}, {shown_size(files.saved_size)}")
    return " and ".join(parts)


def shown_size(size: int) -> str:
    if size >= GIGABYTE:
        return f"{size / GIGABYTE:.1f} GB"
    if size >= MEGABYTE:
        return f"{size / MEGABYTE:.0f} MB"
    return f"{size / KILOBYTE:.0f} kB" if size >= KILOBYTE else f"{size} bytes"
