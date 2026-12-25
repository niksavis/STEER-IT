import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from steer_it import bundle, clones, goal, reach, report, state, workspace
from steer_it.session import SourceError, ledger_write

VERBS = (*bundle.READS, *bundle.WRITES)
NEXT = "next"
HOLDER = "BASICLY_HOLDER"
FLAG = "--workspace"
MADE = "a new tracker was made in this folder, and it is not the tracker of a workspace"
MAKES = ("start", "create", "child")
TEXTS = ("--result", "--text", "--reason", "--title", "--why", "--check")
RECORD = re.compile(r"[a-z][a-z0-9]*-[a-z0-9]+(?:\.[a-z0-9]+)*")


def run(verb: str, words: list[str], of_workspace: bool = False) -> int:
    here = Path.cwd()
    try:
        extra = {}
        if FLAG in _ahead(words) and words[words.index(FLAG) - 1] not in TEXTS:
            raise SourceError(f"write {FLAG} before the verb: steer ledger {FLAG} {verb}")
        if named := next((word for word in _ahead(words) if _elsewhere(word)), None):
            raise SourceError(f"steer ledger refuses {named}: it uses the vault that this repository names. Run it again without {named}")
        if any(word == "-h" or (len(word) > 2 and "--help".startswith(word)) for word in _ahead(words)):
            print(bundle.help_of(here, verb))
            return 0
        root, without = reach.tracker(here, of_workspace)
        fresh = not reach.holds(root)
        if without and verb in MAKES:
            print(f"steer: {without} has no tracker of its own, so this goes to the tracker of the workspace {root.name}", file=sys.stderr)
        if verb == "sync" and not bundle.vaulted(root):
            raise SourceError("steer ledger sync refuses: this ledger has no vault, so there is nothing to share")
        if verb in bundle.WRITES:
            ledger_write(root)
            scan = report._scanner()
            for word in words:
                report._check(word, scan, "text", f"steer ledger {verb}")

            def record() -> str:
                return workspace.orchestration_record(goal.Ledger(root), root.name)

            with contextlib.suppress(SourceError):
                for line in clones.prepare(root, record):
                    print(f"steer: {line}", file=sys.stderr)
            if verb == "config" and words[:2] == ["set", "prefix"]:
                clones.refuse_guess(root, words[2] if len(words) > 2 else "", record)
            extra = _holder(root, verb, words)
        try:
            found = bundle.answer(root, verb, *words, extra=extra)
        finally:
            if fresh and (root / bundle.LEDGER).is_dir() and reach.alone(root):
                print(f"steer: {MADE}: {root}", file=sys.stderr)
        if isinstance(found.get(NEXT), str):
            found[NEXT] = _said(bundle.following(found[NEXT]), of_workspace)
        print(json.dumps(found, indent=2, ensure_ascii=False))
    except (SourceError, OSError) as error:
        print(f"steer: {_said(str(error), of_workspace)}", file=sys.stderr)
        return 1
    return 0


def _said(text: str, of_workspace: bool) -> str:
    return re.sub(rf"\bsteer ledger (?!{FLAG})", f"steer ledger {FLAG} ", text) if of_workspace else text


def _holder(root: Path, verb: str, words: list[str]) -> dict[str, str]:
    session = next((os.environ[name] for name, _, _ in state.OWN if os.environ.get(name)), "")
    if not session or os.environ.get(HOLDER) or bundle.vaulted(root):
        return {}
    chosen = subprocess.run(["git", "config", "--get", "basicly.holder"], cwd=root, capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL).stdout.strip()
    return {} if chosen and verb != "claim" and chosen in _assignees(root, words) else {HOLDER: session}


def _ahead(words: list[str]) -> list[str]:
    return words[: words.index("--")] if "--" in words else words


def _elsewhere(word: str) -> bool:
    flag = word.partition("=")[0]
    return len(flag) > 2 and any(name.startswith(flag) for name in ("--vault", "--state"))


def _assignees(root: Path, words: list[str]) -> list[str]:
    ahead = _ahead(words)
    return [_assignee(root, word) for before, word in zip(("", *ahead), ahead, strict=False) if RECORD.fullmatch(word) and before not in TEXTS]


def _assignee(root: Path, record: str) -> str:
    try:
        fields = bundle.answer(root, "show", record).get("fields")
    except SourceError:
        return ""
    return str(fields.get("assignee") or "") if isinstance(fields, dict) else ""
