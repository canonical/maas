# Copyright 2026 Canonical Ltd.  This software is licensed under the
# GNU Affero General Public License version 3 (see the file LICENSE).

"""Unit tests for ``AdaptiveConnectionSelector`` (EXP3/Hedge RPC routing)."""

import random
import unittest

from maasserver.rpc.connection_selector import AdaptiveConnectionSelector


class TestAdaptiveConnectionSelector(unittest.TestCase):
    def test_empty_raises(self):
        sel = AdaptiveConnectionSelector(rng=random.Random(0))
        with self.assertRaises(ValueError):
            sel.select([])

    def test_single_connection_fast_path(self):
        sel = AdaptiveConnectionSelector(rng=random.Random(0))
        self.assertEqual(sel.select(["conn-0"]), "conn-0")

    def test_remove_prunes_state(self):
        sel = AdaptiveConnectionSelector(rng=random.Random(0))
        conns = ["a", "b"]
        chosen = sel.select(conns)
        sel.record_outcome(chosen, latency_ms=100.0, error=True)
        sel.remove(chosen)
        self.assertNotIn(chosen, sel._log_weights)
        self.assertNotIn(chosen, sel._last_prob)

    def test_avoids_degraded_connections(self):
        rng = random.Random(42)
        sel = AdaptiveConnectionSelector(
            gamma=0.08, eta=0.25, timeout_ms=250.0, rng=random.Random(7)
        )
        conns = [f"rack-{i}" for i in range(8)]
        base_lat = [10.0, 10.0, 10.0, 11.0, 11.0, 12.0, 60.0, 65.0]
        err_prob = [0.005] * 6 + [0.15, 0.18]

        iid_lats, iid_errs = [], []
        exp_lats, exp_errs = [], []
        for _ in range(2000):
            # Baseline i.i.d. random.choice
            idx_i = rng.randrange(len(conns))
            err_i = rng.random() < err_prob[idx_i]
            lat_i = 250.0 if err_i else rng.gammavariate(4.0, base_lat[idx_i] / 4.0)
            iid_lats.append(lat_i)
            iid_errs.append(1.0 if err_i else 0.0)

            # EXP3/Hedge adaptive selector
            conn_e = sel.select(conns)
            idx_e = int(conn_e.split("-")[1])
            err_e = rng.random() < err_prob[idx_e]
            lat_e = 250.0 if err_e else rng.gammavariate(4.0, base_lat[idx_e] / 4.0)
            sel.record_outcome(conn_e, lat_e, error=err_e)
            exp_lats.append(lat_e)
            exp_errs.append(1.0 if err_e else 0.0)

        self.assertLess(
            sum(exp_lats) / len(exp_lats),
            0.6 * (sum(iid_lats) / len(iid_lats)),
        )
        self.assertLess(
            sum(exp_errs) / len(exp_errs),
            0.35 * (sum(iid_errs) / len(iid_errs)),
        )

    def test_recovers_after_non_stationary_shift(self):
        sel = AdaptiveConnectionSelector(
            gamma=0.10, eta=0.35, timeout_ms=100.0, max_log_weight_span=10.0,
            rng=random.Random(99),
        )
        conns = ["a", "b"]
        # Phase 1: "a" is fast, "b" is broken.
        for _ in range(200):
            c = sel.select(conns)
            sel.record_outcome(c, latency_ms=10.0 if c == "a" else 100.0, error=(c == "b"))
        # Phase 2: "a" degrades, "b" heals.
        picks_b = 0
        for step in range(400):
            c = sel.select(conns)
            sel.record_outcome(c, latency_ms=100.0 if c == "a" else 10.0, error=(c == "a"))
            if step >= 200 and c == "b":
                picks_b += 1
        self.assertGreater(picks_b, 140)


if __name__ == "__main__":
    unittest.main()
