"""Human-witnessed trial evidence, using actual inputs and fresh follower feedback."""

import math

from mapping import folded_ok


class TrialEvidence:
    def __init__(self, matrix):
        self.matrix = matrix
        self.first = None
        self.origin = None
        self.measured_origin = None
        self.sequence = -1
        self.hits = [0] * 6
        self.tested = set()
        self.hand_phase = 0
        self.grip_hits = 0
        self.lock_cycles = 0
        self.held = False
        self.park_count = 0

    def observe(self, sample, q, measured, sequence, locked):
        if sequence <= self.sequence:
            return
        self.sequence = sequence
        raw = sample["position"]
        at_reference = max(
            abs(a - b) for a, b in zip(raw[:6], self.matrix.leader_reference)
        ) <= math.radians(3) and abs(raw[6] - self.matrix.grip_closed) <= math.radians(2)
        handle = self.matrix.map_position(raw)[6]
        closed = handle <= 0.10 and q[6] <= 0.10 and measured[6] <= 0.15
        opened = handle >= 0.85 and q[6] >= 0.85 and measured[6] >= 0.75
        parked = (
            at_reference
            and not locked
            and closed
            and folded_ok(measured[:6], self.matrix.follower_reference)
            and folded_ok(q[:6], self.matrix.follower_reference)
            and max(abs(a - b) for a, b in zip(q[:6], measured[:6])) < math.radians(1.5)
        )
        self.park_count = self.park_count + 1 if parked else 0
        if self.first is None:
            if self.park_count < 3:
                return
            # Distinct origins prevent static, biased feedback counting as motion.
            self.first = list(raw)
            self.origin = list(q)
            self.measured_origin = list(measured)
            self.hand_phase = 1
        if self.held and not locked:
            self.lock_cycles += 1
        self.held = locked
        delta = [
            sign * (raw[leader] - self.first[leader])
            for leader, sign in zip(self.matrix.order, self.matrix.direction)
        ]
        # Neither an automatic correction from the initial YAM pose, motion of
        # another joint nor an opposite-direction response counts as a pass.
        for j in range(6):
            command = q[j] - self.origin[j]
            actual = measured[j] - self.measured_origin[j]
            valid = (
                not locked
                and abs(delta[j]) >= math.radians(3)
                and max(abs(d) for i, d in enumerate(delta) if i != j) < math.radians(2)
                and min(abs(command), abs(actual)) >= math.radians(2.5)
                and delta[j] * command > 0
                and command * actual > 0
                and abs(actual - command) < math.radians(1.5)
            )
            self.hits[j] = self.hits[j] + 1 if valid else 0
            if self.hits[j] >= 3:
                self.tested.add(j + 1)
        if self.hand_phase < 3:
            matched = opened if self.hand_phase == 1 else closed
            self.grip_hits = self.grip_hits + 1 if matched and not locked else 0
            if self.grip_hits >= 3:
                self.hand_phase += 1
                self.grip_hits = 0
                if self.hand_phase == 3:
                    self.tested.add(7)

    def export(self):
        return dict(
            tested=sorted(self.tested),
            lock_cycles=self.lock_cycles,
            hand_phase=self.hand_phase,
            parked=self.park_count >= 3,
        )


def confirmed(s, mode):
    return (
        s.get("tested") == list(range(1, 8))
        and s.get("parked") is True
        and (mode == "off" or s.get("lock_cycles", 0) >= 2)
        and s.get("state") == "running"
    )
