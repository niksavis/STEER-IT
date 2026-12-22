import json
import os
import subprocess
import sys
from pathlib import Path

from steer_it import bundle, report, state
from steer_it.session import SourceError, ledger_write

READS = ("ready", "list", "show", "blocked", "fields", "scaffold")
WRITES = ("start", "finish", "create", "child", "update", "claim", "unassign", "comment", "dep", "undep", "reparent", "mark-ready", "review", "confirm", "close", "sync")
VERBS = (*READS, *WRITES)
NEXT = "next"
HOLDER = "BASICLY_HOLDER"


def run(verb: str, words: list[str]) -> int:
    here = Path.cwd()
    try:
        extra = {}
        if verb in WRITES:
            ledger_write(here)
            scan = report._scanner()
            for word in words:
                report._check(word, scan, "text", "steer ledger")
            extra = _holder(bundle.home(here))
        found = bundle.answer(here, verb, *words, extra=extra)
        if isinstance(found.get(NEXT), str):
            found[NEXT] = bundle.typed(found[NEXT])
        print(json.dumps(found, indent=2, ensure_ascii=False))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _holder(root: Path) -> dict[str, str]:
    session = next((os.environ[name] for name, _, _ in state.OWN if os.environ.get(name)), "")
    if not session or os.environ.get(HOLDER) or (root / bundle.CONFIG).is_file():
        return {}
    chosen = subprocess.run(["git", "config", "--get", "basicly.holder"], cwd=root, capture_output=True, stdin=subprocess.DEVNULL)
    return {} if chosen.stdout.strip() else {HOLDER: session}
