# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

"""Latency- and error-aware connection selector using EXP3/Hedge."""

import math
import random


class AdaptiveConnectionSelector:
    """Selects among active RPC connections via EXP3 multiplicative weights.

    Replaces blind uniform ``random.choice(conns)`` when multiple connections
    exist for a rack controller (or set of identifiers). Uses an exploration
    floor ``gamma`` so degraded connections that later recover continue to be
    probed and traffic automatically shifts back.

    Uses only the Python standard library and keeps bounded per-connection
    state that is pruned via :meth:`remove` on disconnect.
    """

    def __init__(
        self,
        gamma=0.08,
        eta=0.25,
        timeout_ms=250.0,
        max_log_weight_span=20.0,
        rng=None,
    ):
        self._gamma = gamma
        self._eta = eta
        self._timeout_ms = max(float(timeout_ms), 1.0)
        self._max_log_weight_span = max_log_weight_span
        self._rng = rng if rng is not None else random.Random()
        self._log_weights = {}
        self._last_prob = {}

    def select(self, conns):
        """Return one connection chosen with EXP3/Hedge probabilities."""
        conns = list(conns)
        k = len(conns)
        if k == 0:
            raise ValueError("Cannot select from an empty connection list.")
        if k == 1:
            conn = conns[0]
            self._last_prob[conn] = 1.0
            return conn

        lw = [self._log_weights.get(c, 0.0) for c in conns]
        max_lw = max(lw)
        exps = [math.exp(v - max_lw) for v in lw]
        total = sum(exps)
        probs = [
            (1.0 - self._gamma) * (e / total) + self._gamma / k for e in exps
        ]

        r = self._rng.random()
        cum = 0.0
        chosen_idx = k - 1
        for i, p in enumerate(probs):
            cum += p
            if r <= cum:
                chosen_idx = i
                break

        chosen = conns[chosen_idx]
        self._last_prob[chosen] = max(probs[chosen_idx], 1e-6)
        self._log_weights.setdefault(chosen, 0.0)
        return chosen

    def record_outcome(self, conn, latency_ms, error=False):
        """Update regret weight for ``conn`` from an observed RPC outcome."""
        prob = self._last_prob.get(conn, 1.0)
        loss = (
            1.0
            if error
            else min(max(float(latency_ms), 0.0) / self._timeout_ms, 1.0)
        )
        est_loss = loss / max(prob, 1e-6)
        new_lw = self._log_weights.get(conn, 0.0) - self._eta * est_loss
        self._log_weights[conn] = new_lw

        # Re-center and clamp relative to the best active weight to prevent
        # numerical underflow and bound recovery time when a node heals.
        if self._log_weights:
            best = max(self._log_weights.values())
            floor = -self._max_log_weight_span
            for key, val in self._log_weights.items():
                self._log_weights[key] = max(val - best, floor)

    def remove(self, conn):
        """Drop state for a disconnected connection."""
        self._log_weights.pop(conn, None)
        self._last_prob.pop(conn, None)
