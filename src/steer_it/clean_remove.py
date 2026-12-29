import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from steer_it import clean_files, clean_git, clean_judge, clean_saved, clean_use
from steer_it.clean_files import Unproved
from steer_it.clean_git import Tree
from steer_it.clean_judge import Repository, Verdict
from steer_it.clean_saved import Move
from steer_it.session import SourceError, visible

ASIDE = ".steer-clean-"
MOVED = "it has a new commit"
STOPPED = "the run was stopped"


@dataclass(frozen=True)
class Done:
    removed: bool
    text: str
    saved: str = ""
    until: float = 0
    stopped: bool = False


def worktree(repository: Repository, tree: Tree, look: Callable[[], clean_use.Users] = clean_use.users) -> Done:
    key = secrets.token_hex(8)
    new = tree.path.with_name(f"{tree.path.name}{ASIDE}{key}")
    move = Move(key, str(repository.place), str(tree.path), str(new), tree.branch, tree.head, tree.locked)
    clean_saved.note(move)
    try:
        if tree.locked is not None:
            clean_git.run(repository.place, "worktree", "unlock", str(tree.path))
        clean_git.run(repository.place, "worktree", "move", str(tree.path), str(new))
        verdict = _again(repository, tree, new, look())
        until = clean_saved.save(key, repository, new, tree.branch, tree.head, tree.path.name, verdict)
        last = _again(repository, tree, new, look())
        if (last.commits, last.files.saved) != (verdict.commits, verdict.files.saved):
            raise Unproved("something changed in it while it was saved")
        if verdict.files.saved:
            clean_saved.check_archive(clean_saved.place(key) / clean_saved.ARCHIVE, new, verdict.files.saved)
        move = replace(move, saved=True)
        clean_saved.note(move)
        clean_git.run(repository.place, "worktree", "remove", str(new), seconds=clean_git.LONG)
    except (Unproved, SourceError, OSError) as error:
        ended = _settled(move)
        if not ended.removed:
            return replace(ended, text=f"{error}{f'; {ended.text}' if ended.text else ''}")
    except KeyboardInterrupt:
        ended = _settled(move)
        if ended.removed:
            clean_saved.forget(key)
        said = f"{STOPPED}; {ended.text or 'it is back in its place'}"
        return replace(ended, text=f"{STOPPED}, so its branch stays" if ended.removed else said, saved=_kept(key) if ended.removed else "", until=clean_saved.until(key) if ended.removed else 0, stopped=True)
    else:
        ended = _settled(move)
        if not ended.removed:
            return ended
    left, stopped = "", False
    try:
        left = _drop_branch(repository.place, tree.branch, tree.head)
    except (SourceError, OSError) as error:
        left = str(error)
    except KeyboardInterrupt:
        left, stopped = STOPPED, True
    clean_saved.forget(key)
    return Done(True, f"its folder is gone, and its branch stays: {left}" if left else verdict.reason, _kept(key), until, stopped)


def branch(repository: Repository, name: str, tip: str) -> Done:
    key = secrets.token_hex(8)
    try:
        if clean_git.branches(repository.place).get(name, tip) != tip:
            raise Unproved(MOVED)
        verdict = clean_judge.branch(repository, name, tip)
        until = clean_saved.save(key, repository, None, name, tip, name, verdict)
        if left := _drop_branch(repository.place, name, tip):
            raise Unproved(left)
    except (Unproved, SourceError, OSError) as error:
        return Done(False, f"{error}{_undone(repository.place, key, name, tip)}")
    except KeyboardInterrupt:
        if name not in clean_git.branches(repository.place):
            return Done(True, STOPPED, _kept(key), clean_saved.until(key), stopped=True)
        return Done(False, f"{STOPPED}{_undone(repository.place, key, name, tip)}", stopped=True)
    return Done(True, verdict.reason, _kept(key), until)


def _undone(place: Path, key: str, name: str, tip: str) -> str:
    try:
        if not _kept(key) or clean_git.branches(place).get(name) == tip:
            clean_saved.drop(key)
    except (SourceError, OSError):
        pass
    return _where(key)


def recover() -> list[str]:
    found = []
    for move in clean_saved.moves():
        if move.saved:
            clean_saved.renew(move.key)
        ended = _settled(move)
        name = visible(Path(move.old).name)
        if ended.removed:
            clean_saved.forget(move.key)
            found.append(f"an earlier removal of {name} stopped half way. Its folder is gone, and this run looks at its branch again if it is still there{_where(move.key)}")
        else:
            found.append(f"an earlier removal of {name} stopped half way: {ended.text or 'the worktree is back in its place'}")
    return found


