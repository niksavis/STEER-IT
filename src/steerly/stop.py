import re
from datetime import UTC, datetime
from pathlib import Path

from steerly import goal, order, pace
from steerly.session import SourceError

RUN_PACE = "run steer-it pace"
STOP_STARTS_AT = 90.0
NO_READING = "stop gate not applied: no fresh five_hour reading"
STOP_ORDER = f"{order.COMMAND} --purpose stop"
PRINCIPAL_QUOTE = re.compile(
    r"(?:^|;\s*)principal(?![\w/.-])[^\"“;\n]{0,40}?"
    r"(?<![\w:])(?:(?P<date>\d{4}-\d{2}-\d{2})T)?(?P<hour>\d{1,2}):(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2}))?\s?(?:Z|UTC)(?!\w)[^\"“;\n]{0,40}?"
    r"[\"“][^\"“”\n]+[\"”]",
    re.IGNORECASE | re.MULTILINE,
)
STOP_WORDS = re.compile(
    r"\b(?:stop|stops|stopping|stopped|end|halt|pause|quit|wind\s+down|handover|handoff"
    r"|hand[\s-]+(?:over|off)|close\s+(?:\w+\s+){0,3}sessions?)\b",
    re.IGNORECASE,
)


def line(moment: int | None = None) -> tuple[str, bool]:
    moment = pace.now() if moment is None else moment
    windows = pace._chosen(pace.folder(), moment)
    if "five_hour" not in windows:
        return f"today's stop unknown (no fresh usage snapshot); {RUN_PACE}", False
    seven = windows.get("seven_day")
    if seven is None:
        return f"today's stop unknown (no seven_day reading); {RUN_PACE}", False
    settings = pace._settings()
    used = float(seven["used_percentage"])
    stored = pace._stop(settings, datetime.fromtimestamp(moment, UTC).date().isoformat())
    today = pace._today(seven, moment, stored)
    binds = used >= pace._guard(settings) or stored is not None
    advice = pace._weekly_advice(used, today if binds else None)
    return f"{pace._today_line(today)}; steer-it pace advice: {advice} ({RUN_PACE})", advice == "close idle"


def gate(workspace: Path, repo: str, purpose: str | None, purpose_record: str, moment: int | None = None, ledger: goal.Open = goal.Ledger, scan: goal.Scan | None = None) -> tuple[str, str]:
    moment = pace.now() if moment is None else moment
    day = datetime.fromtimestamp(moment, UTC).date().isoformat()
    exempt = goal.check(workspace, repo, purpose, purpose_record, ledger, scan, day)
    found, over = line(moment)
    if over and not exempt:
        exempt = goal.spend(
            workspace,
            repo,
            purpose,
            purpose_record,
            f"{order.COMMAND} refuses a new order: seven_day is at or over today's stop ({found}). "
            f"Run steer-it pace; only the repair of a red CI run or a stop order passes: add "
            f"--purpose repair|stop --purpose-record ID, at most {goal.DAILY} times a day",
            ledger,
            scan,
            day,
        )
    return found, exempt


def limits(given: str, found: str, relayed: str = "") -> str:
    return f"{given}; {found}" + (f"; {relayed}" if relayed else "")


def stop_words(text: str, purpose: str | None) -> None:
    if purpose != "stop" and STOP_WORDS.search(text):
        raise SourceError(f"{order.COMMAND} refuses a goal that stops, ends or hands over work without --purpose stop: add --purpose stop --purpose-record ID, so the stop gate checks it")


def quotes_principal(given: str) -> bool:
    for found in PRINCIPAL_QUOTE.finditer(given):
        clock = f"{int(found['hour']):02d}:{found['minute']}:{found['second'] or '00'}"
        try:
            datetime.strptime(f"{found['date'] or '2000-01-01'} {clock}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        return True
    return False


def stop_order(given: str, moment: int | None = None) -> list[str]:
    moment = pace.now() if moment is None else moment
    five = pace._chosen(pace.folder(), moment).get("five_hour")
    if five is None:
        return [NO_READING]
    used = 0.0 if float(five["resets_at"]) <= moment else float(five["used_percentage"])
    if used >= STOP_STARTS_AT or quotes_principal(given) or line(moment)[1]:
        return []
    raise SourceError(
        f"{STOP_ORDER} refuses a stop: five_hour used is {used:.1f}%, under {STOP_STARTS_AT:.0f}%, seven_day is under today's stop, "
        "and --limits quotes no principal words with a UTC time. Keep the sessions working, or quote the principal "
        "in --limits, for example --limits 'principal 12:47Z: \"stop now\"'"
    )
