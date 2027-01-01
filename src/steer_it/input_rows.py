import re
import unicodedata

FEWEST, LOWEST, EDGE = 3, 12, 5


def shown(high: int) -> int:
    return max(FEWEST, high // 2 - 5) if high >= LOWEST else 1


def fits(line: str, columns: int, high: int) -> bool:
    wide, rows, used = columns - EDGE, 1, 0
    if wide < 1:
        return False
    for part in re.findall(r"\s+|\S+", line):
        cells = sum(2 if unicodedata.east_asian_width(sign) in "WF" else 1 for sign in part)
        if used and used + cells > wide:
            rows, used = rows + 1, 0
        more, used = divmod(used + cells - 1, wide)
        rows, used = rows + more, used + 1
    return rows <= shown(high)
