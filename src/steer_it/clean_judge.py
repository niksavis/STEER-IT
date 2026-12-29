import shlex
import time
from dataclasses import dataclass
from pathlib import Path

from steer_it import clean_files, clean_git, clean_use
from steer_it.clean_files import Files, Taken, Unproved
from steer_it.clean_git import Origin, Tree
from steer_it.session import visible

QUIET_SECONDS = 300
UNKNOWN = "it has a form that STEER-IT does not know"
UNUSED_SECONDS = 86400
UNTOUCHED_SECONDS = 3 * 86400
RECORDS = ".basicly/usage/"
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
    again: str = ""


def worktree(repository: Repository, tree: Tree, users: clean_use.Users, *before: Path) -> Verdict:
    if tree.gone:
        raise Taken("its folder is gone from this place, or closed for you")
    if tree.lost or not tree.head.strip("0"):
        raise Unproved(f"{UNKNOWN}: {'the link between Git and its folder is broken' if tree.lost else 'its branch has no commit'}")
    if tree.branch == repository.origin.default:
        raise Taken(f"it is on {tree.branch}, the default branch")
    if tree.branch and sum(tree.branch == other.branch for other in repository.trees) > 1:
        raise Unproved(f"another worktree is on {visible(tree.branch)} too")
    admin = clean_git.own(tree.path)
    if admin.parent != clean_git.common(repository.place) / "worktrees":
        raise Unproved("its folder now belongs to another repository, so this entry says nothing about the work in it")
    if sum(tree.path.resolve() == other.path.resolve() for other in repository.trees) > 1 or clean_git.stands_on(tree.path) != (tree.head, tree.branch):
        raise Unproved("another worktree entry has its folder too, so Git does not know whose work is in it")
    if step := clean_git.open_step(admin):
        raise Unproved(f"a merge, rebase or bisect is open in it ({step})")
    if other := clean_git.unknown(admin) or clean_git.strange(repository.place, admin):
        raise Unproved(f"{UNKNOWN}: {visible(other)} lies in its Git folder")
    clean_use.check_lock(tree)
    users.check(tree.path, *before)
    moment = clean_git.last_touch(admin)
    if time.time() - moment < QUIET_SECONDS:
        raise Unproved(f"Git worked in it {clean_git.ago(moment)} ago; it stays for {QUIET_SECONDS // 60} min after that")
    log = clean_git.log_of(repository.place, clean_git.HEADS + tree.branch) if tree.branch else []
    commits, again = clean_git.commits_of(admin), ""
    try:
        if not tree.branch:
            raise Unproved("it is on no branch, so nothing names its commits")
        how = _merged(repository, tree.branch, tree.head)
        saved = _only_here(repository, [tree.head, *commits, *clean_git.commits_in(repository.place, clean_git.HEADS + tree.branch)])
    except Unproved as error:
        how, first = _on_origin(repository, tree.branch, tree.head, max([moment, *(when for _, when, _ in log)]), str(error))
        saved = _only_here(repository, commits, tree.head) if tree.branch else _only_here(repository, [tree.head, *commits])
        old = shlex.quote(str(before[0] if before else tree.path))
        again = f"git worktree add {old} {shlex.quote(tree.branch)}" if tree.branch else f"{first}git worktree add --detach {old} {tree.head}"
    clean_use.check_lane(tree, repository.place, users.resting)
    files = clean_files.check(tree, repository.trees[0].path)
    if again:
        _check_untouched(files.newest, "one of its files changed")
        if others := [path for path in files.saved if not path.startswith(RECORDS)]:
            raise Unproved(f"it holds {len(others)} ignored file{'s' if len(others) > 1 else ''} that {'are' if len(others) > 1 else 'is'} no known cache, such as {clean_git.shown(others[0])}")
    return Verdict(how, saved, files, files.size, again)


