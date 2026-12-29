import json
import os
from pathlib import Path

from steer_it import clean_git, decide_premise, readers

QUIET = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"}
FACTS = "state,headRefOid,baseRefName"


def repository(address: str) -> str:
    found = next((match for form in (readers.HTTPS, readers.SSH, readers.SHORT) if (match := form.fullmatch(address))), None)
    return f"{found['host']}/{found['path'].strip('/').removesuffix('.git')}" if found else ""


def address(place: Path) -> str:
    return clean_git.text(place, "remote", "get-url", clean_git.ORIGIN)


def request(place: Path, number: str) -> tuple[str, str, str] | None:
    name = repository(address(place))
    if not name:
        return None
    done = decide_premise.read(["gh", "pr", "view", number, "--json", FACTS, "--repo", name], place, os.environ | QUIET)
    try:
        said = json.loads(done.out) if done.code == 0 else None
    except ValueError:
        return None
    if not isinstance(said, dict):
        return None
    state, head, base = (said.get(name) for name in FACTS.split(","))
    return (state, head, base) if all(isinstance(each, str) for each in (state, head, base)) else None
