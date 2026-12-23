from steer_it.frames import Canvas

SHAPES = {
    "D": "##. #.# #.# #.# ##.",
    "E": "### #.. ##. #.. ###",
    "I": "# # # # #",
    "N": "#..# ##.# #.## #..# #..#",
    "O": ".##. #..# #..# #..# .##.",
    "R": "##. #.# ##. #.# #.#",
    "S": ".## #.. .#. ..# ##.",
    "T": "### .#. .#. .#. .#.",
    "U": "#.# #.# #.# #.# ###",
    "Y": "#.# #.# .#. .#. .#.",
    "-": ".. .. ## .. ..",
    "!": "# # # . #",
    " ": ".. .. .. .. ..",
}


def width(text: str, size: int = 1) -> int:
    return size * (sum(len(SHAPES[one].split()[0]) + 1 for one in text) - 1)


def height(size: int = 1) -> int:
    return -(-5 * size // 2)


def draw(canvas: Canvas, top: int, at: int, text: str, style: str, size: int = 1) -> int:
    cells: dict[tuple[int, int], set[int]] = {}
    for one in text:
        rows = SHAPES[one].split()
        for row, dots in enumerate(rows):
            for column, dot in enumerate(dots):
                for low in range(size * (dot == "#")):
                    for along in range(size):
                        half = 2 * top + row * size + low
                        cells.setdefault((half // 2, at + column * size + along), set()).add(half % 2)
        at += (len(rows[0]) + 1) * size
    for (line, column), halves in cells.items():
        canvas.put(line, column, "█" if len(halves) == 2 else "▀" if 0 in halves else "▄", style)
    return at - size
