import hashlib
import os
import re
import shlex
import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from pathlib import Path

from steerly.session import SourceError

COMMAND = "steer-it decide"
TOOL = ("basicly", "worktree", "merge")
LANDING = (
    f"{COMMAND} refuses basicly worktree merge: basicly no longer lands a branch; push the "
    "branch, open a pull request and name gh pr merge N --match-head-commit SHA in the action"
)
PROBED = (("uv", "run", "basicly"), ("basicly",), ("orch",), ("gh",))
SUBCOMMAND = re.compile(r"[a-z]+(?:-[a-z]+)*")
SEPARATORS = frozenset({";", "&&", "||", "|", "&"})
FULL_ID = re.compile(r"\b[0-9a-f]{40}\b")
PROBE_SECONDS = 10
GIT_DIFF_LABEL = "Exact diff (sha256 "

Which = Callable[[str], str | None]
Probe = Callable[[list[str], Path], int]
Parents = Callable[[Path, str], list[str]]


def _clean() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def _attempt(argv: list[str], folder: Path, env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=PROBE_SECONDS, cwd=str(folder), env=env)  # nosec B603
    except OSError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return done.returncode, done.stdout


def landing(item: str, action: str) -> None:
    if item != "push":
        return
    for line in action.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            words = list(lexer)
        except ValueError:
            words = line.split()
        if any(tuple(words[at : at + len(TOOL)]) == TOOL for at in range(len(words))):
            raise SourceError(LANDING)


def repo_root(start: Path) -> Path:
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            return folder
    raise SourceError(f"no git repository above {start}; run {COMMAND} inside the repository")


def checkout(repo: str, root: Path) -> Path:
    name = repo.strip().rstrip("/").rsplit("/", 1)[-1]
    housed = root / name
    if name and name != root.name and (housed / ".git").exists():
        return housed.resolve()
    return root.resolve()


def probe(argv: list[str], folder: Path) -> int:
    return _attempt(argv, folder)[0]


def _tokens(line: str) -> list[str] | None:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def _segments(tokens: list[str]) -> list[list[str]]:
    found: list[list[str]] = [[]]
    for token in tokens:
        if token in SEPARATORS:
            found.append([])
        else:
            found[-1].append(token)
    return [segment for segment in found if segment]


def _lead(words: list[str]) -> list[str]:
    for prefix in PROBED:
        if tuple(words[: len(prefix)]) == prefix:
            lead = list(prefix)
            for word in words[len(prefix) :]:
                if not SUBCOMMAND.fullmatch(word):
                    break
                lead.append(word)
            return lead
    return []


def _lines(action: str) -> list[tuple[int, str]]:
    joined = action.replace("\\\n", " ")
    return [(n, line.strip()) for n, line in enumerate(joined.splitlines(), 1) if line.strip()]


def runnable(action: str, folder: Path, which: Which = shutil.which, run: Probe = probe) -> None:
    for number, line in _lines(action):
        tokens = _tokens(line)
        if tokens is None:
            raise SourceError(
                f"{COMMAND} refuses --action line {number}: it does not parse as a command: "
                f"{line!r}. Quote it as a shell command, one command per line"
            )
        for words in _segments(tokens):
            if which(words[0]) is None:
                raise SourceError(
                    f"{COMMAND} refuses --action line {number}: its first word {words[0]!r} "
                    f"is not a command on PATH: {line!r}. Write only commands in --action, "
                    "each on its own line, and put prose in --reason or --condition"
                )
            lead = _lead(words)
            if not lead:
                continue
            code = run([*lead, "--help"], folder)
            if code != 0:
                shown = " ".join(lead)
                hint = f"uv run {shown}" if lead[0] != "uv" else shown
                raise SourceError(
                    f"{COMMAND} refuses --action line {number}: {shown} --help exits {code} "
                    f"in {folder}, the checkout where the worker runs {line!r}. Name the "
                    f"command that runs in that checkout, for example {hint}"
                )


def parents(folder: Path, commit: str) -> list[str]:
    found: list[str] = []
    for number in (1, 2):
        code, out = _attempt(["git", "rev-parse", "--verify", "--quiet", f"{commit}^{number}"], folder, _clean())
        if code != 0:
            break
        found.append(out.strip())
    return found


def _reverts(action: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for _number, line in _lines(action):
        for words in _segments(_tokens(line) or []):
            if words[:2] != ["git", "revert"] or "-m" not in words:
                continue
            at = words.index("-m")
            kept = words[at + 1] if at + 1 < len(words) else ""
            rest = [word for word in words[2:] if not word.startswith("-") and word != kept]
            if kept.isdigit() and rest:
                found.append((int(kept), rest[-1]))
    return found


def revert(action: str, folder: Path, read: Parents = parents) -> None:
    named = set(FULL_ID.findall(action))
    for kept, commit in _reverts(action):
        ids = read(folder, commit)
        if len(ids) >= kept and ids[kept - 1] in named:
            continue
        listed = "; ".join(f"parent {n} is {sha}" for n, sha in enumerate(ids, 1)) or f"git rev-parse found no parents of {commit} in {folder}"
        raise SourceError(
            f"{COMMAND} refuses git revert -m {kept} {commit}: --action does not name the "
            f"full id of parent {kept}, the parent the revert keeps ({listed}). Add a line "
            f'test "$(git rev-parse {commit}^{kept})" = FULL_ID before the revert, with the '
            "id of the parent that holds the delivered work"
        )


def git_diff_command(path: str) -> str:
    return f"git diff -- {shlex.quote(path)} | sha256sum"


def paired(path: str, folder: Path | None) -> None:
    if bool(path.strip()) != (folder is not None):
        raise SourceError(f"{COMMAND} needs --git-diff FILE and --git-diff-in LANE together")


def git_diff(path: str, folder: Path | None) -> list[str]:
    path = path.strip()
    paired(path, folder)
    if folder is None:
        return []
    named = Path(path)
    if named.is_absolute() or ".." in named.parts:
        raise SourceError(f"{COMMAND} refuses --git-diff {path!r}: name the file relative to the lane")
    try:
        done = subprocess.run(["git", "diff", "--", path], cwd=folder, env=_clean(), capture_output=True, check=False)  # nosec B603 B607
    except OSError as error:
        raise SourceError(f"{COMMAND} refuses --git-diff: git diff -- {path} cannot start in --git-diff-in: {error.strerror or error}") from None
    if done.returncode != 0:
        why = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:]
        raise SourceError(f"{COMMAND} refuses --git-diff: git diff -- {path} exited {done.returncode} in --git-diff-in: {' '.join(why) or 'no output'}")
    if not done.stdout:
        raise SourceError(
            f"{COMMAND} refuses --git-diff: git diff -- {path} printed nothing in "
            "--git-diff-in; the change is staged, untracked or absent, so there is no diff to hash"
        )
    digest = hashlib.sha256(done.stdout).hexdigest()
    return [
        f"{GIT_DIFF_LABEL}{digest}), the output of: {git_diff_command(path)}",
        "Run that command in the lane; it must print the same sha256 before you stage.",
        done.stdout.decode("utf-8", errors="replace").rstrip("\n"),
    ]
