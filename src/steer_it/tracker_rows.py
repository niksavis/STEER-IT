import importlib.util
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

LEDGER = Path(".basicly") / "ledger"


def _loader(kit: Path):
    spec = importlib.util.spec_from_file_location("steer_it_tracker_cli", kit / "cli.py")
    if spec is None or spec.loader is None:
        raise ValueError("the tracker of this STEER-IT package is missing")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return lambda name: cli._load(f"{name}.py", f"basicly_tracker_kit_{name}")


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


def main(argv: list[str]) -> int:
    try:
        print(json.dumps({"list": held, "describe": folder}[argv[1]](_loader(Path(argv[0])))))
    except (ValueError, OSError, RuntimeError) as error:
        print(json.dumps({"refused": str(error)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
