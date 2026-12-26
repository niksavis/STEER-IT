import atexit
import os
import unittest

from tests import mail_kill as k

PARTS = 36
MODES = (
    {},
    {"turn": True, "names": k.TURNED},
    {"cut": True},
    {"cut": True, "seed": 1},
    {"cut": True, "seed": 2, "names": k.TURNED},
    {"full": k.ONCE},
    {"full": k.FROM_NOW_ON, "names": k.TURNED},
)
WAYS = ({}, {"cut": True}, {"full": k.ONCE}, {"full": k.FROM_NOW_ON})
SCENES = (k.flood, k.two_bobs, k.taken_back, k.gone_and_back)


def jobs() -> list:
    both = (k.NAMES, k.TURNED)
    every = [(f"steps, way {number}, step {step}", lambda mode=mode, step=step: k.every(steps=range(step, step + 1), **mode)) for number, mode in enumerate(MODES) for step in range(k.STEPS)]
    pairs = [(f"two at a time {pair}", lambda pair=pair, names=names: k.two_carriers(names=names, only=(pair,))) for pair in range(9) for names in both]
    scenes = [(f"{make.__name__}, way {number}", lambda make=make, way=way, names=names: k.scene(make, names=names, **way)) for make in SCENES for number, way in enumerate(WAYS) for names in both]
    seeds = [(f"random {first}", lambda first=first: (25, [line for seed in range(first, first + 25) for line in k.at_random(seed)])) for first in range(1000, 1600, 25)]
    return scenes + every + pairs + seeds


def part(number: int) -> type[unittest.TestCase]:
    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS"), "the long form runs on GitHub only")
    class Long(unittest.TestCase):
        def test_long(self) -> None:
            for name, work in jobs()[number::PARTS]:
                with self.subTest(name):
                    count, wrong = work()
                    atexit.register(print, f"LONG {name}: {count} stops, {len(wrong)} wrong")
                    self.assertEqual(wrong, [])
                    self.assertGreater(count, 0)

    return Long
