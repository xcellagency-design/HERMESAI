import time


class Clock:
    """Injectable clock so deadlines, expiry and escalation are testable."""

    def __init__(self, start=1_800_000_000.0):
        self.t = float(start)

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class RealClock:
    def now(self):
        return time.time()
