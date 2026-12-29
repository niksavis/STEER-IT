import importlib.util
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

LEDGER = Path(".basicly") / "ledger"
ESCAPED = re.compile(r"\\([0-7]{3})")
CLOSED = "the tracker vault of this repository is closed for this session, so nothing was read or fetched. Its owner opens it with steer tracker allow, in a terminal in that repository"
HELD = ["list", "--json", "--all-projects"]
FOLDER = ["describe", "--json", "--vault-folder"]
EARLIER = ["list", "--json", "--earlier"]
TEXTS = ["list", "--json", "--texts"]
EVERY_TEXT = [*TEXTS, "--all-projects"]
NO_COPY = "this computer has no copy of the shared tracker yet. Get it with: steer ledger list"
TOLD = ("title", "description", "acceptance_criteria", "requirements", "issue_type", "labels", "close_reason", "close_resolution", "superseded_by")
TRIES, WAITS = 5, 0.2


def mounts() -> list[tuple[str, str]]:
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return []
    return [(ESCAPED.sub(lambda found: chr(int(found[1], 8)), line.split()[4]), line.partition(" - ")[2].split()[0]) for line in lines]


def hidden(folder: Path) -> bool:
    place, vaults = str(folder.resolve()), str(folder.parent.resolve())
    held = mounts()
    last = max((at for at, (where, _) in enumerate(held) if where == vaults), default=-1)
    return last >= 0 and held[last][1] == "tmpfs" and place not in [where for where, _ in held[last + 1 :]]


def _guarded(kit) -> None:
    clones, share = kit("vault_clone"), kit("vault_share")
    locate, push = clones.locate, share._push

    def checked(state, vault):
        clone = locate(state, vault)
        if hidden(clone.folder):
            raise clones.CloneError(CLOSED)
        return clone

    def tested(clone, commit, runner, limit, wall):
        readers, visibility = (_module(f"steer_it_{name}", Path(__file__).with_name(f"{name}.py")) for name in ("readers", "visibility"))
        ask = partial(readers.public, clone.url, min(visibility.SECONDS, limit[0]))
        try:
            visibility.send(clone.folder, clone.url, ask, time.time(), partial(push, clone, commit, runner, limit, wall))
        except visibility.PublicError as error:
            raise share.ShareError(str(error)) from None

    clones.locate, share._push = checked, tested


