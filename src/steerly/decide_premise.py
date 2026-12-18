import json
import os
import re
import shlex
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from steerly.session import SourceError

COMMAND = "steer-it decide"
SHA = re.compile(r"[0-9a-f]{40}")
GREEN = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})
WAITING = frozenset({"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"})
PENDING_NOTE = "checks pending: the condition must wait for green"
OPERATORS = frozenset("&|;()<>")
MERGE_TEXT = re.compile(r"\bgh\b.*\bpr\b.*\bmerge\b")
PUSH_TEXT = re.compile(r"\bgit\b.*\bpush\b")
DELETE_TEXT = re.compile(r"--delete\b|(?<!\S)-d\b|(?<![\w/.-])\+?:[\w./-]")
PUSH_FLAGS = frozenset({"--delete", "-d", "-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "--atomic", "-n", "--dry-run"})
SECONDS = 30.0
HEAD_REF = "refs/heads/"
TAIL = 3
COMMIT_OPERATORS = frozenset({"&&", "||", ";", "|"})
MESSAGE_FLAGS = ("-m", "--message")
SHORT_MESSAGE = re.compile(r"-([A-Za-z]*?)m(.*)", re.DOTALL)
VALUE_FLAGS = frozenset("cCFtS")
HOOKS = Path(".basicly/core/hooks")
MESSAGE_CHECKS = ("commit-msg.py", "tracker-commit-msg.py")
SESSION_VARS = ("BASICLY_TRACKER_SESSION", "ORCH_SESSION_ID", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID", "CLAUDE_CODE_SESSION_ID")
PERSON_SESSION = "orch-handoff-person"


class Done(NamedTuple):
    code: int
    out: str
    err: str


Read = Callable[[list[str], Path], Done]
Hook = Callable[[list[str], Path, dict[str, str]], subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Merge:
    number: str
    repo: str
    head: str
    squash: bool = False
    subject: str = ""


@dataclass(frozen=True)
class Delete:
    remote: str
    branch: str
    where: str = ""


def attempt(argv: list[str], timeout: float, cwd: Path, env: dict[str, str]) -> Done:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout, cwd=str(cwd), env=env)  # nosec B603
    except OSError as missing:
        return Done(127, "", f"{argv[0]} cannot start: {missing.strerror or missing}")
    except subprocess.TimeoutExpired:
        return Done(124, "", f"{argv[0]} ran past {timeout:.0f} s and was stopped")
    return Done(done.returncode, done.stdout, done.stderr)


def read(argv: list[str], folder: Path, environ: Mapping[str, str] | None = None) -> Done:
    source = environ if environ is not None else os.environ
    env = {key: value for key, value in source.items() if not key.startswith("GIT_")}
    return attempt(argv, SECONDS, folder, env)


def _words(line: str) -> list[str] | None:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def _risky(text: str) -> bool:
    return bool(MERGE_TEXT.search(text) or (PUSH_TEXT.search(text) and DELETE_TEXT.search(text)))


def _unreadable(text: str) -> SourceError:
    return SourceError(
        f"{COMMAND} refuses an action it cannot check: {text.strip()!r}. Write gh pr merge "
        "and a git push that deletes a branch as plain commands, each alone on its own line, "
        "with no NAME=VALUE, env, command, bash -c or sh -c in front, so their premises "
        "can be checked"
    )


def _commands(action: str) -> Iterator[list[str]]:
    for line in action.splitlines():
        words = _words(line)
        if words is None:
            if _risky(line):
                raise _unreadable(line)
            continue
        part: list[str] = []
        for word in [*words, ";"]:
            if word and set(word) <= OPERATORS:
                if part:
                    yield part
                part = []
            else:
                part.append(word)


def _option(words: list[str], *names: str) -> str:
    for at, word in enumerate(words):
        if word in names and at + 1 < len(words):
            return words[at + 1]
        for name in names:
            if name.startswith("--") and word.startswith(name + "="):
                return word.split("=", 1)[1]
    return ""


def _push(words: list[str]) -> tuple[str, list[str]] | None:
    if words[:2] == ["git", "push"]:
        return "", words[2:]
    if words[:2] == ["git", "-C"] and len(words) > 3 and words[3] == "push":
        return words[2], words[4:]
    return None


def merges(action: str) -> list[Merge]:
    found = []
    for words in _commands(action):
        if words[:3] == ["gh", "pr", "merge"]:
            number = next((word for word in words[3:] if word.isdigit()), "")
            repo = _option(words, "-R", "--repo")
            squash = any(word in ("--squash", "-s") for word in words[3:])
            subject = _option(words, "--subject", "-t")
            found.append(Merge(number, repo, _option(words, "--match-head-commit"), squash, subject))
        elif MERGE_TEXT.search(" ".join(words)):
            raise _unreadable(" ".join(words))
    return found


def deletes(action: str) -> list[Delete]:
    found = []
    for words in _commands(action):
        text = " ".join(words)
        pushed = _push(words)
        if pushed is None:
            if _risky(text) and not MERGE_TEXT.search(text):
                raise _unreadable(text)
            continue
        where, rest = pushed
        options = [word for word in rest if word.startswith("-")]
        if any(word not in PUSH_FLAGS for word in options) and DELETE_TEXT.search(text):
            raise _unreadable(text)
        flagged = any(word in ("--delete", "-d") for word in options)
        plain = [word for word in rest if not word.startswith("-")]
        if len(plain) < 2:
            continue
        remote, refs = plain[0], plain[1:]
        for ref in refs:
            bare = ref.removeprefix("+")
            if flagged:
                found.append(Delete(remote, bare.removeprefix(HEAD_REF), where))
            elif bare.startswith(":") and len(bare) > 1:
                found.append(Delete(remote, bare[1:].removeprefix(HEAD_REF), where))
    return found


def _unchecked(what: str, done: Done) -> SourceError:
    why = (done.err or done.out).strip().splitlines()
    return SourceError(f"{COMMAND} refuses: the premise {what} could not be checked ({why[0] if why else f'exit {done.code}'}); check it by hand and decide again")


def _sort(checks: object) -> tuple[list[str], list[str]]:
    if not isinstance(checks, list) or not checks:
        return [], ["no check reported yet"]
    failed, pending = [], []
    for check in checks:
        if not isinstance(check, dict):
            continue
        name = str(check.get("name") or check.get("context") or "check")
        state = str(check.get("conclusion") or check.get("state") or "").upper()
        status = str(check.get("status") or "COMPLETED").upper()
        if status != "COMPLETED" or state in WAITING or not state:
            pending.append(f"{name} {(state or status).lower()}")
        elif state not in GREEN:
            failed.append(f"{name} {state.lower()}")
    return failed, pending


def check_merge(merge: Merge, folder: Path, run: Read) -> None:
    name = f"pull request {merge.number}"
    if not merge.number:
        raise SourceError(f"{COMMAND} refuses gh pr merge without a pull request number")
    if not SHA.fullmatch(merge.head):
        raise SourceError(f"{COMMAND} refuses the merge of {name} without --match-head-commit and the full 40-character head SHA: run gh pr view {merge.number} --json headRefOid")
    if merge.squash and not merge.subject.strip():
        raise SourceError(
            f"{COMMAND} refuses the squash merge of {name} without --subject: GitHub appends "
            f"(#{merge.number}) to the subject and the commit-message check on main refuses it; "
            'add --subject "<PR title>"'
        )
    argv = ["gh", "pr", "view", merge.number, "--json", "state,isDraft,headRefOid,statusCheckRollup"]
    done = run([*argv, *(["--repo", merge.repo] if merge.repo else [])], folder)
    if done.code != 0:
        raise _unchecked(f"of {name}", done)
    try:
        shown = json.loads(done.out)
    except json.JSONDecodeError:
        raise _unchecked(f"of {name}", Done(1, "", "gh printed no JSON")) from None
    if shown.get("state") != "OPEN":
        raise SourceError(f"{COMMAND} refuses the merge of {name}: it is {str(shown.get('state')).lower()}, not open")
    if shown.get("isDraft"):
        ready = f"gh pr ready {merge.number}" + (f" --repo {merge.repo}" if merge.repo else "")
        raise SourceError(f"{COMMAND} refuses the merge of {name}: it is a draft; run {ready} first, then decide again")
    if shown.get("headRefOid") != merge.head:
        raise SourceError(f"{COMMAND} refuses the merge of {name}: its head is {shown.get('headRefOid')}, not {merge.head}; decide on the current head")
    failed, pending = _sort(shown.get("statusCheckRollup"))
    if failed:
        raise SourceError(f"{COMMAND} refuses the merge of {name}: a check failed ({', '.join(failed)}); run gh pr checks {merge.number}")
    if pending:
        print(f"{PENDING_NOTE} ({name}: {', '.join(pending)})", file=sys.stderr)


def check_delete(gone: Delete, folder: Path, run: Read) -> None:
    name = f"{gone.remote}/{gone.branch}"
    folder = folder / gone.where if gone.where else folder
    done = run(["git", "ls-remote", "--heads", gone.remote, HEAD_REF + gone.branch], folder)
    if done.code != 0:
        raise _unchecked(f"that {name} exists", done)
    if not done.out.strip():
        raise SourceError(f"{COMMAND} refuses the delete of {name}: the branch is not on {gone.remote}; a merged pull request may have deleted it already")
    tip = done.out.split()[0]
    shown = run(["git", "ls-remote", "--symref", gone.remote, "HEAD"], folder)
    default = next((line.split()[1].removeprefix(HEAD_REF) for line in shown.out.splitlines() if line.startswith("ref:") and len(line.split()) > 1), "")
    if shown.code != 0 or not default:
        raise _unchecked(f"of the default branch of {gone.remote}", shown)
    if default == gone.branch:
        raise SourceError(f"{COMMAND} refuses the delete of {name}: it is the default branch")
    merged = run(["git", "merge-base", "--is-ancestor", tip, f"{gone.remote}/{default}"], folder)
    if merged.code == 1:
        raise SourceError(f"{COMMAND} refuses the delete of {name}: its tip {tip[:12]} is not merged into {gone.remote}/{default}")
    if merged.code != 0:
        raise _unchecked(f"that {name} is merged (run git fetch {gone.remote} in the checkout)", merged)


def _parts(words: list[str]) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    for word in words:
        if word and set(word) <= OPERATORS:
            parts.append([])
        else:
            parts[-1].append(word)
    return [part for part in parts if part]


def _guarded(part: list[str]) -> bool:
    text = " ".join(part)
    return part[:3] == ["gh", "pr", "merge"] or bool(MERGE_TEXT.search(text)) or _risky(text)


def _refuse_expansion(part: list[str]) -> None:
    expanded = [word for word in part if "`" in word or "$" in word]
    if expanded:
        raise SourceError(
            f"{COMMAND} refuses {' '.join(part)!r}: the words {', '.join(expanded)} expand "
            "in the shell (a backtick or $), so the command that runs is not the one checked; "
            "write the merge or delete with literal values"
        )


def refuse_joined(action: str) -> None:
    for line in action.splitlines():
        words = _words(line)
        parts = _parts(words) if words is not None else []
        for part in parts:
            if _guarded(part):
                _refuse_expansion(part)
        if len(parts) < 2 or not any(_guarded(part) for part in parts):
            continue
        guarded = "; ".join(" ".join(part) for part in parts if _guarded(part))
        others = "; ".join(" ".join(part) for part in parts if not _guarded(part))
        raise SourceError(
            f"{COMMAND} refuses an action line that joins {guarded} to "
            f"{others or 'another merge or delete'} with a shell operator (&&, ;, | or another): "
            "the joined command would run under the decision unchecked; put each merge or "
            "delete alone on its own line and decide any other command on its own"
        )


def premise(action: str, folder: Path, run: Read | None = None) -> None:
    run = run or read
    refuse_joined(action)
    for merge in merges(action):
        check_merge(merge, folder, run)
    for gone in deletes(action):
        check_delete(gone, folder, run)


def _commit_commands(line: str) -> list[list[str]]:
    try:
        words = shlex.split(line)
    except ValueError:
        return []
    found: list[list[str]] = [[]]
    for word in words:
        if word in COMMIT_OPERATORS:
            found.append([])
        else:
            found[-1].append(word)
    return [words for words in found if words]


def _global(rest: list[str], where: Path) -> tuple[list[str], Path]:
    while rest and rest[0] != "commit":
        word = rest[0]
        if word in ("-C", "-c") and len(rest) > 1:
            where = where / rest[1] if word == "-C" else where
            rest = rest[2:]
        elif word.startswith("-") and "commit" in rest:
            raise SourceError(f"{COMMAND} refuses: it cannot read the git option {word!r} before commit; write the commit line as git [-C DIR] [-c KEY=VALUE] commit ...")
        else:
            return [], where
    return rest, where


def _value(word: str) -> tuple[bool, str] | None:
    if word in MESSAGE_FLAGS:
        return True, ""
    if word.startswith("--message="):
        return False, word.partition("=")[2]
    cluster = SHORT_MESSAGE.fullmatch(word)
    if cluster is None or set(cluster.group(1)) & VALUE_FLAGS:
        return None
    return (True, "") if cluster.group(2) == "" else (False, cluster.group(2))


def _commit(words: list[str], folder: Path) -> tuple[Path, list[str]] | None:
    if words[:1] != ["git"]:
        return None
    rest, where = _global(words[1:], folder)
    if rest[:1] != ["commit"]:
        return None
    parts: list[str] = []
    args, index = rest[1:], 0
    while index < len(args) and args[index] != "--":
        found = _value(args[index])
        if found is not None and found[0] and index + 1 < len(args):
            parts.append(args[index + 1])
            index += 2
            continue
        if found is not None and not found[0]:
            parts.append(found[1])
        index += 1
    return (where, parts) if parts else None


def commit_messages(action: str, folder: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for line in action.splitlines():
        for words in _commit_commands(line):
            commit = _commit(words, folder)
            if commit is not None:
                where, parts = commit
                found.append((where, "\n\n".join(parts) + "\n"))
    return found


def person_env(environ: Mapping[str, str]) -> dict[str, str]:
    kept = {key: value for key, value in environ.items() if key not in SESSION_VARS and not key.startswith("GIT_")}
    return {**kept, SESSION_VARS[0]: PERSON_SESSION}


def hook(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", check=False)  # nosec B603


def _tail(text: str, code: int) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-TAIL:]) or f"exit {code}"


def commit_dry(action: str, folder: Path, environ: Mapping[str, str], runner: Hook | None = None) -> None:
    runner = runner or hook
    env = person_env(environ)
    for where, text in commit_messages(action, folder):
        scripts = [where / HOOKS / name for name in MESSAGE_CHECKS]
        present = [path for path in scripts if path.is_file()]
        if not present:
            print(f"{COMMAND}: no commit-msg checks in {where}; the message is not dry-run", file=sys.stderr)
        for script in present:
            with tempfile.TemporaryDirectory(prefix="steerly-decide-msg-") as scratch:
                message = Path(scratch) / "COMMIT_EDITMSG"
                message.write_text(text, encoding="utf-8")
                done = runner([sys.executable, str(script), str(message)], where, env)
            if done.returncode != 0:
                subject = text.splitlines()[0]
                raise SourceError(
                    f"{COMMAND} refuses: the commit-msg checks of {where} refuse the subject {subject!r}: "
                    f"{_tail(done.stdout + done.stderr, done.returncode)}; fix the message in --action before you send it"
                )
