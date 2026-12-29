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


@dataclass(frozen=True)
class Done:
    removed: bool
    text: str
    saved: str = ""
    until: float = 0
    again: str = ""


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
        if (last.commits, last.files.saved, last.again) != (verdict.commits, verdict.files.saved, verdict.again):
            raise Unproved("something changed in it while it was saved")
        if verdict.files.saved:
            clean_saved.check_archive(clean_saved.place(key) / clean_saved.ARCHIVE, new, verdict.files.saved)
        move = replace(move, saved=True, keep=bool(verdict.again))
        clean_saved.note(move)
        clean_git.run(repository.place, "worktree", "remove", str(new), seconds=clean_git.LONG)
    except (Unproved, SourceError, OSError) as error:
        ended = _settled(move)
        return replace(ended, text=f"{error}{f'; {ended.text}' if ended.text else ''}") if not ended.removed else ended
    except KeyboardInterrupt:
        settle(move)
        raise
    ended = _settled(move)
    return replace(ended, text=ended.text or verdict.reason, saved=_kept(key, verdict), until=until, again=verdict.again)


def branch(repository: Repository, name: str, tip: str) -> Done:
    key = secrets.token_hex(8)
    try:
        verdict = clean_judge.branch(repository, name, tip)
        until = clean_saved.save(key, repository, None, name, tip, name, verdict)
        if left := _drop_branch(repository.place, name, tip):
            raise Unproved(left)
    except (Unproved, SourceError, OSError) as error:
        clean_saved.drop(key)
        return Done(False, str(error))
    return Done(True, verdict.reason, _kept(key, verdict), until, verdict.again)


def recover() -> list[str]:
    found = []
    for move in clean_saved.moves():
        ended = _settled(move)
        name = visible(Path(move.old).name)
        if ended.removed:
            found.append(f"an earlier removal of {name} stopped half way and is complete now")
        else:
            found.append(f"an earlier removal of {name} stopped half way: {ended.text or 'the worktree is back in its place'}")
    return found


def _settled(move: Move) -> Done:
    try:
        return settle(move)
    except (SourceError, OSError) as error:
        where = next((path for path in (move.old, move.new) if os.path.lexists(path)), move.old)
        return Done(False, f"the clean-up could not end ({error}). It lies at {visible(where)}, and the next run tries again")


def settle(move: Move) -> Done:
    place, old, new = Path(move.repository), Path(move.old), Path(move.new)
    trees = {os.path.realpath(tree.path): tree for tree in clean_git.trees(place)}
    if os.path.lexists(new):
        if os.path.lexists(old):
            return Done(False, f"it lies at {visible(move.new)} now, because something new is at its old place. STEER-IT leaves both")
        if os.path.realpath(new) in trees:
            theirs = trees[os.path.realpath(new)].locked
            if theirs is not None:
                move = replace(move, locked=theirs)
                clean_saved.note(move)
                clean_git.run(place, "worktree", "unlock", move.new)
            clean_git.run(place, "worktree", "move", move.new, move.old)
        elif os.path.realpath(old) in trees:
            os.rename(new, old)
        else:
            return Done(False, f"Git removed the worktree, but could not delete all of its folder. The rest lies at {visible(move.new)}")
        return _back(move, place)
    if os.path.lexists(old):
        return _back(move, place)
    if not move.saved:
        return Done(False, f"its folder is neither at {visible(move.old)} nor at {visible(move.new)}")
    left = "" if move.keep else _drop_branch(place, move.branch, move.tip)
    clean_saved.forget(move.key)
    return Done(True, f"its folder is gone, and its branch stays: {left}" if left else "")


def _back(move: Move, place: Path) -> Done:
    tree = next((tree for tree in clean_git.trees(place) if os.path.realpath(tree.path) == os.path.realpath(move.old)), None)
    if tree and move.locked is not None and tree.locked is None:
        clean_git.run(place, "worktree", "lock", *(["--reason", move.locked] if move.locked else []), move.old)
    if move.saved:
        clean_saved.forget(move.key)
        return Done(False, f"it is back in its place. Some of its files can be missing; they are in the branch and in {visible(str(clean_saved.place(move.key)))}")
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
        return "it has a new commit"
    if name in {tree.branch for tree in clean_git.trees(place)} | clean_git.named_by_a_step(place):
        return "a worktree uses it"
    clean_git.run(place, "update-ref", "-d", clean_git.HEADS + name, tip)
    clean_git.run(place, "config", "--local", "--remove-section", f"branch.{name}", good=(0, 1, 5, 128, 255))
    return ""


def _kept(key: str, verdict: Verdict) -> str:
    return str(clean_saved.place(key)) if verdict.commits or verdict.files.saved else ""
