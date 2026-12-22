import json
import sys
from pathlib import Path

from steer_it import bundle, report
from steer_it.session import SourceError, ledger_write

READS = ("ready", "list", "show", "blocked", "dor", "fields", "scaffold")
WRITES = ("start", "finish", "create", "child", "update", "claim", "unassign", "comment", "dep", "undep", "reparent", "mark-ready", "review", "confirm", "close")
VERBS = (*READS, *WRITES)
NEXT = "next"


def run(verb: str, words: list[str]) -> int:
    here = Path.cwd()
    try:
        if verb in WRITES:
            ledger_write(here)
            scan = report._scanner()
            for word in words:
                report._check(word, scan)
        found = bundle.answer(here, verb, *words)
        if isinstance(found.get(NEXT), str):
            found[NEXT] = bundle.typed(found[NEXT])
        print(json.dumps(found, indent=2, ensure_ascii=False))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0