def branch(repository: Repository, branch: str, tip: str) -> Verdict:
    log = clean_git.log_of(repository.place, clean_git.HEADS + branch)
    size, again = clean_git.weight(repository.place, tip, repository.known), ""
    try:
        if branch in repository.origin.branches:
            raise Unproved(f"{clean_git.ORIGIN} still has a branch of this name")
        how = _merged(repository, branch, tip)
    except Unproved as error:
        if not log:
            raise
        how, first = _on_origin(repository, branch, tip, log[-1][1], str(error), below=True)
        size, again = size if first else 0, f"{first}git branch {shlex.quote(branch)} {tip}"
    return Verdict(how, _only_here(repository, [tip, *clean_git.commits_in(repository.place, clean_git.HEADS + branch)]), Files(), size, again)


def on_origin(repository: Repository, name: str) -> tuple[str, float] | None:
    tip = repository.origin.branches[name]
    if repository.older or not clean_git.has(repository.place, tip):
        return None
    when = clean_git.written(repository.place, tip)
    if time.time() - when < UNTOUCHED_SECONDS:
        return None
    proof = clean_git.merged(repository.place, tip, repository.known, repository.origin)
    return (proof.how, when) if proof.merged else None


def touched(repository: Repository, tree: Tree | None, branch: str, tip: str) -> float:
    log = clean_git.log_of(repository.place, clean_git.HEADS + branch) if branch else []
    times = [when for _, when, _ in log[-1:]]
    if tree and not tree.gone:
        times.append(clean_git.last_touch(clean_git.own(tree.path)))
    return max(times) if times else clean_git.written(repository.place, tip)


def _on_origin(repository: Repository, branch: str, tip: str, moment: float, why: str, below: bool = False) -> tuple[str, str]:
    held = clean_git.holders(repository.place, tip, repository.origin, below)
    if not held:
        raise Unproved(f"{why}, and no branch that this copy has fetched and no pull request of {clean_git.ORIGIN} holds its last commit")
    holder = next((one for one in held if one.name == branch and not one.request), held[0])
    _check_untouched(moment, f"{why}. {visible(holder.name)} of {clean_git.ORIGIN} holds its last commit, but Git worked on it")
    first = f"git fetch {clean_git.ORIGIN} {holder.request} && " if holder.request else ""
    return f"{visible(holder.name)} of {clean_git.ORIGIN} holds its last commit, and nobody worked on it for {clean_git.ago(moment)}", first


def _check_untouched(moment: float, what: str) -> None:
    if time.time() - moment < UNTOUCHED_SECONDS:
        raise Taken(f"{what} {clean_git.ago(moment)} ago; it stays for {UNTOUCHED_SECONDS // 86400} days after that")


def _merged(repository: Repository, branch: str, tip: str) -> str:
    log = clean_git.log_of(repository.place, clean_git.HEADS + branch)
    if not log:
        raise Unproved("Git kept no history of its branch, so STEER-IT cannot see if work began on it")
    since = time.time() - log[-1][1]
    if since < QUIET_SECONDS:
        raise Unproved(f"its branch changed {clean_git.ago(log[-1][1])} ago; it stays for {QUIET_SECONDS // 60} min after that")
    if repository.older:
        raise Unproved(f"{clean_git.ORIGIN} is newer than this copy, so nothing is proved here. Run: git fetch {clean_git.ORIGIN}")
    proof = clean_git.merged(repository.place, tip, repository.known, repository.origin)
    if not proof.merged:
        raise Unproved(proof.how)
    if since < UNUSED_SECONDS and not any(clean_git.is_own(message) for _, _, message in log):
        raise Unproved(f"it has no commit of its own yet and is new; it stays for {UNUSED_SECONDS // 3600} h")
    return proof.how


def _only_here(repository: Repository, commits: list[str], *held: str) -> tuple[str, ...]:
    return tuple(clean_git.only_here(repository.place, commits, repository.known, *held))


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
