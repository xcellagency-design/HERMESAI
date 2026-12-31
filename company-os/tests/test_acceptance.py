"""Runs each of the 12 acceptance scenarios three times, each from a clean fixture snapshot."""
import shutil
import tempfile
import unittest

from cos_app.app import reset
from cos_app.scenarios import SCENARIOS

RUNS = 3


class Acceptance(unittest.TestCase):
    pass


def _make(fn):
    def test(self):
        for attempt in range(1, RUNS + 1):
            with self.subTest(attempt=attempt):
                tmp = tempfile.mkdtemp(prefix="cos-test-")
                try:
                    fn(lambda: reset(tmp))
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
    return test


for number, title, fn in SCENARIOS:
    setattr(Acceptance, f"test_{number:02d}_{fn.__name__[4:]}", _make(fn))

if __name__ == "__main__":
    unittest.main()