def _module(name: str, place: Path):
    spec = importlib.util.spec_from_file_location(name, place)
    if spec is None or spec.loader is None:
        raise ValueError("a part of this STEER-IT package is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _loaded(kit: Path):
    cli = _module("steer_it_tracker_cli", kit / "cli.py")
    return cli, lambda name: cli._load(f"{name}.py", f"basicly_tracker_kit_{name}")


def _clone(kit):
    config = kit("vault_config").load(Path.cwd())
    if config is None:
        return None, None
    clones = kit("vault_clone")
    return config, clones.locate(clones.state_root(os.environ, Path.home(), windows=os.name == "nt"), config.vault)


def folder(kit) -> dict:
    _, clone = _clone(kit)
    if clone is None:
        raise ValueError("no vault is named here in .basicly-tracker.toml")
    return {"folder": str(clone.folder)}


def held(kit) -> dict:
    config, clone = _clone(kit)
    return {"read_at": datetime.now(UTC).isoformat(), "records": _vault(kit, config, clone) if clone is not None else _local(kit)}


def _vault(kit, config, clone) -> list[dict]:
    view, queue, projection = kit("vault_view"), kit("vault_queue"), kit("vault_pending")
    want = view.Want(config.prefix, True, LEDGER if LEDGER.is_dir() else None)
    view.present(clone, want, clock=time.time)
    with view.events.LedgerLock(clone.folder / "fetch"), view.events.LedgerLock(clone.folder):
        published = view.vault_clone.valid_events(clone)
        pending = queue.pending(clone.folder / queue.QUEUE_NAME)
    want = view.Want(config.prefix, True)
    combined, numbered, _ = projection.projection(published, pending, want)
    found = view.renumbered(view.carried(combined, want), numbered)
    owners = view.vault_fold.fold(published).records
    ready = _ready(kit, view, found, published, config.prefix)
    states = view.events.fold(found).records
    return [_row(name, state, owners[name].holder if name in owners else None, name in ready) for name, state in sorted(states.items()) if not state.tombstoned]


def _ready(kit, view, found, published, prefix: str) -> set[str]:
    scheduler, templates = kit("scheduler"), {}
    for project in sorted({event.record.partition("-")[0] for event in found}):
        carried = view.vault_template.carried(published, project)
        if carried is None:
            carried = view.templates.read(LEDGER) if project == prefix and LEDGER.is_dir() else {}
        templates[project] = view.templates.parse(carried, LEDGER / view.templates.TEMPLATE_FILE)
    return {row.record for row in scheduler.rank(scheduler.candidates_by_project(found, templates)).records}


def _local(kit) -> list[dict]:
    ledger = kit("commands").resolve_ledger(LEDGER, starts=False)
    ready = {row["record"] for row in kit("queries").ready(ledger)["records"]}
    states = kit("snapshot").load(ledger).records
    return [_row(name, state, _assignee(state, kit("events").HOLDER_FIELD), name in ready) for name, state in sorted(states.items()) if not state.tombstoned]


def _assignee(state, field: str) -> tuple[str, str] | None:
    held = state.fields.get(field)
    return ("", held) if isinstance(held, str) and held else None


def _row(name: str, state, holder, ready: bool) -> dict:
    return {
        "id": name,
        "title": str(state.fields.get("title") or ""),
        "status": state.status,
        "holder": {"writer": holder[0], "session": holder[1]} if holder else None,
        "priority": state.fields.get("priority", 2),
        "project": name.partition("-")[0],
        "ready": ready,
    }


def earlier(kit) -> dict:
    events = kit("events")
    found = events.canonical_order(events.read_events(kit("commands").resolve_ledger(LEDGER, starts=False))[0])
    states = events.fold(found).records
    live = [state for state in states.values() if not state.tombstoned]
    replaced = {}
    for event in found:
        state = states[event.record]
        for name, value, now in _values(events, event, state):
            if value not in (None, "", [], {}) and value != now:
                replaced[event.record, name, json.dumps(value, sort_keys=True)] = {**_named(event.record, state), "name": name, "value": value}
    return {
        "tasks": len(live),
        "comments": sum(len(state.comments) for state in live),
        "replaced": list(replaced.values()),
        "deleted": [{**_named(name, state), "values": {**state.fields, **state.artifacts}, "comments": state.comments} for name, state in sorted(states.items()) if state.tombstoned],
    }


def texts(kit, every: bool = False) -> dict:
    config, clone = _clone(kit)
    if clone is None:
        events = kit("events")
        found, damaged = events.read_events(kit("commands").resolve_ledger(LEDGER, starts=False))
        found = events.canonical_order(found)
        return {"age": None, "damaged": len(damaged), "records": _texts(events, found, lambda name, state: bool(_assignee(state, events.HOLDER_FIELD)))}
    view, queue = kit("vault_view"), kit("vault_queue")
    if not view.settled_head(clone):
        raise ValueError(NO_COPY)
    rows = queue.rows(clone.folder / queue.QUEUE_NAME)
    damaged = sum(event is None and bool(line.strip()) for line, event in rows)
    lines = [*_published(view, clone), *(event for _, event in rows if event is not None)]
    owners = view.vault_fold.fold(lines).records
    found = view.renumbered(view.carried(lines, view.Want(config.prefix, every)), {})
    return {"age": view.fetched_age(clone, time.time), "damaged": damaged, "records": _texts(view.events, found, lambda name, _: name in owners and owners[name].holder is not None)}


def _published(view, clone) -> list[dict]:
    for _ in range(TRIES):
        try:
            return view.vault_clone.valid_events(clone)
        except json.JSONDecodeError:
            time.sleep(WAITS)
    raise ValueError("the copy of the shared tracker on this computer has a damaged line")


def _texts(events, found, claimed) -> list[dict]:
    fold = events.fold(found)
    withdrawn = {each.target for each in fold.withdrawals}
    comments, made, closed = {}, {}, {}
    for event in found:
        if event.kind in (events.KIND_NOTE, events.KIND_COMMENT) and event.id not in withdrawn:
            comments.setdefault(event.record, []).append({"seq": event.seq, "at": event.ts, "writer": event.actor, "text": str(event.payload.get("text") or "")})
        made.setdefault(event.record, event.actor)
        if event.kind == events.KIND_STATUS:
            closed[event.record] = event.actor
    return [
        {
            "id": name,
            "status": state.status,
            "claimed": claimed(name, state),
            "dates": state.dates,
            "writer": made.get(name, ""),
            "closer": closed.get(name, ""),
            "fields": {field: state.fields[field] for field in TOLD if state.fields.get(field)},
            "comments": comments.get(name, []),
        }
        for name, state in sorted(fold.records.items())
        if not state.tombstoned
    ]


def _named(name: str, state) -> dict[str, str]:
    return {"id": name, "title": str(state.fields.get("title") or "")}


def _values(events, event, state) -> list[tuple]:
    held = event.payload
    if event.kind == events.KIND_ARTIFACT:
        return [(str(held.get("artifact")), held.get("body"), state.artifacts.get(held.get("artifact")))]
    given = held if event.kind == events.KIND_CREATED else {held.get("name"): held.get("value")} if event.kind == events.KIND_FIELD else {}
    return [(name, events.settled_field(name, value), state.fields.get(name)) for name, value in given.items()]


def main(argv: list[str]) -> int:
    cli, kit = _loaded(Path(argv[0]))
    words = argv[1:]
    own = next((run for named, run in ((HELD, held), (FOLDER, folder), (EARLIER, earlier), (TEXTS, texts), (EVERY_TEXT, partial(texts, every=True))) if words == named), None)
    if own is not folder:
        _guarded(kit)
    if own is None:
        return cli.main(words)
    try:
        print(json.dumps(own(kit)))
    except (ValueError, OSError, RuntimeError) as error:
        print(json.dumps({"refused": str(error)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