def _settled(move: Move) -> Done:
    try:
        return settle(move)
    except (SourceError, OSError) as error:
        where = next((path for path in (move.old, move.new) if os.path.lexists(path)), move.old)
        return Done(False, f"the clean-up could not end ({error}). It lies at {visible(where)}, and the next run tries again{_where(move.key)}")


def settle(move: Move) -> Done:
    place, old, new = Path(move.repository), Path(move.old), Path(move.new)
    trees = {os.path.realpath(tree.path): tree for tree in clean_git.trees(place)}
    if os.path.lexists(new):
        if os.path.lexists(old):
            return Done(False, f"it lies at {visible(move.new)} now, because something new is at its old place. STEER-IT leaves both{_where(move.key)}")
        if os.path.realpath(new) in trees:
            theirs = trees[os.path.realpath(new)].locked
            if theirs is not None:
                move = replace(move, locked=theirs)
                clean_saved.note(move)
                clean_git.run(place, "worktree", "unlock", move.new)
            if not os.path.lexists(new / ".git"):
                _link(place, new)
            clean_git.run(place, "worktree", "move", move.new, move.old)
        elif os.path.realpath(old) in trees:
            os.rename(new, old)
        else:
            return Done(False, f"Git removed the worktree, but could not delete all of its folder. The rest lies at {visible(move.new)}{_where(move.key)}")
        return _back(move, place)
    if os.path.lexists(old) and (os.path.realpath(old) in trees or not move.saved):
        return _back(move, place)
    if not move.saved:
        return Done(False, f"its folder is neither at {visible(move.old)} nor at {visible(move.new)}")
    return Done(True, "")


def _link(place: Path, new: Path) -> None:
    link = os.path.realpath(new / ".git")
    for entry in (clean_git.common(place) / "worktrees").glob("*/gitdir"):
        if os.path.realpath(entry.parent / os.fsdecode(entry.read_bytes()).strip()) == link:
            with open(new / ".git", "xb") as file:
                file.write(b"gitdir: " + os.fsencode(entry.parent) + b"\n")
            return


def _back(move: Move, place: Path) -> Done:
    tree = next((tree for tree in clean_git.trees(place) if os.path.realpath(tree.path) == os.path.realpath(move.old)), None)
    if tree and move.locked is not None and tree.locked is None:
        clean_git.run(place, "worktree", "lock", *(["--reason", move.locked] if move.locked else []), move.old)
    if move.saved:
        clean_saved.forget(move.key)
        return Done(False, f"it is back in its place. Some of its files can be missing. The committed files are in its branch{_where(move.key)}")
    clean_saved.drop(move.key)
    clean_saved.forget(move.key)
    return Done(False, "")


def _again(repository: Repository, before: Tree, new: Path, users: clean_use.Users) -> Verdict:
    trees = clean_git.trees(repository.place)
    tree = next((tree for tree in trees if os.path.realpath(tree.path) == os.path.realpath(new)), None)
    if tree is None or (tree.head, tree.branch, tree.locked) != (before.head, before.branch, None):
        raise Unproved("its branch, its commit or its lock changed during the removal")
    clean_files.check_writable(new)
    return clean_judge.worktree(replace(repository, trees=tuple(trees)), replace(tree, locked=before.locked), users, before.path)


def _drop_branch(place: Path, name: str, tip: str) -> str:
    tips = clean_git.branches(place)
    if name not in tips:
        return ""
    if tips[name] != tip:
        return MOVED
    if name in {tree.branch for tree in clean_git.trees(place)} | clean_git.named_by_a_step(place):
        return "a worktree uses it"
    try:
        clean_git.run(place, "update-ref", "-d", clean_git.HEADS + name, tip)
        clean_git.run(place, "config", "--local", "--remove-section", f"branch.{name}", good=(0, 1, 5, 128, 255))
    except clean_git.GitError:
        if name in clean_git.branches(place):
            raise
    return ""


def _kept(key: str) -> str:
    place = clean_saved.place(key)
    return str(place) if any((place / name).exists() for name in (clean_saved.BUNDLE, clean_saved.ARCHIVE)) else ""


def _where(key: str) -> str:
    place = _kept(key)
    return f"; what was saved first is in {visible(place)} until {clean_saved.day(clean_saved.until(key))}" if place else ""
