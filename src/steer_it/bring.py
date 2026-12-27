from dataclasses import dataclass, replace
from typing import Self

MOST_IN_A_ROW = 8
PAUSE = 3.0


@dataclass(frozen=True)
class Row:
    wakes: int = 0
    rests_since: float | None = None

    def turn(self) -> Self:
        return replace(self, rests_since=None)

    def rests(self, now: float) -> Self:
        return replace(self, rests_since=now)

    def counted(self, now: float) -> Self:
        rested = self.rests_since is not None and now - self.rests_since >= PAUSE
        return replace(self, wakes=0) if rested else self

    def woken(self) -> Self:
        return replace(self, wakes=self.wakes + 1)

    def may_wake(self, now: float) -> bool:
        return self.counted(now).wakes < MOST_IN_A_ROW
